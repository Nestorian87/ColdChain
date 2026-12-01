"""Hourly packet assembly, validation and commitments."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from coldchain.documents.canonical import SAFE_INTEGER, canonical_json, sha256_hex
from coldchain.shipments.domain import ShipmentRef
from coldchain.telemetry.measurements import SAMPLE_SECONDS, RawReading, Sample
from coldchain.telemetry.wire import append_packet_root, shipment_fields

PACKET_SECONDS = 3600
SAMPLES_PER_PACKET = PACKET_SECONDS // SAMPLE_SECONDS
FORECAST_PACKETS = 12
SHIPMENT_PACKETS = 24


@dataclass(frozen=True, slots=True)
class Packet:
    shipment: ShipmentRef
    seq: int
    samples: tuple[Sample, ...]

    def __post_init__(self) -> None:
        if not 0 <= self.seq < SHIPMENT_PACKETS or len(self.samples) != SAMPLES_PER_PACKET:
            raise ValueError("Packet must cover six positions of a single shipment hour")
        start_seq = self.seq * SAMPLES_PER_PACKET
        for index, sample in enumerate(self.samples):
            if sample.seq != start_seq + index or sample.timestamp != self.start + index * SAMPLE_SECONDS:
                raise ValueError("Incorrect sequence or timestamp in packet")

    @property
    def start(self) -> int:
        return self.samples[0].timestamp

    @property
    def end(self) -> int:
        return self.start + PACKET_SECONDS

    @property
    def valid_bps(self) -> int:
        valid = sum(sample.temperature_milli_c is not None for sample in self.samples)
        return valid * 10000 // SAMPLES_PER_PACKET

    def document_bytes(self) -> bytes:
        return canonical_json({
            **shipment_fields(self.shipment),
            "kind": "telemetry-packet",
            "packetSeq": self.seq,
            "from": self.start,
            "to": self.end,
            "samples": [sample.fields() for sample in self.samples],
        })

    def extend_root(self, previous_root: str) -> str:
        return append_packet_root(
            previous_root, sha256_hex(self.document_bytes()), self.seq, self.start, self.end, self.valid_bps
        )


def packetize(
    readings: Iterable[RawReading], shipment: ShipmentRef, started_at: int, *, packet_count: int
) -> tuple[Packet, ...]:
    """Build a closed prefix of hourly windows, filling missing positions explicitly."""
    if not 1 <= packet_count <= SHIPMENT_PACKETS:
        raise ValueError("Invalid packet count")
    if not 0 <= started_at <= SAFE_INTEGER - SHIPMENT_PACKETS * PACKET_SECONDS:
        raise ValueError("Invalid Unix start time")

    count = packet_count * SAMPLES_PER_PACKET
    by_seq = {}
    for reading in readings:
        seq = reading.sample_seq
        if not 0 <= seq < count or seq in by_seq:
            raise ValueError("Reading outside the closed prefix or duplicate sample sequence")
        by_seq[seq] = reading

    packets = []
    for packet_seq in range(packet_count):
        start = packet_seq * SAMPLES_PER_PACKET
        samples = tuple(
            Sample.from_reading(by_seq.get(seq, RawReading(seq, None, None)), started_at)
            for seq in range(start, start + SAMPLES_PER_PACKET)
        )
        packets.append(Packet(shipment, packet_seq, samples))
    return tuple(packets)


def contiguous_samples(packets: Sequence[Packet], expected_count: int) -> tuple[Sample, ...]:
    if len(packets) != expected_count or expected_count <= 0:
        raise ValueError("Unexpected number of packets")
    shipment = packets[0].shipment
    started_at = packets[0].start
    readings = []
    for seq, packet in enumerate(packets):
        expected_start = started_at + seq * PACKET_SECONDS
        if packet.shipment != shipment or packet.seq != seq or packet.start != expected_start:
            raise ValueError("Packets must cover consecutive hours of the same shipment")
        readings.extend(packet.samples)
    return tuple(readings)
