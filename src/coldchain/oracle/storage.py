"""Ports for immutable documents and a durable operation journal."""

from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from coldchain.shipments.domain import ShipmentRef


class IntegrityError(ValueError):
    pass


class DocumentUnavailable(LookupError):
    pass


class OperationStatus(StrEnum):
    WAITING_FOR_WINDOW = "waiting_for_window"
    WAITING_FOR_PACKETS = "waiting_for_packets"
    READY = "ready"
    SUBMITTING = "submitting"
    SUBMITTED = "submitted"
    CONFIRMED = "confirmed"
    RETRY_PENDING = "retry_pending"
    FAILED = "failed"
    SKIPPED_INSUFFICIENT_DATA = "skipped_insufficient_data"


@dataclass(frozen=True, slots=True)
class JournalEntry:
    status: OperationStatus
    attempts: int = 0
    transaction_hash: str | None = None
    block_number: int | None = None
    retry_at: int | None = None
    detail: str | None = None


class DocumentReader(Protocol):
    def get_document(self, digest: str) -> bytes: ...


class DocumentStore(DocumentReader, Protocol):
    def put_document(self, body: bytes) -> str: ...


class OracleJournal(Protocol):
    def locked_shipment(self, ref: ShipmentRef) -> AbstractContextManager[bool]: ...

    def operation(self, ref: ShipmentRef, key: str) -> JournalEntry | None: ...

    def save_operation(self, ref: ShipmentRef, key: str, entry: JournalEntry) -> None: ...


class OracleStorage(DocumentStore, OracleJournal, Protocol):
    pass
