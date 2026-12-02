"""Deliver an oracle command once and reconcile an uncertain chain response."""

import logging
from collections.abc import Callable
from dataclasses import replace

from coldchain.oracle.chain import ChainRejected, ChainUnavailable, OracleChain, Receipt, ReceiptState
from coldchain.oracle.commands import OracleCommand
from coldchain.oracle.storage import JournalEntry, OperationStatus, OracleJournal
from coldchain.shipments.domain import ShipmentRef

logger = logging.getLogger(__name__)


class OperationDelivery:
    def __init__(self, chain: OracleChain, journal: OracleJournal, wall_time: Callable[[], int]):
        self.chain = chain
        self.journal = journal
        self.wall_time = wall_time

    def submit(self, ref: ShipmentRef, command: OracleCommand) -> OperationStatus:
        key = command.key
        entry = self.journal.operation(ref, key) or JournalEntry(OperationStatus.READY)
        if entry.status == OperationStatus.FAILED:
            return entry.status
        try:
            confirmed = self.chain.confirmed_operation(ref, key)
            if confirmed is not None:
                if confirmed.command != command:
                    raise ChainRejected("CommittedPayloadMismatch")
                return self.record_receipt(ref, key, entry, confirmed.receipt)
            if entry.transaction_hash is not None:
                receipt = self.chain.receipt(entry.transaction_hash)
                if receipt is None or receipt.state in (ReceiptState.PENDING, ReceiptState.CONFIRMED):
                    # Wait for the receipt and its expected event rather than resending.
                    if entry.status != OperationStatus.CONFIRMED:
                        self.journal.save_operation(ref, key, replace(entry, status=OperationStatus.SUBMITTED, detail=None))
                    return OperationStatus.SUBMITTED
                if receipt.state == ReceiptState.REVERTED:
                    raise ChainRejected("TransactionReverted")
                entry = replace(entry, transaction_hash=None)
            if entry.status == OperationStatus.CONFIRMED:
                # A vanished confirmed event requires chain reconciliation.
                return OperationStatus.RETRY_PENDING
            if entry.retry_at is not None and entry.retry_at > self.wall_time():
                return OperationStatus.RETRY_PENDING

            self.journal.save_operation(ref, key, entry)
            entry = replace(entry, status=OperationStatus.SUBMITTING, attempts=entry.attempts + 1, retry_at=None, detail=None)
            self.journal.save_operation(ref, key, entry)
            receipt = self.chain.submit(ref, command)
            if receipt.state == ReceiptState.REVERTED:
                raise ChainRejected("TransactionReverted")
            return self.record_receipt(ref, key, entry, receipt)
        except ChainUnavailable as error:
            delay = min(60, 2 ** min(entry.attempts, 6))
            self.journal.save_operation(ref, key, replace(
                entry, status=OperationStatus.RETRY_PENDING,
                transaction_hash=error.tx_hash or entry.transaction_hash, retry_at=self.wall_time() + delay,
                detail=str(error),
            ))
            logger.warning("Temporary chain failure on %s for shipment %s: %s", key, ref.shipment_id, error)
            return OperationStatus.RETRY_PENDING
        except ChainRejected as error:
            self.journal.save_operation(ref, key, replace(entry, status=OperationStatus.FAILED, detail=str(error)))
            logger.error("Chain rejected %s for shipment %s: %s", key, ref.shipment_id, error)
            return OperationStatus.FAILED

    def record_receipt(self, ref: ShipmentRef, key: str, entry: JournalEntry, receipt: Receipt) -> OperationStatus:
        status = OperationStatus.SUBMITTED
        if receipt.state == ReceiptState.CONFIRMED:
            status = OperationStatus.CONFIRMED
        elif receipt.state == ReceiptState.DROPPED:
            status = OperationStatus.RETRY_PENDING
        self.journal.save_operation(ref, key, replace(
            entry, status=status, transaction_hash=receipt.tx_hash, block_number=receipt.block_number,
            retry_at=None, detail=None,
        ))
        return status
