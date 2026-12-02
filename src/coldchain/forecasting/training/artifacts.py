"""Serialize a selected model release and its integrity metadata."""

import json
import platform
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn

from coldchain.documents.canonical import SCHEMA_VERSION, canonical_json, sha256_hex
from coldchain.forecasting.features import FEATURE_ORDER
from coldchain.forecasting.training.dataset import SEED
from coldchain.forecasting.training.selection import Candidate


def _hash_training_data(train: pd.DataFrame) -> str:
    return sha256_hex(train.to_csv(index=False, lineterminator="\n").encode("ascii"))


def write_release(output: Path, candidate: Candidate, result: dict, train: pd.DataFrame, split_hash: str) -> dict:
    pipeline_bytes = candidate.model_bytes()
    model_hash = sha256_hex(pipeline_bytes)
    versions = {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
                "scikit-learn": sklearn.__version__}
    manifest = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": "model-manifest",
        "modelVersion": ("lr" if candidate.name == "Logistic Regression" else "rf") + "-" + model_hash[2:14],
        "modelHash": model_hash,
        "featureSchemaVersion": SCHEMA_VERSION,
        "featureOrder": FEATURE_ORDER,
        "preprocessing": {
            "temperature": "milliC",
            "humidity": "centiPct",
            "missingValues": "training median",
            "scale": candidate.name == "Logistic Regression",
            "forecastWindowSeconds": 43200,
        },
        "thresholdBps": candidate.threshold,
        "trainingDataHash": _hash_training_data(train),
        "splitHash": split_hash,
        "seed": SEED,
        "versions": versions,
        "metrics": {key: f"{result[key]:.6f}" for key in ("precision", "recall", "f1", "roc_auc", "pr_auc")},
        "limitations": (
            "Synthetic training and holdout with the same generation assumptions. "
            "Probabilities are uncalibrated. Requires compatible shipment metadata and the first 12 hours of telemetry."
        ),
    }
    manifest_bytes = canonical_json(manifest)
    (output / "pipeline.pkl").write_bytes(pipeline_bytes)
    (output / "model-manifest.json").write_bytes(manifest_bytes)
    release = {
        "modelHash": model_hash, "manifestHash": sha256_hex(manifest_bytes),
        "modelVersion": manifest["modelVersion"], "thresholdBps": candidate.threshold,
    }
    (output / "release.json").write_text(json.dumps(release, indent=2) + "\n", encoding="utf-8")
    return release
