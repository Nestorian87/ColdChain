import json
import pickle
import tempfile
import unittest
from pathlib import Path

import pandas as pd
from sklearn.dummy import DummyClassifier
from sklearn.pipeline import make_pipeline

from coldchain.forecasting.training.dataset import chronological_split
from coldchain.forecasting.features import FEATURE_ORDER
from coldchain.forecasting.release import ModelRelease
from coldchain.documents.canonical import SCHEMA_VERSION, canonical_json, sha256_hex


class ModelReleaseTests(unittest.TestCase):
    def test_chronological_split_keeps_same_timestamp_together(self):
        frame = pd.DataFrame({
            "started_at": [1, 1, 2, 2, 3, 3, 4, 5, 5, 5],
            "target": [0, 1, 0, 1, 0, 1, 0, 0, 1, 0],
        })
        train, validation = chronological_split(frame)
        self.assertEqual((len(train), len(validation)), (7, 3))
        self.assertLess(train.started_at.max(), validation.started_at.min())

    def test_loading_validates_artifact_before_using_it(self):
        pipeline = make_pipeline(DummyClassifier(strategy="prior"))
        pipeline.fit(pd.DataFrame([[0] * len(FEATURE_ORDER)] * 2, columns=FEATURE_ORDER), [0, 1])
        artifact = pickle.dumps({
            "pipeline": pipeline, "thresholdBps": 5000, "featureOrder": FEATURE_ORDER,
        })
        model_hash = sha256_hex(artifact)
        manifest = canonical_json({
            "modelHash": model_hash, "featureSchemaVersion": SCHEMA_VERSION,
            "featureOrder": FEATURE_ORDER, "thresholdBps": 5000,
        })
        manifest_hash = sha256_hex(manifest)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "pipeline.pkl").write_bytes(artifact)
            (path / "model-manifest.json").write_bytes(manifest)
            release = ModelRelease(path, model_hash, manifest_hash)
            self.assertEqual(release.predict_bps(dict.fromkeys(FEATURE_ORDER, "1.000000")), 5000)
            with self.assertRaises(ValueError):
                release.predict_bps({})
            (path / "pipeline.pkl").write_bytes(artifact + b"x")
            with self.assertRaisesRegex(ValueError, "integrity"):
                ModelRelease(path, model_hash, manifest_hash)
            (path / "pipeline.pkl").write_bytes(artifact)
            (path / "model-manifest.json").write_text(json.dumps(json.loads(manifest), indent=2))
            with self.assertRaisesRegex(ValueError, "integrity"):
                ModelRelease(path, model_hash, manifest_hash)
