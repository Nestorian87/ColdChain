"""Serialize the final v1 proof from the shipment's committed packets."""

from collections.abc import Sequence

from coldchain.documents.canonical import canonical_json, sha256_hex
from coldchain.telemetry.measurements import summarize
from coldchain.telemetry.packets import SHIPMENT_PACKETS, Packet, contiguous_samples
from coldchain.telemetry.wire import initial_packets_root, shipment_fields


def proof_manifest(packets: Sequence[Packet], min_temp_deci_c: int, max_temp_deci_c: int) -> bytes:
    samples = contiguous_samples(packets, SHIPMENT_PACKETS)
    shipment = packets[0].shipment
    root = initial_packets_root(shipment)
    for packet in packets:
        root = packet.extend_root(root)
    summary = summarize(samples, min_temp_deci_c, max_temp_deci_c)
    return canonical_json({
        **shipment_fields(shipment),
        "kind": "telemetry-proof",
        "from": packets[0].start,
        "to": packets[-1].end,
        "packetsRoot": root,
        "packetHashes": [sha256_hex(packet.document_bytes()) for packet in packets],
        "breachSeconds": summary.breach_seconds,
        "validBps": summary.valid_bps,
        "maxGapSeconds": summary.max_gap_seconds,
    })
