"""Final holdout metrics, uncertainty and inference timings."""

from time import perf_counter

import numpy as np
import pandas as pd
from sklearn.metrics import auc, f1_score, precision_recall_curve, precision_score, recall_score, roc_auc_score

from coldchain.forecasting.training.dataset import SEED
from coldchain.forecasting.training.selection import Candidate

BOOTSTRAP_DRAWS = 500


def _metrics(labels: np.ndarray, predictions: np.ndarray, scores: np.ndarray) -> dict:
    precision, recall, _ = precision_recall_curve(labels, scores)
    return {
        "precision": precision_score(labels, predictions, zero_division=0),
        "recall": recall_score(labels, predictions, zero_division=0),
        "f1": f1_score(labels, predictions, zero_division=0),
        "roc_auc": roc_auc_score(labels, scores),
        "pr_auc": auc(recall, precision),
    }


def evaluate(candidate: Candidate, holdout: pd.DataFrame) -> dict:
    labels = holdout.target.to_numpy()
    scores = candidate.scores(holdout)
    decisions = candidate.decisions(scores)
    metrics = _metrics(labels, decisions, scores)
    rng = np.random.default_rng(SEED)
    samples = []
    for _ in range(BOOTSTRAP_DRAWS):
        selected = rng.integers(0, len(labels), len(labels))
        if np.unique(labels[selected]).size == 2:
            samples.append(_metrics(labels[selected], decisions[selected], scores[selected]))
    confidence = pd.DataFrame(samples).quantile([.025, .975])
    times_ms = []
    for index in range(40):
        row = holdout.iloc[[index % len(holdout)]]
        start = perf_counter()
        candidate.decisions(candidate.scores(row))
        times_ms.append(1000 * (perf_counter() - start))
    return {
        "model": candidate.name,
        "params": candidate.params,
        "threshold": candidate.threshold,
        "threshold_unit": "minutes" if candidate.pipeline is None else "bps",
        "validation_f1": candidate.validation_f1,
        **metrics,
        "ci95": {metric: confidence[metric].to_list() for metric in metrics},
        "fit_seconds": candidate.fit_seconds,
        "prediction_ms_median": float(np.median(times_ms)),
        "prediction_ms_p95": float(np.percentile(times_ms, 95)),
        "artifact_bytes": len(candidate.model_bytes()),
    }
