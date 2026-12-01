"""Integrity-checked loading and inference for a local model release."""

import json
import pickle
from pathlib import Path

import pandas as pd

from coldchain.forecasting.features import FEATURE_ORDER, score_bps
from coldchain.documents.canonical import SCHEMA_VERSION, canonical_json, sha256_hex


class ModelRelease:
    def __init__(self, folder: Path, expected_model_hash: str, expected_manifest_hash: str):
        manifest_bytes = (folder / "model-manifest.json").read_bytes()
        model_bytes = (folder / "pipeline.pkl").read_bytes()
        if sha256_hex(manifest_bytes) != expected_manifest_hash or sha256_hex(model_bytes) != expected_model_hash:
            raise ValueError("Model artifact integrity check failed")
        manifest = json.loads(manifest_bytes)
        if (
            manifest["modelHash"] != expected_model_hash
            or manifest["featureSchemaVersion"] != SCHEMA_VERSION
            or tuple(manifest["featureOrder"]) != FEATURE_ORDER
            or canonical_json(manifest) != manifest_bytes
        ):
            raise ValueError("Model manifest does not match the serving schema")
        # The expected digests must come from trusted configuration or the model registry.
        artifact = pickle.loads(model_bytes)
        if artifact["thresholdBps"] != manifest["thresholdBps"] or artifact["featureOrder"] != FEATURE_ORDER:
            raise ValueError("Pipeline metadata does not match its manifest")
        self.pipeline = artifact["pipeline"]
        self.model_hash = expected_model_hash
        self.threshold_bps = manifest["thresholdBps"]

    def predict_bps(self, features: dict[str, int | str | None]) -> int:
        if features.keys() != set(FEATURE_ORDER):
            raise ValueError("Unexpected forecasting features")
        frame = pd.DataFrame([{
            feature: float("nan") if features[feature] is None else float(features[feature])
            for feature in FEATURE_ORDER
        }], columns=FEATURE_ORDER)
        positive = list(self.pipeline.classes_).index(1)
        return score_bps(float(self.pipeline.predict_proba(frame)[0, positive]))
