"""Canonical JSON and SHA-256 used by the ColdChain v1 documents."""

import hashlib
import json
import re

SCHEMA_VERSION = "coldchain-v1"
SAFE_INTEGER = 2**53 - 1


def _validate_json(value: object) -> None:
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, str) and value.isascii():
        return
    if isinstance(value, int) and abs(value) <= SAFE_INTEGER:
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _validate_json(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not key.isascii():
                raise ValueError("Document keys must be ASCII strings")
            _validate_json(item)
        return
    raise ValueError("Value cannot be represented in a canonical v1 document")


def canonical_json(document: dict) -> bytes:
    _validate_json(document)
    return json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return "0x" + hashlib.sha256(data).hexdigest()


def hash_bytes(value: str) -> bytes:
    if not re.fullmatch(r"0x[0-9a-f]{64}", value):
        raise ValueError("Expected a lowercase bytes32 hash")
    return bytes.fromhex(value[2:])
