"""Verify fault reporting and restore experimental PostgreSQL snapshots."""

import json
import socket
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from coldchain.adapters.postgres import PostgresOracleStorage
from coldchain.adapters.replay_fixture import DEMO_START, REGISTRY, ReplayClock, csv_replay, seed_replay
from coldchain.adapters.simulated_chain import SimulatedChain
from coldchain.api.app import create_app
from coldchain.api.views import ShipmentViews
from coldchain.documents.canonical import sha256_hex
from coldchain.oracle.chain import ChainUnavailable, Receipt, ReceiptState
from coldchain.oracle.integrity import verify_proof
from coldchain.oracle.storage import OperationStatus
from coldchain.oracle.worker import OracleWorker
from coldchain.shipments.domain import ShipmentRef
from coldchain.telemetry.packets import SAMPLES_PER_PACKET, packetize

TABLES = ("coldchain_documents", "coldchain_oracle_operations", "coldchain_oracle_journal")


def new_schema(base):
    schema = f"lr4_{uuid4().hex}"
    with psycopg.connect(base) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    return make_conninfo(base, options=f"-c search_path={schema}", connect_timeout=5)


class UnavailableOracle(SimulatedChain):
    def submit(self, ref, command):
        raise ChainUnavailable("ORACLE_UNAVAILABLE")


class RejectedTransaction(SimulatedChain):
    def submit(self, ref, command):
        return Receipt("0x" + "01" * 32, ReceiptState.REVERTED, 1, simulated=True)


def oracle_faults(dsn, store, model_dir, repeat):
    readings, age = csv_replay(Path("data/raw/telemetry.csv"), 0)
    findings = []
    for offset, issue, adapter, expected in (
        (0, "oracle_unavailable", UnavailableOracle, OperationStatus.RETRY_PENDING),
        (1, "transaction_rejected", RejectedTransaction, OperationStatus.FAILED),
    ):
        clock = ReplayClock(DEMO_START)
        sim = SimulatedChain(dsn, clock.read)
        ref = ShipmentRef(31337, REGISTRY, 100 + repeat * 2 + offset)
        seed_replay(sim, store, ref, model_dir, age)
        selected = adapter(dsn, clock.read)
        views = ShipmentViews(31337, REGISTRY, sim, store, sim.registered_manifest, model_dir, lambda: [ref.shipment_id])

        def replay(shipment, hour):
            clock.now = max(clock.now, DEMO_START + hour * 3600)
            return OracleWorker(selected, store, model_dir, clock.read).run_shipment(shipment, readings)

        with TestClient(create_app(views, replay, "lr4-fault-replay")) as client:
            client.post("/api/session", json={"role": "carrier"}).raise_for_status()
            path = f"/api/shipments/{ref.shipment_id}/replay/12"
            start = perf_counter()
            response = client.post(path)
            ms = (perf_counter() - start) * 1000
            response.raise_for_status()
            entry = store.operation(ref, "packet-v1:0")
            if response.json()["status"] != expected or entry.status != expected or sim.events(ref):
                raise RuntimeError(f"Incorrect durable result during {issue}")
            prefix = (row for row in readings if row.sample_seq < SAMPLES_PER_PACKET)
            packet = packetize(prefix, ref, DEMO_START, packet_count=1)[0]
            body = packet.document_bytes()
            if store.get_document(sha256_hex(body)) != body:
                raise RuntimeError(f"First packet was lost during {issue}")
            remaining = None
            restore_ms = None
            if offset == 0:
                selected = sim
                clock.now += 3
                start = perf_counter()
                resumed = client.post(path)
                restore_ms = (perf_counter() - start) * 1000
                resumed.raise_for_status()
                remaining = len(sim.events(ref))
                if resumed.json()["status"] != "confirmed" or remaining != 13:
                    raise RuntimeError("The oracle did not recover exactly once per operation")
            findings.append({
                "repeat": repeat, "check": issue, "http": response.status_code, "status": expected,
                "durableDetail": entry.detail, "ms": ms, "recoveryMs": restore_ms,
                "eventsDuringFailure": 0, "eventsAfterRecovery": remaining, "packetBytesPreserved": len(body),
            })
    return findings


