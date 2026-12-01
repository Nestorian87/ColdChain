"""Immutable commands submitted by the oracle to LR2."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PacketCommitment:
    seq: int
    packet_hash: str
    start: int
    end: int
    valid_bps: int

    @property
    def key(self) -> str:
        return f"packet-v1:{self.seq}"


@dataclass(frozen=True, slots=True)
class ForecastSubmission:
    score_bps: int
    model_hash: str
    features_hash: str
    observed_until: int

    @property
    def key(self) -> str:
        return "forecast-v1"


@dataclass(frozen=True, slots=True)
class TelemetryClosure:
    proof_hash: str
    packets_root: str
    breach_seconds: int
    valid_bps: int
    max_gap_seconds: int
    start: int
    end: int

    @property
    def key(self) -> str:
        return "close-v1"


OracleCommand = PacketCommitment | ForecastSubmission | TelemetryClosure
