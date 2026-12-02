"""Process the available telemetry windows for one on-chain shipment."""

import argparse
import json
import os
from pathlib import Path
from time import time

from coldchain.adapters.ethereum import EthereumChain
from coldchain.adapters.postgres import PostgresOracleStorage
from coldchain.adapters.replay_fixture import csv_replay
from coldchain.documents.canonical import sha256_hex
from coldchain.oracle.worker import OracleWorker


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shipment", type=int, required=True)
    parser.add_argument("--metadata", type=Path, required=True, help="Exact batch-metadata document bytes")
    parser.add_argument("--csv", type=Path, default=Path("data/raw/telemetry.csv"))
    parser.add_argument("--model-dir", type=Path, default=Path("artifacts/lr3"))
    args = parser.parse_args()
    chain = EthereumChain(
        os.environ["RPC_URL"], Path(os.environ["COLDCHAIN_DEPLOYMENT_MANIFEST"]), Path("shared/abi"),
        private_key=os.environ["ORACLE_PRIVATE_KEY"],
    )
    ref = chain.ref(args.shipment)
    shipment = chain.shipment(ref)
    metadata_body = args.metadata.read_bytes()
    if sha256_hex(metadata_body) != shipment.metadata_hash:
        raise SystemExit("Batch metadata digest differs from the contract")
    metadata = json.loads(metadata_body)
    readings, age = csv_replay(args.csv, metadata["replayId"])
    if age != metadata["initialAgeMicroHours"]:
        raise SystemExit("Batch age differs from the replay data")
    manifest = (args.model_dir / "model-manifest.json").read_bytes()
    expected = chain.registered_manifest(ref, shipment.model_hash)
    if sha256_hex(manifest) != expected:
        raise SystemExit("Model manifest digest differs from the registered model")
    store = PostgresOracleStorage(os.environ["DATABASE_URL"])
    store.initialize()
    store.put_document(metadata_body)
    store.put_document(manifest)
    status = OracleWorker(chain, store, args.model_dir, lambda: int(time())).run_shipment(ref, readings)
    print(json.dumps({"shipmentId": str(ref.shipment_id), "status": status}))


if __name__ == "__main__":
    main()
