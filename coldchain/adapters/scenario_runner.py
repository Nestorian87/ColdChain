"""Compose the persistent demo replay with an isolated clock per invocation."""

from pathlib import Path

from coldchain.adapters.postgres import PostgresOracleStorage
from coldchain.adapters.replay_fixture import DEMO_START, ReplayClock, csv_replay, seed_replay
from coldchain.adapters.simulated_chain import SimulatedChain
from coldchain.oracle.storage import OperationStatus
from coldchain.oracle.worker import OracleWorker
from coldchain.shipments.domain import ShipmentRef
from coldchain.telemetry.packets import PACKET_SECONDS


class ReplayScenarios:
    def __init__(self, dsn: str, store: PostgresOracleStorage, model_dir: Path, csv_path: Path):
        self.dsn = dsn
        self.store = store
        self.model_dir = model_dir
        self.readings, self.age = csv_replay(csv_path, 0)

    def advance(self, ref: ShipmentRef, hour: int) -> OperationStatus:
        clock = ReplayClock(DEMO_START)
        chain = SimulatedChain(self.dsn, clock.read)
        seed_replay(chain, self.store, ref, self.model_dir, self.age)
        readings = self.readings
        if ref.shipment_id == 2:
            readings = tuple(row for row in readings if not 10 <= row.sample_seq < 19)
        clock.now = DEMO_START + hour * PACKET_SECONDS
        return OracleWorker(chain, self.store, self.model_dir, clock.read).run_shipment(ref, readings)
