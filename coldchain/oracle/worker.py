"""Coordinate the v1 telemetry lifecycle using persisted operation state."""

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

from coldchain.forecasting.features import feature_manifest
from coldchain.forecasting.release import ModelRelease
from coldchain.oracle.storage import (
    DocumentUnavailable, IntegrityError, JournalEntry, OperationStatus, OracleStorage,
)
from coldchain.oracle.chain import ChainRejected, ChainUnavailable, OracleChain
from coldchain.oracle.commands import ForecastSubmission, PacketCommitment, TelemetryClosure
from coldchain.oracle.delivery import OperationDelivery
from coldchain.shipments.domain import OracleShipment, ShipmentRef, ShipmentState
from coldchain.telemetry.measurements import RawReading, summarize
from coldchain.telemetry.packets import (
    FORECAST_PACKETS, PACKET_SECONDS, SAMPLES_PER_PACKET, SHIPMENT_PACKETS, Packet, contiguous_samples, packetize,
)
from coldchain.telemetry.proof import proof_manifest

logger = logging.getLogger(__name__)
TERMINAL = {OperationStatus.CONFIRMED, OperationStatus.FAILED, OperationStatus.SKIPPED_INSUFFICIENT_DATA}


class OracleWorker:
    def __init__(
        self, chain: OracleChain, storage: OracleStorage, model_dir: Path, wall_time: Callable[[], int]
    ):
        self.chain = chain
        self.storage = storage
        self.model_dir = model_dir
        self.delivery = OperationDelivery(chain, storage, wall_time)

    def run_shipment(self, ref: ShipmentRef, readings: Sequence[RawReading]) -> OperationStatus:
        with self.storage.locked_shipment(ref) as acquired:
            if not acquired:
                return OperationStatus.WAITING_FOR_PACKETS
            return self._process(ref, readings)

    def _process(self, ref: ShipmentRef, readings: Sequence[RawReading]) -> OperationStatus:
        try:
            shipment = self.chain.shipment(ref)
            now = self.chain.chain_time()
        except ChainUnavailable:
            logger.warning("Unable to read shipment %s from chain", ref.shipment_id)
            return OperationStatus.RETRY_PENDING

        if shipment.state not in (ShipmentState.IN_TRANSIT, ShipmentState.DELIVERED):
            return OperationStatus.WAITING_FOR_WINDOW
        elapsed = max(0, (now - shipment.started_at) // PACKET_SECONDS)
        count = min(SHIPMENT_PACKETS, elapsed)
        if not count:
            return self._note(ref, "forecast-v1", OperationStatus.WAITING_FOR_WINDOW)

        packets = packetize(
            (row for row in readings if row.sample_seq < count * SAMPLES_PER_PACKET),
            ref, shipment.started_at, packet_count=count,
        )
        forecast_status = OperationStatus.WAITING_FOR_WINDOW
        for packet in packets:
            command = PacketCommitment(
                packet.seq, self.storage.put_document(packet.document_bytes()),
                packet.start, packet.end, packet.valid_bps,
            )
            status = self.delivery.submit(ref, command)
            if status != OperationStatus.CONFIRMED:
                return status
            if packet.seq == FORECAST_PACKETS - 1:
                forecast_status = self._forecast(shipment, packets[:FORECAST_PACKETS], now)
                # Once the forecast window has closed, the remaining evidence can be committed independently.
                if count < SHIPMENT_PACKETS and forecast_status not in TERMINAL:
                    return forecast_status
        if count < FORECAST_PACKETS:
            return self._note(ref, "forecast-v1", forecast_status)
        if count < SHIPMENT_PACKETS:
            return forecast_status

        proof_bytes = proof_manifest(packets, shipment.min_temp_deci_c, shipment.max_temp_deci_c)
        proof = json.loads(proof_bytes)
        return self.delivery.submit(ref, TelemetryClosure(
            self.storage.put_document(proof_bytes), proof["packetsRoot"], proof["breachSeconds"],
            proof["validBps"], proof["maxGapSeconds"], proof["from"], proof["to"],
        ))

    def _forecast(self, shipment: OracleShipment, packets: Sequence[Packet], now: int) -> OperationStatus:
        ref = shipment.ref
        key = "forecast-v1"
        existing = self.storage.operation(ref, key)
        if existing is not None and existing.status in TERMINAL - {OperationStatus.CONFIRMED}:
            return existing.status
        readings = contiguous_samples(packets, FORECAST_PACKETS)
        quality = summarize(readings, shipment.min_temp_deci_c, shipment.max_temp_deci_c)
        if quality.valid_bps < shipment.min_valid_bps or quality.max_gap_seconds > shipment.max_gap_seconds:
            return self._note(
                ref, key, OperationStatus.SKIPPED_INSUFFICIENT_DATA,
                f"validBps={quality.valid_bps}; maxGapSeconds={quality.max_gap_seconds}",
            )
        try:
            confirmed = self.chain.confirmed_operation(ref, key)
            if confirmed is not None:
                command = confirmed.command
                if not isinstance(command, ForecastSubmission) or command.model_hash != shipment.model_hash:
                    raise ChainRejected("CommittedPayloadMismatch")
                return self.delivery.record_receipt(ref, key, existing or JournalEntry(OperationStatus.READY), confirmed.receipt)
            if now >= shipment.started_at + SHIPMENT_PACKETS * PACKET_SECONDS and (
                existing is None or existing.transaction_hash is None
            ):
                return self._note(ref, key, OperationStatus.FAILED, "ForecastWindowClosed")
            manifest_hash = self.chain.registered_manifest(ref, shipment.model_hash)
            if manifest_hash is None:
                raise ChainRejected("ModelNotRegistered")
            model = ModelRelease(self.model_dir, shipment.model_hash, manifest_hash)
            if model.threshold_bps != shipment.risk_threshold_bps:
                raise ChainRejected("ModelThresholdMismatch")
            metadata = json.loads(self.storage.get_document(shipment.metadata_hash))
            age = metadata["initialAgeMicroHours"]
            if type(age) is not int or age < 0:
                raise ValueError("Invalid initialAgeMicroHours")
            features = feature_manifest(packets, age, shipment.model_hash, shipment.metadata_hash)
            score = model.predict_bps(json.loads(features)["features"])
            command = ForecastSubmission(
                score, shipment.model_hash, self.storage.put_document(features), packets[-1].end
            )
        except (ChainUnavailable, DocumentUnavailable, FileNotFoundError) as error:
            return self._note(ref, key, OperationStatus.RETRY_PENDING, str(error))
        except (OSError, ChainRejected, IntegrityError, KeyError, TypeError, ValueError) as error:
            if existing is not None and existing.status == OperationStatus.CONFIRMED:
                raise
            return self._note(ref, key, OperationStatus.FAILED, str(error))
        return self.delivery.submit(ref, command)

    def _note(self, ref: ShipmentRef, key: str, status: OperationStatus, detail: str | None = None) -> OperationStatus:
        previous = self.storage.operation(ref, key)
        if previous is not None and previous.status in TERMINAL:
            return previous.status
        self.storage.save_operation(ref, key, replace(previous or JournalEntry(status), status=status, detail=detail))
        return status
