"""Compare the LR3 EVM workflow with an isolated PostgreSQL server."""

import argparse
import asyncio
import csv
import gzip
import json
import os
import platform
import re
import socket
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import Thread
from time import perf_counter, sleep

import httpx
import psycopg
import uvicorn
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from coldchain.adapters.ethereum import EthereumChain
from coldchain.adapters.postgres import PostgresOracleStorage
from coldchain.adapters.replay_fixture import DEMO_START, REGISTRY
from coldchain.adapters.simulated_chain import SimulatedChain
from coldchain.api.app import create_app
from coldchain.api.views import ShipmentViews
from coldchain.cli.evm_acceptance import accept
from coldchain.experiments import MODEL_DIR, central
from coldchain.experiments.load import load
from coldchain.experiments.reliability import check, new_schema

REPEATS = 5
COMPONENTS = ContextVar("components", default=None)


@contextmanager
def capture():
    values = defaultdict(float)
    token = COMPONENTS.set(values)
    try:
        yield values
    finally:
        COMPONENTS.reset(token)


class Timed:
    def __init__(self, adapter, group):
        self.adapter = adapter
        self.group = group

    def __getattr__(self, name):
        method = getattr(self.adapter, name)
        if not callable(method):
            return method

        def call(*args, **kwargs):
            values = COMPONENTS.get()
            if values is None:
                return method(*args, **kwargs)
            begin = perf_counter()
            try:
                return method(*args, **kwargs)
            finally:
                values[self.group] += (perf_counter() - begin) * 1000
                values[self.group + "_calls"] += 1

        return call


def build_app(chain, storage, model_dir, mode, dsn):
    query = Timed(chain, "rpc" if mode == "evm" else "sql")
    store = Timed(storage, "sql")
    views = ShipmentViews(31337, query.registry if mode == "evm" else REGISTRY, query, store,
                          query.registered_manifest, model_dir, lambda: [1])
    app = create_app(views, None, "lr4-local-experiment")
    if mode == "central":
        central.install(app, dsn, store, model_dir)

    @app.middleware("http")
    async def report(request, call_next):
        begin = perf_counter()
        with capture() as values:
            response = await call_next(request)
        for component in ("rpc", "sql"):
            response.headers[f"x-lr4-{component}-ms"] = f"{values[component]:.3f}"
        response.headers["x-lr4-server-ms"] = f"{(perf_counter() - begin) * 1000:.3f}"
        return response

    return app


@contextmanager
def serve(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = perf_counter() + 15
            while not server.started:
                if not thread.is_alive() or perf_counter() > deadline:
                    raise RuntimeError("The LR4 local API did not start")
                sleep(.01)
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=15)


def evm_runs(chain, store, model_dir):
    results = []
    receipts = []
    for repeat in range(1, REPEATS + 1):
        for missing in (False, True):
            stages = {}

            def observe(stage, elapsed):
                stages[stage] = elapsed

            begin = perf_counter()
            with capture() as components:
                result = accept(Timed(chain, "rpc"), Timed(store, "sql"), missing,
                                model_dir=model_dir, observe=observe)
            elapsed = (perf_counter() - begin) * 1000
            txs = {digest: (label, None) for label, digest in result["receipts"].items()}
            for event in chain.events(chain.ref(int(result["shipmentId"]))):
                if event.event_name == "PacketCommitted":
                    txs[event.transaction_hash] = ("commitPacket", event.payload["seq"])
            for digest, (label, sequence) in txs.items():
                receipt = chain.web3.eth.get_transaction_receipt(digest)
                receipts.append({
                    "repeat": repeat, "mode": result["mode"], "operation": label,
                    "packet_sequence": sequence, "gas_used": receipt.gasUsed, "hash": digest,
                    "block": receipt.blockNumber,
                })
            results.append({
                **result, "repeat": repeat, "architecture": "evm", "stages_ms": stages,
                "components": dict(components), "total_ms": elapsed,
            })
            print(f"EVM {repeat}/{REPEATS} {result['mode']}: {elapsed:.0f} ms", flush=True)
    return results, receipts


