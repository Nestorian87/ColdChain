"""Shipment identity, lifecycle and the terms needed by the oracle."""

import re
from dataclasses import dataclass
from enum import IntEnum


@dataclass(frozen=True, slots=True)
class ShipmentRef:
    chain_id: int
    telemetry_registry: str
    shipment_id: int

    def __post_init__(self) -> None:
        if not 0 < self.chain_id <= 2**53 - 1 or not 0 < self.shipment_id < 2**256:
            raise ValueError("Invalid shipment ID or chain ID")
        if not re.fullmatch(r"0x[0-9a-f]{40}", self.telemetry_registry):
            raise ValueError("Expected a lowercase telemetry registry address")
        if int(self.telemetry_registry, 16) == 0:
            raise ValueError("Telemetry registry address must be nonzero")


class ShipmentState(IntEnum):
    FUNDED = 0
    IN_TRANSIT = 1
    DELIVERED = 2
    PROPOSED = 3
    DISPUTED = 4
    SETTLED = 5
    CANCELLED = 6


@dataclass(frozen=True, slots=True)
class OracleShipment:
    ref: ShipmentRef
    started_at: int
    state: ShipmentState
    model_hash: str
    metadata_hash: str
    risk_threshold_bps: int
    min_valid_bps: int = 9000
    max_gap_seconds: int = 1200
    min_temp_deci_c: int = 20
    max_temp_deci_c: int = 80
