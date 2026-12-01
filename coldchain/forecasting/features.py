"""ML inputs computed identically for training and the oracle."""

from collections.abc import Sequence
from decimal import Decimal, ROUND_HALF_UP, localcontext
from statistics import mean, stdev

from coldchain.documents.canonical import canonical_json, hash_bytes, sha256_hex
from coldchain.telemetry.packets import FORECAST_PACKETS, Packet, contiguous_samples
from coldchain.telemetry.wire import shipment_fields

FEATURE_ORDER = (
    "temp_mean", "temp_max", "temp_std", "humidity_mean",
    "minutes_above8", "degree_hours_above8", "initial_age_h", "missing_fraction",
)


def _decimal_field(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP), "f")


def forecast_features(
    packets: Sequence[Packet], initial_age_micro_hours: int
) -> dict[str, int | str | None]:
    if initial_age_micro_hours < 0:
        raise ValueError("Initial age cannot be negative")
    samples = contiguous_samples(packets, FORECAST_PACKETS)
    with localcontext() as context:
        context.prec = 40
        temperatures = [
            Decimal(sample.temperature_milli_c) / 1000
            for sample in samples if sample.temperature_milli_c is not None
        ]
        humidities = [
            Decimal(sample.humidity_centi_pct) / 100
            for sample in samples if sample.humidity_centi_pct is not None
        ]
        excess = [value - 8 for value in temperatures if value > 8]
        return {
            "temp_mean": _decimal_field(mean(temperatures) if temperatures else None),
            "temp_max": _decimal_field(max(temperatures) if temperatures else None),
            "temp_std": _decimal_field(stdev(temperatures) if len(temperatures) > 1 else None),
            "humidity_mean": _decimal_field(mean(humidities) if humidities else None),
            "minutes_above8": len(excess) * 10,
            "degree_hours_above8": _decimal_field(sum(excess, Decimal(0)) / 6),
            "initial_age_h": _decimal_field(Decimal(initial_age_micro_hours) / 1_000_000),
            "missing_fraction": _decimal_field(Decimal(len(samples) - len(temperatures)) / len(samples)),
        }


def feature_manifest(
    packets: Sequence[Packet], initial_age_micro_hours: int, model_hash: str, metadata_hash: str
) -> bytes:
    hash_bytes(model_hash)
    hash_bytes(metadata_hash)
    features = forecast_features(packets, initial_age_micro_hours)
    return canonical_json({
        **shipment_fields(packets[0].shipment),
        "kind": "forecast-input",
        "modelHash": model_hash,
        "metadataHash": metadata_hash,
        "observedUntil": packets[-1].end,
        "packetHashes": [sha256_hex(packet.document_bytes()) for packet in packets],
        "featureOrder": FEATURE_ORDER,
        "features": features,
    })


def score_bps(probability: float) -> int:
    if not 0.0 <= probability <= 1.0:
        raise ValueError("Probability must be finite and between zero and one")
    return int((Decimal(str(probability)) * 10000).to_integral_value(rounding=ROUND_HALF_UP))
