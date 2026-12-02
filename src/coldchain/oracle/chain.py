"""Blockchain operations and confirmation states used by the oracle."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from coldchain.oracle.commands import OracleCommand
from coldchain.shipments.domain import OracleShipment, ShipmentRef


class ReceiptState(StrEnum):
    CONFIRMED = "confirmed"
    PENDING = "pending"
    REVERTED = "reverted"
    DROPPED = "dropped"


class ChainRejected(Exception):
    """A permanent business rejection in LR2 terms."""


class ChainUnavailable(Exception):
    """A temporary failure, possibly after submission."""

    def __init__(self, message: str, tx_hash: str | None = None):
        super().__init__(message)
        self.tx_hash = tx_hash


@dataclass(frozen=True, slots=True)
class Receipt:
    tx_hash: str
    state: ReceiptState
    block_number: int | None = None
    simulated: bool = False


@dataclass(frozen=True, slots=True)
class ConfirmedOperation:
    command: OracleCommand
    receipt: Receipt


class OracleChain(Protocol):
    def chain_time(self) -> int: ...

    def shipment(self, ref: ShipmentRef) -> OracleShipment: ...

    def registered_manifest(self, ref: ShipmentRef, model_hash: str) -> str | None: ...

    def confirmed_operation(self, ref: ShipmentRef, key: str) -> ConfirmedOperation | None: ...

    def receipt(self, tx_hash: str) -> Receipt | None: ...

    def submit(self, ref: ShipmentRef, command: OracleCommand) -> Receipt: ...
