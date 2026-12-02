"""Drive concurrent HTTP reads on a loopback ColdChain experiment server."""

import argparse
import asyncio
import csv
import gzip
from pathlib import Path
from time import perf_counter
from urllib.parse import urlparse

import httpx


async def load(url, mode, users, duration, repeats, shipment, *, sustained=False):
    target = urlparse(url)
    if target.scheme != "http" or target.hostname not in {"127.0.0.1", "localhost"}:
        raise ValueError("This benchmark targets a loopback server")
    endpoint = f"/api/shipments/{shipment}"
    limits = httpx.Limits(max_connections=users, max_keepalive_connections=users)
    async with httpx.AsyncClient(base_url=url, limits=limits, timeout=30, trust_env=False) as client:
        (await client.post("/api/session", json={"role": "buyer"})).raise_for_status()
        warmup = await client.get(endpoint)
        warmup.raise_for_status()
        if warmup.json()["state"] == "ready":
            raise RuntimeError("The benchmark shipment must have been replayed")
        for repeat in range(1, (1 if sustained else repeats) + 1):
            begin = perf_counter()
            deadline = begin + duration

            async def user(user_id):
                samples = []
                while (start := perf_counter()) < deadline:
                    try:
                        response = await client.get(endpoint)
                        status = response.status_code
                        components = response.headers
                    except httpx.RequestError:
                        status = 0
                        components = {}
                    stop = perf_counter()
                    elapsed = start - begin
                    window = 1 + min(repeats - 1, int(elapsed / (duration / repeats))) if sustained else repeat
                    samples.append({
                        "mode": mode, "users": users, "repeat": window, "user": user_id, "status": status,
                        "start_s": round(elapsed, 6), "ms": round((stop - start) * 1000, 3),
                        "rpc_ms": components.get("x-lr4-rpc-ms", ""),
                        "sql_ms": components.get("x-lr4-sql-ms", ""),
                        "server_ms": components.get("x-lr4-server-ms", ""),
                    })
                return samples

            batches = await asyncio.gather(*(user(user_id) for user_id in range(1, users + 1)))
            elapsed = perf_counter() - begin
            for samples in batches:
                for sample in samples:
                    sample["run_s"] = round(duration / repeats if sustained else elapsed, 6)
                    yield sample


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--mode", required=True)
    parser.add_argument("--users", type=int, nargs="+", default=[10, 20, 50, 100, 150])
    parser.add_argument("--duration", type=float, default=3)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--shipment", type=int, default=1)
    parser.add_argument("--sustained", action="store_true", help="Run continuously, then split the samples into reporting windows")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1 or args.duration <= 0 or any(users < 1 for users in args.users):
        parser.error("Expected positive repetitions, duration and concurrency")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    writer = None
    with gzip.open(args.output, "wt", encoding="utf-8", newline="") as file:
        for users in args.users:
            count = 0
            async for row in load(args.url, args.mode, users, args.duration, args.repeats, args.shipment,
                                  sustained=args.sustained):
                if writer is None:
                    writer = csv.DictWriter(file, fieldnames=row.keys())
                    writer.writeheader()
                writer.writerow(row)
                count += 1
            print(f"{args.mode}: {users} users, {count} requests", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
