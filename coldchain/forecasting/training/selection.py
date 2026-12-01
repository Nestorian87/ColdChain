"""Select thresholds and hyperparameters on validation."""

import itertools
import pickle
from dataclasses import dataclass
from time import perf_counter

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler

from coldchain.documents.canonical import canonical_json
from coldchain.forecasting.features import FEATURE_ORDER, score_bps
from coldchain.forecasting.training.dataset import SEED


BPS_GRID = range(2000, 8050, 250)


@dataclass
class Candidate:
    name: str
    pipeline: Pipeline | None
    threshold: int
    validation_f1: float
    params: dict
    fit_seconds: float = 0.0

    def scores(self, frame: pd.DataFrame) -> np.ndarray:
        if self.pipeline is None:
            return frame["minutes_above8"].to_numpy()
        probabilities = self.pipeline.predict_proba(frame[list(FEATURE_ORDER)])[:, 1]
        return np.fromiter((score_bps(float(value)) for value in probabilities), dtype=int)

    def decisions(self, scores: np.ndarray) -> np.ndarray:
        return scores > self.threshold if self.pipeline is None else scores >= self.threshold

    def model_bytes(self) -> bytes:
        if self.pipeline is None:
            return canonical_json({"feature": "minutes_above8", "thresholdMinutes": self.threshold})
        return pickle.dumps({
            "pipeline": self.pipeline,
            "thresholdBps": self.threshold,
            "featureOrder": FEATURE_ORDER,
        }, protocol=5)


def select_models(train: pd.DataFrame, validation: pd.DataFrame) -> tuple[list[Candidate], list[dict]]:
    all_runs = []
    baseline_scores = validation["minutes_above8"].to_numpy()
    for cutoff in range(30, 241, 10):
        all_runs.append({
            "model": "Baseline", "params": {}, "threshold": cutoff,
            "validation_f1": f1_score(validation.target, baseline_scores > cutoff, zero_division=0),
        })
    best_rule = max(all_runs, key=lambda run: run["validation_f1"])
    baseline = Candidate("Baseline", None, best_rule["threshold"], best_rule["validation_f1"], {})
    best = [baseline]
    train_features = train[list(FEATURE_ORDER)]
    grids = {
        "Logistic Regression": [
            {"C": c, "class_weight": weight} for c, weight in itertools.product((0.1, 1, 10), (None, "balanced"))
        ],
        "Random Forest": [
            {"n_estimators": 200, "max_depth": depth, "min_samples_leaf": leaf, "class_weight": "balanced"}
            for depth, leaf in itertools.product((4, 6, 10), (2, 5, 10))
        ],
    }
    for name, configs in grids.items():
        candidates = []
        for params in configs:
            if name == "Logistic Regression":
                pipeline = make_pipeline(
                    SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler(),
                    LogisticRegression(max_iter=2000, random_state=SEED, **params),
                )
            else:
                pipeline = make_pipeline(
                    SimpleImputer(strategy="median", keep_empty_features=True),
                    RandomForestClassifier(random_state=SEED, n_jobs=1, **params),
                )
            start = perf_counter()
            pipeline.fit(train_features, train.target)
            candidate = Candidate(name, pipeline, 0, 0.0, params, perf_counter() - start)
            scores = candidate.scores(validation)
            results = [{
                "model": name, "params": params, "threshold": cutoff,
                "validation_f1": f1_score(validation.target, scores >= cutoff, zero_division=0),
            } for cutoff in BPS_GRID]
            all_runs.extend(results)
            selected = max(results, key=lambda result: result["validation_f1"])
            candidate.threshold = selected["threshold"]
            candidate.validation_f1 = selected["validation_f1"]
            candidates.append(candidate)
        best.append(max(candidates, key=lambda candidate: candidate.validation_f1))
    return best, all_runs
