"""Describe local score sensitivity to the training median of each feature."""

import pandas as pd

from coldchain.forecasting.features import FEATURE_ORDER, score_bps
from coldchain.forecasting.release import ModelRelease


def explain(model: ModelRelease, features: dict) -> list[dict]:
    original = {key: float(features[key]) if features[key] is not None else float("nan") for key in FEATURE_ORDER}
    imputer = model.pipeline.steps[0][1]
    probes = [original]
    for name, reference in zip(FEATURE_ORDER, imputer.statistics_, strict=True):
        probes.append({**original, name: float(reference)})
    probabilities = model.pipeline.predict_proba(pd.DataFrame(probes, columns=FEATURE_ORDER))
    positive = list(model.pipeline.classes_).index(1)
    scores = [score_bps(float(row[positive])) for row in probabilities]
    differences = [
        {"feature": name, "effectBps": scores[0] - alternate, "value": features[name]}
        for name, alternate in zip(FEATURE_ORDER, scores[1:], strict=True)
        if features[name] is not None
    ]
    return sorted(differences, key=lambda item: abs(item["effectBps"]), reverse=True)[:3]
