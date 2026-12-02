"""PostgreSQL persistence for immutable documents and the oracle journal."""

from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from coldchain.oracle.storage import DocumentUnavailable, IntegrityError, JournalEntry, OperationStatus
from coldchain.documents.canonical import hash_bytes, sha256_hex
from coldchain.shipments.domain import ShipmentRef

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS coldchain_documents (
        digest text PRIMARY KEY, body bytea NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS coldchain_oracle_operations (
        chain_id bigint NOT NULL, registry text NOT NULL, shipment_id numeric(78, 0) NOT NULL,
        operation text NOT NULL, status text NOT NULL, attempts integer NOT NULL,
        transaction_hash text, block_number bigint, retry_at bigint, detail text,
        updated_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (chain_id, registry, shipment_id, operation)
    )""",
    """CREATE TABLE IF NOT EXISTS coldchain_oracle_journal (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        chain_id bigint NOT NULL, registry text NOT NULL, shipment_id numeric(78, 0) NOT NULL,
        operation text NOT NULL, status text NOT NULL, attempts integer NOT NULL,
        transaction_hash text, block_number bigint, retry_at bigint, detail text,
        created_at timestamptz NOT NULL DEFAULT now()
    )""",
)


def shipment_key(ref: ShipmentRef) -> tuple[int, str, int]:
    return ref.chain_id, ref.telemetry_registry, ref.shipment_id


class PostgresOracleStorage:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def initialize(self) -> None:
        with psycopg.connect(self.dsn) as connection:
            for statement in SCHEMA:
                connection.execute(statement)

    @contextmanager
    def locked_shipment(self, ref: ShipmentRef):
        key = ":".join(map(str, shipment_key(ref)))
        with psycopg.connect(self.dsn, autocommit=True) as connection:
            acquired = connection.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (key,)
            ).fetchone()[0]
            # Closing this dedicated connection releases its session lock even after an error.
            yield acquired

    def put_document(self, body: bytes) -> str:
        digest = sha256_hex(body)
        with psycopg.connect(self.dsn) as connection:
            connection.execute(
                "INSERT INTO coldchain_documents VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (digest, body),
            )
        if self.get_document(digest) != body:
            raise IntegrityError("INTEGRITY_MISMATCH")
        return digest

    def get_document(self, digest: str) -> bytes:
        hash_bytes(digest)
        with psycopg.connect(self.dsn) as connection:
            row = connection.execute(
                "SELECT body FROM coldchain_documents WHERE digest = %s", (digest,)
            ).fetchone()
        if row is None:
            raise DocumentUnavailable("DATA_UNAVAILABLE")
        body = bytes(row[0])
        if sha256_hex(body) != digest:
            raise IntegrityError("INTEGRITY_MISMATCH")
        return body

    def operation(self, ref: ShipmentRef, key: str) -> JournalEntry | None:
        with psycopg.connect(self.dsn, row_factory=dict_row) as connection:
            row = connection.execute(
                """SELECT status, attempts, transaction_hash, block_number, retry_at, detail
                   FROM coldchain_oracle_operations
                   WHERE (chain_id, registry, shipment_id, operation) = (%s, %s, %s, %s)""",
                (*shipment_key(ref), key),
            ).fetchone()
        if row is None:
            return None
        row["status"] = OperationStatus(row["status"])
        return JournalEntry(**row)

    def save_operation(self, ref: ShipmentRef, key: str, entry: JournalEntry) -> None:
        values = (
            *shipment_key(ref), key, entry.status.value, entry.attempts, entry.transaction_hash,
            entry.block_number, entry.retry_at, entry.detail,
        )
        with psycopg.connect(self.dsn) as connection:
            updated = connection.execute(
                """INSERT INTO coldchain_oracle_operations
                       (chain_id, registry, shipment_id, operation, status, attempts,
                        transaction_hash, block_number, retry_at, detail)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (chain_id, registry, shipment_id, operation) DO UPDATE SET
                       status = EXCLUDED.status, attempts = EXCLUDED.attempts,
                       transaction_hash = EXCLUDED.transaction_hash, block_number = EXCLUDED.block_number,
                       retry_at = EXCLUDED.retry_at, detail = EXCLUDED.detail, updated_at = now()
                   WHERE (coldchain_oracle_operations.status, coldchain_oracle_operations.attempts,
                          coldchain_oracle_operations.transaction_hash, coldchain_oracle_operations.block_number,
                          coldchain_oracle_operations.retry_at, coldchain_oracle_operations.detail)
                       IS DISTINCT FROM
                         (EXCLUDED.status, EXCLUDED.attempts, EXCLUDED.transaction_hash,
                          EXCLUDED.block_number, EXCLUDED.retry_at, EXCLUDED.detail)
                   RETURNING operation""",
                values,
            ).fetchone()
            if updated:
                connection.execute(
                    """INSERT INTO coldchain_oracle_journal
                           (chain_id, registry, shipment_id, operation, status, attempts,
                            transaction_hash, block_number, retry_at, detail)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    values,
                )
