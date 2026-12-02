import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from coldchain.oracle.integrity import verify_proof
from coldchain.oracle.storage import IntegrityError, OperationStatus
from coldchain.oracle.chain import ChainRejected, ChainUnavailable
from coldchain.oracle.commands import PacketCommitment, TelemetryClosure
from coldchain.shipments.domain import ShipmentRef
from coldchain.shipments.queries import ShipmentQueries
from coldchain.telemetry.packets import PACKET_SECONDS


@unittest.skipUnless(os.getenv("DATABASE_URL"), "PostgreSQL integration requires DATABASE_URL")
class OracleIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.conninfo import make_conninfo

        cls.base_dsn = os.environ["DATABASE_URL"]
        cls.schema = f"oracle_test_{uuid4().hex}"
        with psycopg.connect(cls.base_dsn) as connection:
            connection.execute(f"CREATE SCHEMA {cls.schema}")
        cls.addClassCleanup(cls.drop_schema)
        cls.dsn = make_conninfo(cls.base_dsn, options=f"-c search_path={cls.schema}")

    @classmethod
    def drop_schema(cls):
        import psycopg

        with psycopg.connect(cls.base_dsn) as connection:
            connection.execute(f"DROP SCHEMA {cls.schema} CASCADE")

    def prepare(self, shipment_id, *, lose_response=False):
        from coldchain.adapters.postgres import PostgresOracleStorage
        from coldchain.adapters.simulated_chain import SimulatedChain
        from coldchain.adapters.replay_fixture import DEMO_START, REGISTRY, ReplayClock, csv_replay, seed_replay
        from coldchain.oracle.worker import OracleWorker

        class LostResponseChain(SimulatedChain):
            def submit(self, ref, command):
                receipt = super().submit(ref, command)
                if isinstance(command, PacketCommitment) and command.seq == 0:
                    raise ChainUnavailable("response lost after commit")
                return receipt

        self.start = DEMO_START
        self.clock = ReplayClock(self.start)
        self.chain = (LostResponseChain if lose_response else SimulatedChain)(self.dsn, self.clock.read)
        self.storage = PostgresOracleStorage(self.dsn)
        self.storage.initialize()
        self.chain.initialize()
        self.ref = ShipmentRef(31337, REGISTRY, shipment_id)
        self.readings, age = csv_replay(Path("data/raw/telemetry.csv"), 0)
        self.model_dir = Path(os.getenv("COLDCHAIN_TEST_MODEL_DIR", "artifacts/lr3"))
        seed_replay(self.chain, self.storage, self.ref, self.model_dir, age)
        self.worker = OracleWorker(self.chain, self.storage, self.model_dir, self.clock.read)

    def test_restarts_reconcile_unknown_submission_and_preserve_evidence(self):
        from coldchain.oracle.worker import OracleWorker

        self.prepare(1, lose_response=True)
        self.assertEqual(self.worker.run_shipment(self.ref, self.readings), OperationStatus.WAITING_FOR_WINDOW)
        self.clock.now += 12 * PACKET_SECONDS
        self.assertEqual(self.worker.run_shipment(self.ref, self.readings), OperationStatus.RETRY_PENDING)
        self.assertEqual(len(self.chain.events(self.ref)), 1)
        restarted = OracleWorker(self.chain, self.storage, self.model_dir, self.clock.read)
        self.assertEqual(restarted.run_shipment(self.ref, self.readings), OperationStatus.CONFIRMED)
        entry = self.storage.operation(self.ref, "packet-v1:0")
        self.assertEqual((entry.attempts, entry.status), (1, OperationStatus.CONFIRMED))
        self.clock.now += 12 * PACKET_SECONDS
        self.assertEqual(restarted.run_shipment(self.ref, self.readings), OperationStatus.CONFIRMED)
        self.assertEqual(restarted.run_shipment(self.ref, self.readings), OperationStatus.CONFIRMED)
        audit: ShipmentQueries = self.chain
        events = audit.events(self.ref)
        self.assertEqual(len(events), 26)
        self.assertEqual([event.event_name for event in events][12], "ForecastSubmitted")
        closure = TelemetryClosure(**events[-1].payload)
        proof = json.loads(verify_proof(self.storage, self.chain.shipment(self.ref), closure))
        self.assertEqual(len(proof["packetHashes"]), 24)
        self.assertEqual(proof["packetsRoot"], events[-1].payload["packets_root"])

    def test_missing_prefix_produces_evidence_without_a_forecast(self):
        self.prepare(2)
        damaged = tuple(row for row in self.readings if not 10 <= row.sample_seq < 19)
        self.clock.now += 12 * PACKET_SECONDS
        with self.storage.locked_shipment(self.ref) as acquired:
            self.assertTrue(acquired)
            self.assertEqual(self.worker.run_shipment(self.ref, damaged), OperationStatus.WAITING_FOR_PACKETS)
        self.assertEqual(self.worker.run_shipment(self.ref, damaged), OperationStatus.SKIPPED_INSUFFICIENT_DATA)
        self.clock.now += 12 * PACKET_SECONDS
        self.assertEqual(self.worker.run_shipment(self.ref, damaged), OperationStatus.CONFIRMED)
        names = [event.event_name for event in self.chain.events(self.ref)]
        self.assertEqual(names, ["PacketCommitted"] * 24 + ["TelemetryClosed"])

    def test_forecast_recovers_after_the_model_files_return(self):
        self.prepare(4)
        self.clock.now += 12 * PACKET_SECONDS
        with TemporaryDirectory() as unavailable:
            self.worker.model_dir = Path(unavailable)
            self.assertEqual(self.worker.run_shipment(self.ref, self.readings), OperationStatus.RETRY_PENDING)
            self.assertEqual(len(self.chain.events(self.ref)), 12)
        self.worker.model_dir = self.model_dir
        self.assertEqual(self.worker.run_shipment(self.ref, self.readings), OperationStatus.CONFIRMED)
        self.assertEqual(len(self.chain.events(self.ref)), 13)

    def test_unavailable_model_does_not_block_closure_after_forecast_deadline(self):
        self.prepare(5)
        with TemporaryDirectory() as unavailable:
            self.worker.model_dir = Path(unavailable)
            self.clock.now += 12 * PACKET_SECONDS
            self.assertEqual(self.worker.run_shipment(self.ref, self.readings), OperationStatus.RETRY_PENDING)
            self.clock.now += 12 * PACKET_SECONDS
            self.assertEqual(self.worker.run_shipment(self.ref, self.readings), OperationStatus.CONFIRMED)
        events = [item.event_name for item in self.chain.events(self.ref)]
        self.assertEqual(events, ["PacketCommitted"] * 24 + ["TelemetryClosed"])
        self.assertEqual(self.storage.operation(self.ref, "forecast-v1").detail, "ForecastWindowClosed")

    def test_adapter_rejects_premature_packets_and_store_detects_tampering(self):
        import psycopg

        self.prepare(3)
        digest = self.storage.put_document(b'{"sample":1}')
        command = PacketCommitment(0, digest, self.start, self.start + PACKET_SECONDS, 10000)
        with self.assertRaisesRegex(ChainRejected, "InvalidWindow"):
            self.chain.submit(self.ref, command)
        with psycopg.connect(self.dsn) as connection:
            connection.execute("UPDATE coldchain_documents SET body = %s WHERE digest = %s", (b'{}', digest))
        with self.assertRaisesRegex(IntegrityError, "INTEGRITY_MISMATCH"):
            self.storage.get_document(digest)
