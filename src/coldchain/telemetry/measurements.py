"""Normalize measurements and calculate coverage, gaps and excursion duration."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

SAMPLE_SECONDS = 600


def _number(value: str | None, minimum: int, maximum: int) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(value)
    except InvalidOperation:
        return None
    if number.is_finite() and minimum <= number <= maximum:
        return number
    return None


def _scaled(number: Decimal | None, scale: int) -> int | None:
    if number is None:
        return None
    quantum = Decimal(1) / scale
    rounded = number.quantize(quantum, rounding=ROUND_HALF_UP)
    return int(rounded * scale)


@dataclass(frozen=True, slots=True)
class RawReading:
    sample_seq: int
    temperature_c: str | None
    humidity_pct: str | None


@dataclass(frozen=True, slots=True)
class Sample:
    seq: int
    timestamp: int
    temperature_milli_c: int | None
    humidity_centi_pct: int | None
    quality: str

    @classmethod
    def from_reading(cls, reading: RawReading, started_at: int) -> "Sample":
        temperature = _scaled(_number(reading.temperature_c, -5, 30), 1000)
        humidity = _scaled(_number(reading.humidity_pct, 0, 100), 100)
        quality = "valid"
        if temperature is None:
            quality = "missing" if reading.temperature_c in ("", None) else "invalid"
        return cls(
            reading.sample_seq,
            started_at + reading.sample_seq * SAMPLE_SECONDS,
            temperature,
            humidity,
            quality,
        )

    def fields(self) -> dict:
        return {
            "sampleSeq": self.seq,
            "timestamp": self.timestamp,
            "temperatureMilliC": self.temperature_milli_c,
            "humidityCentiPct": self.humidity_centi_pct,
            "quality": self.quality,
        }


@dataclass(frozen=True, slots=True)
class TelemetrySummary:
    valid_bps: int
    max_gap_seconds: int
    breach_seconds: int


def summarize(samples: Sequence[Sample], min_temp_deci_c: int, max_temp_deci_c: int) -> TelemetrySummary:
    if not samples or min_temp_deci_c >= max_temp_deci_c:
        raise ValueError("Expected samples and an increasing temperature range")
    minimum = min_temp_deci_c * 100
    maximum = max_temp_deci_c * 100
    valid = breaches = gap = max_gap = 0
    for sample in samples:
        temperature = sample.temperature_milli_c
        if temperature is None:
            gap += 1
            max_gap = max(max_gap, gap)
        else:
            gap = 0
            valid += 1
            breaches += not minimum <= temperature <= maximum
    return TelemetrySummary(
        valid * 10000 // len(samples), max_gap * SAMPLE_SECONDS, breaches * SAMPLE_SECONDS
    )