def central_runs(url):
    results = []
    with httpx.Client(base_url=url, timeout=60, trust_env=False) as client:
        client.post("/api/session", json={"role": "buyer"}).raise_for_status()
        for repeat in range(1, REPEATS + 1):
            for missing in (False, True):
                shipment_id = 1000 + (repeat - 1) * 2 + 1 + missing
                stages = {}

                def step(label, path, **params):
                    begin = perf_counter()
                    for attempt in range(3):
                        response = client.post(f"/lab/shipments/{shipment_id}/{path}", params=params)
                        response.raise_for_status()
                        data = response.json()
                        if data.get("status") not in {"retry_pending", "waiting_for_packets"} or attempt == 2:
                            break
                        sleep(2)
                    stages[label] = (perf_counter() - begin) * 1000
                    return data

                begin = perf_counter()
                step("shipmentStarted", "start")
                forecast = step("oracleForecastWindow", "oracle/12", missing=missing)
                if forecast["status"] != ("skipped_insufficient_data" if missing else "confirmed"):
                    raise RuntimeError(f"Unexpected central forecast result {forecast}")
                proof = step("oracleCloseWindow", "oracle/24", missing=missing)
                if proof["status"] != "confirmed":
                    raise RuntimeError("The centralized proof was not generated")
                result = step("settlement", "settle")
                if missing:
                    if result["state"] != "disputed":
                        raise RuntimeError("The centralized shipment did not enter dispute")
                    result = step("arbitration", "settle", arbitrate=True)
                elapsed = (perf_counter() - begin) * 1000
                if result["state"] != "settled" or result["buyerCreditWei"] + result["carrierCreditWei"] != central.FEE_WEI:
                    raise RuntimeError("Invalid centralized credits")
                results.append({
                    **result, "shipmentId": str(shipment_id), "repeat": repeat,
                    "mode": "missing" if missing else "normal",
                    "architecture": "central", "stages_ms": stages, "total_ms": elapsed,
                })
                print(f"PostgreSQL {repeat}/{REPEATS} {results[-1]['mode']}: {elapsed:.0f} ms", flush=True)
    return results


