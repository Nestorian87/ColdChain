"""Independently verify the shared canonical bytes and domain-separated packet roots."""
import hashlib
import json
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).digest()


def as_hex(data):
    return "0x" + data.hex()


def pack(value, width):
    return int(value).to_bytes(width, "big")


def main():
    directory = Path(__file__).resolve().parents[1] / "shared" / "examples"
    expected = json.loads((directory / "expected.json").read_bytes())
    for item in expected["documents"]:
        content = (directory / item["file"]).read_bytes()
        encoded = json.dumps(
            json.loads(content), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False,
        ).encode("utf-8")
        if encoded != content or as_hex(digest(content)) != item["hash"]:
            raise ValueError(f"Bad canonical bytes or SHA-256 for {item['file']}")

    domain = expected["domain"]
    root = digest(
        b"ColdChainPackets:v1"
        + pack(domain["chainId"], 32)
        + bytes.fromhex(domain["telemetryRegistry"][2:])
        + pack(domain["shipmentId"], 32)
    )
    for seq in range(24):
        content = (directory / "packets" / f"{seq:02}.json").read_bytes()
        packet = json.loads(content)
        valid_bps = sum(sample["temperatureMilliC"] is not None for sample in packet["samples"]) * 10000 // 6
        root = digest(
            root + digest(content) + pack(seq, 8) + pack(packet["from"], 8) + pack(packet["to"], 8) + pack(valid_bps, 2)
        )
        if as_hex(root) != expected["packetRootAfterEach"][seq]:
            raise ValueError(f"Bad packet root at sequence {seq}")

    if as_hex(root) != expected["packetsRoot"]:
        raise ValueError("Bad final packet root")
    negative = expected["negative"]
    actual_hash = as_hex(digest((directory / negative["file"]).read_bytes()))
    if actual_hash != negative["actualHash"] or actual_hash == negative["expectedHash"]:
        raise ValueError("Tampered proof example does not produce its documented mismatch")
    print(f"Verified {len(expected['documents'])} canonical files, 24 roots and the changed proof")


if __name__ == "__main__":
    main()
