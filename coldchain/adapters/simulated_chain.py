"""Persistent LR2 v1 simulation for the oracle's integration scenarios."""

from collections.abc import Callable
from dataclasses import asdict
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from coldchain.adapters.postgres import shipment_key
from coldchain.adapters.simulated_telemetry import TelemetryState, apply_command, validate_hash
from coldchain.documents.canonical import sha256_hex
from coldchain.oracle.chain import ChainRejected, ConfirmedOperation, Receipt, ReceiptState
from coldchain.oracle.commands import ForecastSubmission, OracleCommand, PacketCommitment, TelemetryClosure
from coldchain.shipments.domain import OracleShipment, ShipmentRef, ShipmentState
from coldchain.shipments.queries import ShipmentEvent
from coldchain.telemetry.wire import initial_packets_root

EVENT_TYPES = {
    PacketCommitment: "PacketCommitted",
    ForecastSubmission: "ForecastSubmitted",
    TelemetryClosure: "TelemetryClosed",
}
COMMAND_TYPES = {event: command for command, event in EVENT_TYPES.items()}
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS coldchain_sim_models (
        chain_id bigint NOT NULL, registry text NOT NULL, model_hash text NOT NULL,
        manifest_hash text NOT NULL, PRIMARY KEY (chain_id, registry, model_hash)
    )""",
    """CREATE TABLE IF NOT EXISTS coldchain_sim_shipments (
        chain_id bigint NOT NULL, registry text NOT NULL, shipment_id numeric(78, 0) NOT NULL,
        shipment jsonb NOT NULL, packet_count integer NOT NULL DEFAULT 0,
        packets_root text NOT NULL, has_forecast boolean NOT NULL DEFAULT false,
        closed boolean NOT NULL DEFAULT false,
        PRIMARY KEY (chain_id, registry, shipment_id)
    )""",
    """CREATE TABLE IF NOT EXISTS coldchain_sim_events (
        block_number bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        chain_id bigint NOT NULL, registry text NOT NULL, shipment_id numeric(78, 0) NOT NULL,
        operation text NOT NULL, event_name text NOT NULL, payload jsonb NOT NULL,
        transaction_hash text UNIQUE NOT NULL, chain_time bigint NOT NULL,
        UNIQUE (chain_id, registry, shipment_id, operation)
    )""",
)


class SimulatedChain:
    def __init__(self, dsn: str, clock: Callable[[], int], *, oracle_authorized: bool = True):
        self.dsn = dsn
        self.clock = clock
        self.oracle_authorized = oracle_authorized

    def initialize(self) -> None:
        with psycopg.connect(self.dsn) as connection:
            for statement in SCHEMA:
                connection.execute(statement)

    def chain_time(self) -> int:
        return self.clock()

    def seed_started_shipment(self, shipment: OracleShipment, manifest_hash: str) -> None:
        ref = shipment.ref
        if shipment.state != ShipmentState.IN_TRANSIT:
            raise ChainRejected("InvalidState")
        validate_hash(shipment.model_hash)
        validate_hash(manifest_hash)
        validate_hash(shipment.metadata_hash)
        fields = asdict(shipment)
        del fields["ref"]
        with psycopg.connect(self.dsn) as connection:
            registered = connection.execute(
                """INSERT INTO coldchain_sim_models VALUES (%s, %s, %s, %s)
                   ON CONFLICT DO NOTHING RETURNING model_hash""",
                (ref.chain_id, ref.telemetry_registry, shipment.model_hash, manifest_hash),
            ).fetchone()
            if self._manifest(connection, ref, shipment.model_hash) != manifest_hash:
                raise ChainRejected("ModelAlreadyRegistered")
            if registered is not None:
                self._insert_event(connection, ref, f"model-v1:{shipment.model_hash}", "ModelRegistered", {
                    "model_hash": shipment.model_hash, "manifest_hash": manifest_hash,
                }, self.chain_time(), shipment_id=0)
            connection.execute(
                """INSERT INTO coldchain_sim_shipments
                       (chain_id, registry, shipment_id, shipment, packets_root)
                   VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (*shipment_key(ref), Jsonb(fields), initial_packets_root(ref)),
            )
            existing = connection.execute(
                """SELECT shipment FROM coldchain_sim_shipments
                   WHERE (chain_id, registry, shipment_id) = (%s, %s, %s)""", shipment_key(ref),
            ).fetchone()[0]
            if existing != fields:
                raise ChainRejected("ShipmentAlreadyExists")

    def _manifest(self, connection, ref: ShipmentRef, model_hash: str) -> str | None:
        row = connection.execute(
            """SELECT manifest_hash FROM coldchain_sim_models
               WHERE (chain_id, registry, model_hash) = (%s, %s, %s)""",
            (ref.chain_id, ref.telemetry_registry, model_hash),
        ).fetchone()
        return None if row is None else (row["manifest_hash"] if isinstance(row, dict) else row[0])

    def registered_manifest(self, ref: ShipmentRef, model_hash: str) -> str | None:
        with psycopg.connect(self.dsn) as connection:
            return self._manifest(connection, ref, model_hash)

    def shipment(self, ref: ShipmentRef) -> OracleShipment:
        with psycopg.connect(self.dsn) as connection:
            row = connection.execute(
                """SELECT shipment FROM coldchain_sim_shipments
                   WHERE (chain_id, registry, shipment_id) = (%s, %s, %s)""", shipment_key(ref),
            ).fetchone()
        if row is None:
            raise ChainRejected("UnknownShipment")
        fields = row[0]
        fields["state"] = ShipmentState(fields["state"])
        return OracleShipment(ref=ref, **fields)

    def confirmed_operation(self, ref: ShipmentRef, key: str) -> ConfirmedOperation | None:
        with psycopg.connect(self.dsn, row_factory=dict_row) as connection:
            row = connection.execute(
                """SELECT * FROM coldchain_sim_events
                   WHERE (chain_id, registry, shipment_id, operation) = (%s, %s, %s, %s)""",
                (*shipment_key(ref), key),
            ).fetchone()
        if row is None:
            return None
        stored_command = COMMAND_TYPES[row["event_name"]](**row["payload"])
        return ConfirmedOperation(stored_command, self._receipt(row))

    def receipt(self, tx_hash: str) -> Receipt | None:
        with psycopg.connect(self.dsn, row_factory=dict_row) as connection:
            row = connection.execute(
                "SELECT * FROM coldchain_sim_events WHERE transaction_hash = %s", (tx_hash,)
            ).fetchone()
        return None if row is None else self._receipt(row)

    @staticmethod
    def _receipt(row: dict) -> Receipt:
        return Receipt(row["transaction_hash"], ReceiptState.CONFIRMED, row["block_number"], simulated=True)

    def events(self, ref: ShipmentRef) -> list[ShipmentEvent]:
        with psycopg.connect(self.dsn, row_factory=dict_row) as connection:
            rows = connection.execute(
                """SELECT event_name, operation, payload, transaction_hash, block_number, chain_time,
                          true AS simulated
                   FROM coldchain_sim_events WHERE (chain_id, registry, shipment_id) = (%s, %s, %s)
                   ORDER BY block_number""",
                shipment_key(ref),
            ).fetchall()
        return [ShipmentEvent(**row) for row in rows]

    def submit(self, ref: ShipmentRef, command: OracleCommand) -> Receipt:
        if not self.oracle_authorized:
            raise ChainRejected("AccessControlUnauthorizedAccount")
        now = self.chain_time()
        with psycopg.connect(self.dsn, row_factory=dict_row) as connection:
            row = connection.execute(
                """SELECT * FROM coldchain_sim_shipments
                   WHERE (chain_id, registry, shipment_id) = (%s, %s, %s) FOR UPDATE""", shipment_key(ref),
            ).fetchone()
            if row is None:
                raise ChainRejected("UnknownShipment")
            shipment = OracleShipment(ref=ref, **row["shipment"])
            telemetry = TelemetryState(
                packet_count=row["packet_count"], packets_root=row["packets_root"],
                has_forecast=row["has_forecast"], closed=row["closed"],
            )
            model_registered = (
                isinstance(command, ForecastSubmission)
                and self._manifest(connection, shipment.ref, command.model_hash) is not None
            )
            apply_command(telemetry, shipment, command, now, model_registered=model_registered)
            connection.execute(
                """UPDATE coldchain_sim_shipments SET packet_count = %s, packets_root = %s,
                       has_forecast = %s, closed = %s
                   WHERE (chain_id, registry, shipment_id) = (%s, %s, %s)""",
                (telemetry.packet_count, telemetry.packets_root, telemetry.has_forecast, telemetry.closed,
                 *shipment_key(ref)),
            )
            event = self._insert_event(
                connection, ref, command.key, EVENT_TYPES[type(command)], asdict(command), now,
                shipment_id=ref.shipment_id,
            )
            return self._receipt(event)

    @staticmethod
    def _insert_event(connection, ref: ShipmentRef, key: str, name: str, payload: dict, now: int, *, shipment_id: int):
        return connection.execute(
            """INSERT INTO coldchain_sim_events
                   (chain_id, registry, shipment_id, operation, event_name, payload, transaction_hash, chain_time)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING transaction_hash, block_number""",
            (ref.chain_id, ref.telemetry_registry, shipment_id, key, name, Jsonb(payload),
             sha256_hex(b"ColdChainSimulation:v1:" + uuid4().bytes), now),
        ).fetchone()
