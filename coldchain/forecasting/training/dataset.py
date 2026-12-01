"""Build chronological shipment-level datasets using the serving feature code."""

import csv
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import numpy as np
import pandas as pd

from coldchain.forecasting.features import FEATURE_ORDER, forecast_features
from coldchain.shipments.domain import ShipmentRef
from coldchain.telemetry.measurements import RawReading
from coldchain.telemetry.packets import FORECAST_PACKETS, SAMPLES_PER_PACKET, packetize

SEED = 24
HOLDOUT_SEED = 3183
HOLDOUT_COUNT = 400
FORECAST_SAMPLES = FORECAST_PACKETS * SAMPLES_PER_PACKET
DATASET_REGISTRY = "0x" + "11" * 20


def _shipment_row(shipment_id: str, start: int, age: str, readings: list[RawReading]) -> dict:
    age_micro_hours = int(
        (Decimal(age) * 1_000_000).to_integral_value(rounding=ROUND_HALF_UP)
    )
    packets = packetize(
        readings, ShipmentRef(31337, DATASET_REGISTRY, 1), start, packet_count=FORECAST_PACKETS
    )
    return {
        "shipment_id": shipment_id,
        "started_at": start,
        **forecast_features(packets, age_micro_hours),
    }


def _frame(rows: list[dict], labels: dict[str, int]) -> pd.DataFrame:
    frame = pd.DataFrame(rows).sort_values(["started_at", "shipment_id"], ignore_index=True)
    if set(frame.shipment_id) != set(labels) or set(labels.values()) != {0, 1}:
        raise ValueError("Expected one binary outcome per shipment and both classes")
    frame["target"] = frame.shipment_id.map(labels)
    for feature in FEATURE_ORDER:
        frame[feature] = pd.to_numeric(frame[feature])
    return frame


def load_development(raw_dir: Path) -> pd.DataFrame:
    prefix_rows = defaultdict(list)
    with (raw_dir / "telemetry.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            if int(row["sample_index"]) < FORECAST_SAMPLES:
                prefix_rows[row["shipment_id"]].append(row)

    rows = []
    for shipment_id, prefix in prefix_rows.items():
        first = next(row for row in prefix if row["sample_index"] == "0")
        start = int(datetime.fromisoformat(first["timestamp"]).timestamp())
        rows.append(_shipment_row(
            f"lr1-{int(shipment_id):06}", start, first["initial_age_h"], [
                RawReading(int(row["sample_index"]), row["temperature_c"], row["humidity_pct"])
                for row in prefix
            ],
        ))

    labels = {}
    with (raw_dir / "simulation_outcomes.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            key = f"lr1-{int(row['shipment_id']):06}"
            if key in labels:
                raise ValueError(f"Duplicate outcome for shipment {key}")
            labels[key] = int(row["simulated_spoilage"])
    return _frame(rows, labels)


def chronological_split(development: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    # A cohort sharing its start time belongs wholly to one split.
    split_start = development.iloc[len(development) * 4 // 5].started_at
    train = development.loc[development.started_at < split_start]
    validation = development.loc[development.started_at >= split_start]
    if train.target.nunique() != 2 or validation.target.nunique() != 2:
        raise ValueError("Train and validation must each contain both classes")
    return train, validation


def generate_holdout(
    seed: int = HOLDOUT_SEED,
    perturb: Callable[[list[RawReading], int], list[RawReading]] | None = None,
) -> pd.DataFrame:
    """Independent replay of the LR1 synthetic process with a fixed new seed."""
    rng = np.random.default_rng(seed)
    epoch = int(datetime(2026, 6, 1, tzinfo=timezone.utc).timestamp())
    rows = []
    labels = {}
    for index in range(HOLDOUT_COUNT):
        mode = rng.choice(4, p=[.42, .23, .23, .12])
        temperatures = 4.5 + .2 * index / HOLDOUT_COUNT + rng.normal(0, .35) + rng.normal(0, .35, 144)
        if mode:
            begin = int(rng.integers(12, 96))
            duration = int(rng.integers(8, 25) if mode == 1 else rng.integers(36, 100))
            temperatures[begin:begin + duration] += rng.uniform(3, 7) if mode == 1 else rng.uniform(6, 13)
        age = float(rng.uniform(0, 30))
        exposure = age + float(np.sum(2 ** ((temperatures - 4) / 10)) * (10 / 60))
        label = int(exposure + rng.normal(0, 4) > 56)
        humidity = np.clip(73 - .8 * (temperatures - 4) + rng.normal(0, 3, 144), 30, 99)
        temperatures[rng.random(144) < .003] = 45
        temperatures[rng.random(144) < .01] = np.nan
        humidity[rng.random(144) < .015] = np.nan
        key = f"holdout-{index:06}"
        readings = [
            RawReading(
                seq,
                None if np.isnan(temperatures[seq]) else str(temperatures[seq]),
                None if np.isnan(humidity[seq]) else str(humidity[seq]),
            )
            for seq in range(FORECAST_SAMPLES)
        ]
        if perturb is not None:
            readings = perturb(readings, index)
        rows.append(_shipment_row(key, epoch + index // 5 * 86400, str(age), readings))
        labels[key] = label
    return _frame(rows, labels)
