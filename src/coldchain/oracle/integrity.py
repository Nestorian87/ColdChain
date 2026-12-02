"""Verify proof bytes, linked packet bytes, and commitments against LR2 evidence."""

import json

from coldchain.documents.canonical import sha256_hex
from coldchain.oracle.commands import TelemetryClosure
from coldchain.oracle.storage import DocumentReader, IntegrityError
from coldchain.shipments.domain import OracleShipment
from coldchain.telemetry.measurements import Sample
from coldchain.telemetry.packets import SHIPMENT_PACKETS, Packet
from coldchain.telemetry.proof import proof_manifest


def verify_proof(storage: DocumentReader, shipment: OracleShipment, evidence: TelemetryClosure) -> bytes:
    proof_bytes = storage.get_document(evidence.proof_hash)
    try:
        if sha256_hex(proof_bytes) != evidence.proof_hash:
            raise ValueError("Proof bytes do not match the committed hash")
        document = json.loads(proof_bytes)
        hashes = document["packetHashes"]
        if not isinstance(hashes, list) or len(hashes) != SHIPMENT_PACKETS:
            raise ValueError("Wrong packet hash count")
        if (
            document["packetsRoot"] != evidence.packets_root
            or document["from"] != evidence.start
            or document["from"] != shipment.started_at
            or document["to"] != evidence.end
            or document["validBps"] != evidence.valid_bps
            or document["maxGapSeconds"] != evidence.max_gap_seconds
            or document["breachSeconds"] != evidence.breach_seconds
        ):
            raise ValueError("Proof disagrees with committed evidence")

        packets = []
        for digest in hashes:
            payload = storage.get_document(digest)
            raw = json.loads(payload)
            samples = tuple(Sample(
                sample["sampleSeq"], sample["timestamp"], sample["temperatureMilliC"],
                sample["humidityCentiPct"], sample["quality"],
            ) for sample in raw["samples"])
            packet = Packet(shipment.ref, raw["packetSeq"], samples)
            if packet.document_bytes() != payload or sha256_hex(payload) != digest:
                raise ValueError("Packet bytes or shipment domain are inconsistent")
            packets.append(packet)

        if proof_manifest(packets, shipment.min_temp_deci_c, shipment.max_temp_deci_c) != proof_bytes:
            raise ValueError("Packet sequence, aggregate or root is inconsistent")
    except (ValueError, TypeError, KeyError) as error:
        raise IntegrityError("INTEGRITY_MISMATCH") from error
    return proof_bytes
