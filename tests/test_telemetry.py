import hashlib
import json
import struct
import unittest

from coldchain.forecasting.features import feature_manifest, forecast_features, score_bps
from coldchain.documents.canonical import canonical_json
from coldchain.shipments.domain import ShipmentRef
from coldchain.telemetry.measurements import RawReading
from coldchain.telemetry.packets import packetize
from coldchain.telemetry.proof import proof_manifest
from coldchain.telemetry.wire import initial_packets_root


class TelemetryTests(unittest.TestCase):
    shipment = ShipmentRef(31337, "0x" + "11" * 20, 1)
    start = 1800000000

    def test_specification_packet(self):
        readings = [
            RawReading(0, "4.5", "73"), RawReading(1, "", "73.10"),
            RawReading(2, "4.6", "72.80"), RawReading(3, "4.5", "73"),
            RawReading(4, "4.4", "73.50"), RawReading(5, "4.5", ""),
        ]
        packet, = packetize(readings, self.shipment, self.start, packet_count=1)
        expected = (
            '{"chainId":31337,"from":1800000000,"kind":"telemetry-packet","packetSeq":0,'
            '"samples":[{"humidityCentiPct":7300,"quality":"valid","sampleSeq":0,"temperatureMilliC":4500,"timestamp":1800000000},'
            '{"humidityCentiPct":7310,"quality":"missing","sampleSeq":1,"temperatureMilliC":null,"timestamp":1800000600},'
            '{"humidityCentiPct":7280,"quality":"valid","sampleSeq":2,"temperatureMilliC":4600,"timestamp":1800001200},'
            '{"humidityCentiPct":7300,"quality":"valid","sampleSeq":3,"temperatureMilliC":4500,"timestamp":1800001800},'
            '{"humidityCentiPct":7350,"quality":"valid","sampleSeq":4,"temperatureMilliC":4400,"timestamp":1800002400},'
            '{"humidityCentiPct":null,"quality":"valid","sampleSeq":5,"temperatureMilliC":4500,"timestamp":1800003000}],'
            '"schemaVersion":"coldchain-v1","shipmentId":"1",'
            '"telemetryRegistry":"0x1111111111111111111111111111111111111111","to":1800003600}'
        ).encode()
        self.assertEqual(packet.document_bytes(), expected)
        self.assertEqual(packet.valid_bps, 8333)
        root0 = hashlib.sha256(
            b"ColdChainPackets:v1" + bytes(30) + b"\x7a\x69" + b"\x11" * 20 + bytes(31) + b"\x01"
        ).digest()
        root1 = hashlib.sha256(
            root0 + hashlib.sha256(expected).digest() + struct.pack(">QQQH", 0, self.start, self.start + 3600, 8333)
        ).hexdigest()
        self.assertEqual(initial_packets_root(self.shipment), "0x" + root0.hex())
        self.assertEqual(packet.extend_root("0x" + root0.hex()), "0x" + root1)

    def test_rounding_and_closed_window(self):
        packet, = packetize(
            [RawReading(0, "-1.2345", "73.005"), RawReading(1, "45", None),
             RawReading(2, "4.00049999999999999999999999999999", None)],
            self.shipment, self.start, packet_count=1,
        )
        self.assertEqual(packet.samples[0].temperature_milli_c, -1235)
        self.assertEqual(packet.samples[0].humidity_centi_pct, 7301)
        self.assertEqual(packet.samples[1].quality, "invalid")
        self.assertEqual(packet.samples[2].temperature_milli_c, 4000)
        self.assertEqual(packet.samples[5].quality, "missing")
        for sequences in ([0, 0], [6]):
            with self.subTest(sequences=sequences), self.assertRaises(ValueError):
                packetize(
                    [RawReading(seq, "4", "70") for seq in sequences],
                    self.shipment, self.start, packet_count=1,
                )

    def test_full_proof_uses_contiguous_gaps_and_global_coverage(self):
        readings = [
            RawReading(seq, "8.000" if seq != 2 else "8.001", "70")
            for seq in range(144) if seq not in (5, 6, 143)
        ]
        packets = packetize(readings, self.shipment, self.start, packet_count=24)
        proof = json.loads(proof_manifest(packets, 20, 80))
        self.assertEqual(proof["breachSeconds"], 600)
        self.assertEqual(proof["maxGapSeconds"], 1200)
        self.assertEqual(proof["validBps"], 9791)
        self.assertEqual(proof["to"], self.start + 86400)
        self.assertEqual(len(proof["packetHashes"]), 24)
        with self.assertRaises(ValueError):
            proof_manifest(tuple(reversed(packets)), 20, 80)

    def test_features_are_limited_to_the_first_twelve_packets(self):
        packets = packetize(
            [RawReading(0, "9", "70"), RawReading(1, "7", "80")],
            self.shipment, self.start, packet_count=12,
        )
        features = forecast_features(packets, 4250000)
        self.assertEqual(features, {
            "temp_mean": "8.000000", "temp_max": "9.000000", "temp_std": "1.414214",
            "humidity_mean": "75.000000", "minutes_above8": 10,
            "degree_hours_above8": "0.166667", "initial_age_h": "4.250000",
            "missing_fraction": "0.972222",
        })
        manifest = json.loads(feature_manifest(packets, 4250000, "0x" + "22" * 32, "0x" + "33" * 32))
        self.assertEqual(manifest["observedUntil"], self.start + 43200)
        self.assertEqual(len(manifest["packetHashes"]), 12)
        self.assertEqual(manifest["features"], features)
        with self.assertRaises(ValueError):
            forecast_features(packets[:-1], 4250000)

    def test_canonical_and_score_boundaries(self):
        for value in ("молоко", 1.5, float("nan"), 2**53):
            with self.subTest(value=value), self.assertRaises(ValueError):
                canonical_json({"value": value})
        self.assertEqual(score_bps(0.42495), 4250)
        self.assertEqual(score_bps(0.424949), 4249)
        self.assertEqual(score_bps(1), 10000)
        with self.assertRaises(ValueError):
            score_bps(float("nan"))
