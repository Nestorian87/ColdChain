"""Read models for the API, backed by the shipment query port."""

import json
from collections.abc import Callable
from pathlib import Path

from coldchain.api.schemas import EventView, ForecastView, ScenarioView, ShipmentView, TemperatureView
from coldchain.forecasting.explanation import explain
from coldchain.forecasting.release import ModelRelease
from coldchain.oracle.chain import ChainRejected
from coldchain.oracle.commands import TelemetryClosure
from coldchain.oracle.storage import DocumentUnavailable, OperationStatus, OracleStorage
from coldchain.shipments.domain import OracleShipment, ShipmentRef
from coldchain.shipments.queries import ShipmentEvent, ShipmentQueries

SCENARIOS = {1: "№1 · Стандартний", 2: "№2 · Пропуски датчика"}


class ShipmentViews:
    def __init__(
        self, chain_id: int, registry: str, queries: ShipmentQueries, store: OracleStorage,
        model_manifest: Callable[[ShipmentRef, str], str | None], model_dir: Path, shipment_ids: Callable[[], list[int]] | None = None,
    ):
        self.chain_id = chain_id
        self.registry = registry
        self.queries = queries
        self.store = store
        self.model_manifest = model_manifest
        self.model_dir = model_dir
        self.shipment_ids = shipment_ids

    def ref(self, shipment_id: int) -> ShipmentRef:
        if shipment_id <= 0 or (not self.shipment_ids and shipment_id not in SCENARIOS):
            raise ChainRejected("UnknownShipment")
        return ShipmentRef(self.chain_id, self.registry, shipment_id)

    def _shipment(self, ref: ShipmentRef) -> OracleShipment | None:
        try:
            return self.queries.shipment(ref)
        except ChainRejected as error:
            if str(error) == "UnknownShipment":
                return None
            raise

    def scenarios(self) -> list[ScenarioView]:
        return [self._summary(self.ref(shipment_id)) for shipment_id in (self.shipment_ids() if self.shipment_ids else SCENARIOS)]

    def _summary(self, ref: ShipmentRef) -> ScenarioView:
        shipment = self._shipment(ref)
        return ScenarioView(
            shipmentId=str(ref.shipment_id), name=f"№{ref.shipment_id}" if self.shipment_ids else SCENARIOS[ref.shipment_id],
            state=shipment.state.name.lower() if shipment else "ready",
        )

    def detail(self, ref: ShipmentRef) -> ShipmentView:
        shipment = self._shipment(ref)
        summary = ScenarioView(
            shipmentId=str(ref.shipment_id), name=f"№{ref.shipment_id}" if self.shipment_ids else SCENARIOS[ref.shipment_id],
            state=shipment.state.name.lower() if shipment else "ready",
        )
        events = self.queries.events(ref) if shipment else []
        proof = self.find(events, "TelemetryClosed")
        return ShipmentView(
            **summary.model_dump(), startedAt=shipment.started_at if shipment else None,
            packetCount=sum(event.event_name == "PacketCommitted" for event in events),
            forecast=self._forecast(shipment, self.find(events, "ForecastSubmitted")) if shipment else None,
            proofHash=proof.payload["proof_hash"] if proof else None,
            validBps=proof.payload["valid_bps"] if proof else None,
            maxGapSeconds=proof.payload["max_gap_seconds"] if proof else None,
            breachSeconds=proof.payload["breach_seconds"] if proof else None,
        )

    def audit(self, ref: ShipmentRef) -> list[EventView]:
        return [EventView(
            event=event.event_name, payload=event.payload, transactionHash=event.transaction_hash,
            blockNumber=event.block_number, timestamp=event.chain_time, simulated=event.simulated,
        ) for event in self.queries.events(ref)]

    def temperature(self, ref: ShipmentRef) -> TemperatureView | None:
        shipment = self._shipment(ref)
        if shipment is None:
            return None
        events = self.queries.events(ref)
        packets = sorted(
            (event.payload for event in events if event.event_name == "PacketCommitted"),
            key=lambda packet: packet["seq"],
        )
        readings = []
        for packet in packets:
            document = json.loads(self.store.get_document(packet["packet_hash"]))
            for sample in document["samples"]:
                value = sample["temperatureMilliC"]
                readings.append(None if value is None else value / 1000)
        forecast = self.find(events, "ForecastSubmitted")
        return TemperatureView(
            minimumC=shipment.min_temp_deci_c / 10,
            maximumC=shipment.max_temp_deci_c / 10,
            forecastMinute=(forecast.payload["observed_until"] - shipment.started_at) // 60 if forecast else None,
            readings=readings,
        )

    def proof(self, ref: ShipmentRef) -> tuple[OracleShipment, TelemetryClosure] | None:
        shipment = self._shipment(ref)
        if shipment is None:
            return None
        event = self.find(self.queries.events(ref), "TelemetryClosed")
        return (shipment, TelemetryClosure(**event.payload)) if event else None

    @staticmethod
    def find(events: list[ShipmentEvent], name: str) -> ShipmentEvent | None:
        return next((event for event in reversed(events) if event.event_name == name), None)

    def _forecast(self, shipment: OracleShipment, event: ShipmentEvent | None) -> ForecastView:
        manifest_hash = self.model_manifest(shipment.ref, shipment.model_hash)
        try:
            manifest = json.loads(self.store.get_document(manifest_hash)) if manifest_hash else {}
        except DocumentUnavailable:
            manifest = {}
        common = {
            "thresholdBps": shipment.risk_threshold_bps, "modelHash": shipment.model_hash,
            "modelVersion": manifest.get("modelVersion"),
        }
        if event is None:
            operation = self.store.operation(shipment.ref, "forecast-v1")
            return ForecastView(
                **common,
                status=operation.status if operation else OperationStatus.WAITING_FOR_WINDOW,
                detail=operation.detail if operation else None,
            )
        payload = event.payload
        factors = []
        detail = None
        if manifest.get("modelVersion", "").startswith("lr-"):
            try:
                features = json.loads(self.store.get_document(payload["features_hash"]))["features"]
                factors = explain(ModelRelease(self.model_dir, shipment.model_hash, manifest_hash), features)
            except (DocumentUnavailable, FileNotFoundError):
                detail = "EXPLANATION_UNAVAILABLE"
        return ForecastView(
            **common, status=OperationStatus.CONFIRMED, scoreBps=payload["score_bps"],
            observedUntil=payload["observed_until"], featuresHash=payload["features_hash"],
            transactionHash=event.transaction_hash, factors=factors, detail=detail,
        )