async def loads(url, mode, shipment, output, duration, repeats):
    with gzip.open(output / f"load-{mode}.csv.gz", "wt", encoding="utf-8", newline="") as file:
        writer = None
        for users in (10, 20, 50, 100, 150):
            count = 0
            async for row in load(url, mode, users, duration, repeats, shipment):
                if writer is None:
                    writer = csv.DictWriter(file, fieldnames=row.keys())
                    writer.writeheader()
                writer.writerow(row)
                count += 1
            print(f"{mode}: {users} users, {count} requests", flush=True)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def run(args):
    base = os.environ["LR4_DATABASE_URL"]
    if conninfo_to_dict(base).get("host") not in {"127.0.0.1", "localhost"}:
        raise ValueError("Use a dedicated local PostgreSQL database for LR4")
    if not args.rpc.startswith("http://127.0.0.1:"):
        raise ValueError("Use an isolated loopback Hardhat RPC for LR4")
    output = args.output
    args.model_dir = args.model_dir.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=True)
    chain = EthereumChain(args.rpc, args.deployment, Path("shared/abi"))
    if chain.chain_id != 31337:
        raise ValueError("This benchmark requires the local EVM")
    chain.unlocked_sender = chain.web3.eth.accounts[3]
    if args.reuse_evm_schema:
        evm_dsn = make_conninfo(base, options=f"-c search_path={args.reuse_evm_schema}", connect_timeout=5)
    else:
        evm_dsn = new_schema(base)
    evm_store = PostgresOracleStorage(evm_dsn)
    if args.reuse_evm_schema:
        evm = json.loads((output / "workflow-evm.json").read_text(encoding="utf-8"))
        if len(evm) != REPEATS * 2 or not (output / "workflow-gas.csv").is_file():
            raise RuntimeError("The saved EVM series is incomplete")
        for result in evm:
            ref = chain.ref(int(result["shipmentId"]))
            closure = chain.confirmed_operation(ref, "close-v1")
            if closure is None or closure.command.proof_hash != result["proofHash"]:
                raise RuntimeError("The saved EVM series belongs to a different deployment")
            evm_store.get_document(result["proofHash"])
    else:
        evm_store.initialize()
        evm, receipts = evm_runs(chain, evm_store, args.model_dir)
        write_json(output / "workflow-evm.json", evm)
        with (output / "workflow-gas.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=receipts[0].keys())
            writer.writeheader()
            writer.writerows(receipts)
        print(f"EVM data stored in schema {conninfo_to_dict(evm_dsn)['options'].split('=')[1]}", flush=True)

    if args.reuse_central_schema:
        central_dsn = make_conninfo(base, options=f"-c search_path={args.reuse_central_schema}", connect_timeout=5)
    else:
        central_dsn = new_schema(base)
    central_store = PostgresOracleStorage(central_dsn)
    central_store.initialize()
    simulated = SimulatedChain(central_dsn, lambda: DEMO_START)
    simulated.initialize()
    central_app = build_app(simulated, central_store, args.model_dir, "central", central_dsn)
    evm_app = build_app(chain, evm_store, args.model_dir, "evm", evm_dsn)
    with serve(central_app) as central_url, serve(evm_app) as evm_url:
        if args.reuse_central_schema:
            baseline = json.loads((output / "workflow-central.json").read_text(encoding="utf-8"))
            for result in baseline:
                central_store.get_document(result["proofHash"])
        else:
            baseline = central_runs(central_url)
        fields = ("mode", "repeat", "validBps", "maxGapSeconds", "breachSeconds", "buyerCreditWei", "carrierCreditWei")
        for left, right in zip(evm, baseline, strict=True):
            if any(left[key] != right[key] for key in fields):
                raise RuntimeError("The architectures produced different coverage or payouts")
        write_json(output / "workflow-central.json", baseline)
        print(f"Central data stored in schema {conninfo_to_dict(central_dsn)['options'].split('=')[1]}", flush=True)

        check(base, evm_dsn, chain, evm_store, evm, args.model_dir, output)
        if args.load_seconds:
            asyncio.run(loads(evm_url, "evm", int(evm[0]["shipmentId"]), output, args.load_seconds, REPEATS))
            asyncio.run(loads(central_url, "central", int(baseline[0]["shipmentId"]), output, args.load_seconds, REPEATS))
    with psycopg.connect(base) as connection:
        postgres = connection.info.server_version
    write_json(output / "environment.json", {
        "python": platform.python_version(), "platform": platform.platform(),
        "architecture": platform.machine(), "logicalCpus": os.cpu_count(),
        "postgresVersion": postgres, "loadRunSeconds": args.load_seconds,
        "loadRepeats": REPEATS, "localChain": 31337,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc", default="http://127.0.0.1:18545")
    parser.add_argument("--deployment", type=Path, default=Path(".coldchain/lr4-evm/deployment.json"))
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIR)
    parser.add_argument("--output", type=Path, default=Path("docs/lr4/results"))
    parser.add_argument("--load-seconds", type=float, default=3)
    parser.add_argument("--reuse-evm-schema", help="Continue from saved EVM results and their original local database schema")
    parser.add_argument("--reuse-central-schema", help="Continue from saved central results and their original local database schema")
    args = parser.parse_args()
    if args.load_seconds < 0:
        parser.error("--load-seconds cannot be negative")
    for schema in (args.reuse_evm_schema, args.reuse_central_schema):
        if schema and not re.fullmatch(r"lr4_[0-9a-f]{32}", schema):
            parser.error("Expected an isolated LR4 schema")
    run(args)
