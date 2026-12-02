"""Build an LR2 demo shipment from the checked-in telemetry replay."""

import csv
import json
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from coldchain.adapters.postgres import PostgresOracleStorage
from coldchain.adapters.simulated_chain import SimulatedChain
from coldchain.documents.canonical import SCHEMA_VERSION, canonical_json, sha256_hex
from coldchain.shipments.domain import OracleShipment, ShipmentRef, ShipmentState
from coldchain.telemetry.measurements import RawReading


REGISTRY = "0x" + "11" * 20
DEMO_START = 1800000000


@dataclass
class ReplayClock:
    now: int

    def read(self) -> int:
        return self.now


def csv_replay(csv_path: Path, source_id: int) -> tuple[tuple[RawReading, ...], int]:
    with csv_path.open(newline="", encoding="utf-8") as file:
        rows = [row for row in csv.DictReader(file) if int(row["shipment_id"]) == source_id]
    starts = [row["initial_age_h"] for row in rows if row["sample_index"] == "0"]
    if len(starts) != 1:
        raise ValueError(f"Source shipment {source_id} must have one starting observation")
    age = int((Decimal(starts[0]) * 1_000_000).to_integral_value(rounding=ROUND_HALF_UP))
    return tuple(
        RawReading(int(row["sample_index"]), row["temperature_c"], row["humidity_pct"]) for row in rows
    ), age


def seed_replay(
    chain: SimulatedChain, storage: PostgresOracleStorage, ref: ShipmentRef, model_dir: Path, initial_age: int
) -> None:
    release = json.loads((model_dir / "release.json").read_bytes())
    manifest = (model_dir / "model-manifest.json").read_bytes()
    pipeline = (model_dir / "pipeline.pkl").read_bytes()
    if sha256_hex(pipeline) != release["modelHash"] or sha256_hex(manifest) != release["manifestHash"]:
        raise ValueError("Release files do not match their digests")
    storage.put_document(manifest)
    metadata = storage.put_document(canonical_json({
        "schemaVersion": SCHEMA_VERSION, "kind": "batch-metadata", "initialAgeMicroHours": initial_age,
    }))
    shipment = OracleShipment(
        ref, DEMO_START, ShipmentState.IN_TRANSIT, release["modelHash"], metadata, release["thresholdBps"],
    )
    chain.seed_started_shipment(shipment, release["manifestHash"])
