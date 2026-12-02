"""Run an isolated 24-hour oracle replay against the LR2 v1 adapter."""

import argparse
import json
import logging
import os
from dataclasses import asdict
from pathlib import Path

from coldchain.adapters.postgres import PostgresOracleStorage
from coldchain.adapters.replay_fixture import DEMO_START, REGISTRY, ReplayClock, csv_replay, seed_replay
from coldchain.adapters.simulated_chain import SimulatedChain
from coldchain.oracle.storage import OperationStatus
from coldchain.oracle.worker import OracleWorker
from coldchain.shipments.domain import ShipmentRef
from coldchain.shipments.queries import ShipmentQueries
from coldchain.telemetry.packets import FORECAST_PACKETS, PACKET_SECONDS, SHIPMENT_PACKETS

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shipment", type=int, default=1)
    parser.add_argument("--source", type=int, default=0)
    parser.add_argument("--model-dir", type=Path, default=Path("artifacts/lr3"))
    parser.add_argument("--csv", type=Path, default=Path("data/raw/telemetry.csv"))
    parser.add_argument("--missing-prefix", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    dsn = os.environ["DATABASE_URL"]
    clock = ReplayClock(DEMO_START)
    chain = SimulatedChain(dsn, clock.read)
    storage = PostgresOracleStorage(dsn)
    storage.initialize()
    chain.initialize()

    ref = ShipmentRef(31337, REGISTRY, args.shipment)
    readings, age = csv_replay(args.csv, args.source)
    if args.missing_prefix:
        readings = tuple(row for row in readings if not 10 <= row.sample_seq < 19)
    seed_replay(chain, storage, ref, args.model_dir, age)
    worker = OracleWorker(chain, storage, args.model_dir, clock.read)
    checks = (
        ("forecast", FORECAST_PACKETS,
         OperationStatus.SKIPPED_INSUFFICIENT_DATA if args.missing_prefix else OperationStatus.CONFIRMED),
        ("proof", SHIPMENT_PACKETS, OperationStatus.CONFIRMED),
    )
    for label, hour, expected in checks:
        clock.now = DEMO_START + hour * PACKET_SECONDS
        actual = worker.run_shipment(ref, readings)
        if actual != expected:
            raise SystemExit(f"{label}: expected {expected}, got {actual}")

    queries: ShipmentQueries = chain
    output = {"mode": "simulated", "shipmentId": str(ref.shipment_id),
              "events": [asdict(event) for event in queries.events(ref)]}
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
