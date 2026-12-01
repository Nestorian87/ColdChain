"""ColdChain v1 document identity and packet commitments."""

from coldchain.documents.canonical import SCHEMA_VERSION, hash_bytes, sha256_hex
from coldchain.shipments.domain import ShipmentRef


def shipment_fields(shipment: ShipmentRef) -> dict:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "chainId": shipment.chain_id,
        "telemetryRegistry": shipment.telemetry_registry,
        "shipmentId": str(shipment.shipment_id),
    }


def initial_packets_root(shipment: ShipmentRef) -> str:
    return sha256_hex(
        b"ColdChainPackets:v1"
        + shipment.chain_id.to_bytes(32, "big")
        + bytes.fromhex(shipment.telemetry_registry[2:])
        + shipment.shipment_id.to_bytes(32, "big")
    )


def append_packet_root(
    previous_root: str, packet_hash: str, seq: int, start: int, end: int, valid_bps: int
) -> str:
    return sha256_hex(
        hash_bytes(previous_root)
        + hash_bytes(packet_hash)
        + seq.to_bytes(8, "big")
        + start.to_bytes(8, "big")
        + end.to_bytes(8, "big")
        + valid_bps.to_bytes(2, "big")
    )
