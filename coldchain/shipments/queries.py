"""Read-side contracts used by audit and shipment views."""

from dataclasses import dataclass
from typing import Protocol

from coldchain.shipments.domain import OracleShipment, ShipmentRef


@dataclass(frozen=True, slots=True)
class ShipmentEvent:
    event_name: str
    operation: str
    payload: dict[str, object]
    transaction_hash: str
    block_number: int
    chain_time: int
    simulated: bool


class ShipmentQueries(Protocol):
    def shipment(self, ref: ShipmentRef) -> OracleShipment: ...

    def events(self, ref: ShipmentRef) -> list[ShipmentEvent]: ...