def storage_fault(base, chain, store, shipment_id, model_dir, repeat):
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        dsn = make_conninfo(base, host="127.0.0.1", port=unused.getsockname()[1], connect_timeout=2)
        offline = PostgresOracleStorage(dsn)
        views = ShipmentViews(31337, chain.registry, chain, offline, chain.registered_manifest, model_dir, lambda: [shipment_id])
        path = f"/api/shipments/{shipment_id}/proof"
        with TestClient(create_app(views, None, "lr4-fault-storage")) as client:
            client.post("/api/session", json={"role": "buyer"}).raise_for_status()
            begin = perf_counter()
            failure = client.get(path)
            ms = (perf_counter() - begin) * 1000
            if failure.status_code != 503 or failure.json()["detail"] != "STORAGE_UNAVAILABLE":
                raise RuntimeError(f"Unexpected storage status {failure.status_code}")
            views.store = store
            begin = perf_counter()
            resumed = client.get(path)
            recovery_ms = (perf_counter() - begin) * 1000
            resumed.raise_for_status()
            proof = views.proof(chain.ref(shipment_id))
            if resumed.content != verify_proof(store, *proof):
                raise RuntimeError("Recovered proof does not match the confirmed shipment")
    return {"repeat": repeat, "check": "postgres_unavailable", "http": failure.status_code,
            "status": failure.json()["detail"], "ms": ms, "recoveryMs": recovery_ms,
            "recoveredProofBytes": len(resumed.content)}


def backup_and_restore(base, source, chain, shipment_id, repeat):
    snapshot = Path("artifacts/lr4/backups") / f"snapshot-{repeat}"
    snapshot.mkdir(parents=True, exist_ok=True)
    backed_up = datetime.now(timezone.utc)
    begin = perf_counter()
    with psycopg.connect(source) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        for table in TABLES:
            statement = sql.SQL("COPY {} TO STDOUT WITH (FORMAT binary)").format(sql.Identifier(table))
            with (snapshot / table).open("wb") as file, connection.cursor().copy(statement) as copy:
                for block in copy:
                    file.write(block)
    backup_ms = (perf_counter() - begin) * 1000

    begin = perf_counter()
    restored = new_schema(base)
    store = PostgresOracleStorage(restored)
    store.initialize()
    counts = {}
    with psycopg.connect(restored) as connection:
        for table in TABLES:
            statement = sql.SQL("COPY {} FROM STDIN WITH (FORMAT binary)").format(sql.Identifier(table))
            with (snapshot / table).open("rb") as file, connection.cursor().copy(statement) as copy:
                while block := file.read(65536):
                    copy.write(block)
            counts[table] = connection.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()[0]
        connection.execute("""SELECT setval(pg_get_serial_sequence('coldchain_oracle_journal', 'id'),
                              (SELECT max(id) FROM coldchain_oracle_journal))""")
    ref = chain.ref(shipment_id)
    shipment = chain.shipment(ref)
    command = chain.confirmed_operation(ref, "close-v1").command
    with psycopg.connect(source) as original, psycopg.connect(restored) as recovered:
        for table in TABLES:
            statement = sql.SQL("SELECT * FROM {} ORDER BY 1,2,3,4").format(sql.Identifier(table))
            if table == "coldchain_documents":
                statement = sql.SQL("SELECT * FROM coldchain_documents ORDER BY digest")
            if original.execute(statement).fetchall() != recovered.execute(statement).fetchall():
                raise RuntimeError(f"Restored rows differ in {table}")
    proof = verify_proof(store, shipment, command)
    restore_ms = (perf_counter() - begin) * 1000
    return {
        "repeat": repeat, "check": "postgres_restore", "status": "verified",
        "ms": restore_ms, "backupMs": backup_ms, "snapshotAtUtc": backed_up.isoformat(),
        "backupBytes": sum((snapshot / table).stat().st_size for table in TABLES), "rows": counts,
        "recoveredProofBytes": len(proof), "verifiedThroughSnapshot": True,
    }


def check(base, evm_dsn, chain, evm_store, evm, model_dir, output):
    fault_dsn = new_schema(base)
    fault_store = PostgresOracleStorage(fault_dsn)
    fault_store.initialize()
    SimulatedChain(fault_dsn, lambda: DEMO_START).initialize()
    results = []
    for repeat, normal in enumerate((row for row in evm if row["mode"] == "normal"), 1):
        shipment_id = int(normal["shipmentId"])
        results.extend(oracle_faults(fault_dsn, fault_store, model_dir, repeat))
        results.append(storage_fault(base, chain, evm_store, shipment_id, model_dir, repeat))
        results.append(backup_and_restore(base, evm_dsn, chain, shipment_id, repeat))
    (output / "reliability.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
