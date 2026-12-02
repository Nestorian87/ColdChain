"""Reproduce the LR4 holdout, perturbation and training-size experiments."""

import argparse
import csv
import json
from dataclasses import replace
from pathlib import Path
from time import perf_counter

import numpy as np
from sklearn.base import clone
from sklearn.metrics import f1_score
from sklearn.model_selection import train_test_split

from coldchain.documents.canonical import canonical_json, sha256_hex
from coldchain.experiments import MODEL_DIR
from coldchain.forecasting.features import FEATURE_ORDER
from coldchain.forecasting.release import ModelRelease
from coldchain.forecasting.training.artifacts import write_release
from coldchain.forecasting.training.dataset import (
    HOLDOUT_SEED, SEED, chronological_split, generate_holdout, load_development,
)
from coldchain.forecasting.training.evaluation import _metrics
from coldchain.forecasting.training.selection import BPS_GRID, select_models
from coldchain.telemetry.measurements import RawReading, Sample, summarize

REPEATS = 5
DRAWS = 2000
DISTORTIONS = {"noise_c": (.5, 1, 2), "lag_min": (10, 30, 60), "bias_c": (1, 2, 4)}


def save_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def scores(candidate, frame):
    values = candidate.scores(frame)
    return values, candidate.decisions(values)


def paired_results(candidates, test):
    labels = test.target.to_numpy(dtype=bool)
    rng = np.random.default_rng(SEED)
    draws = rng.integers(0, len(labels), size=(DRAWS, len(labels)))
    positive = labels[draws]
    measured = []
    predictions = []
    bootstraps = {}
    for candidate in candidates:
        values, decisions = scores(candidate, test)
        sampled = decisions[draws]
        tp = (sampled & positive).sum(axis=1)
        denominator = sampled.sum(axis=1) + positive.sum(axis=1)
        f1_samples = np.divide(2 * tp, denominator, out=np.zeros(DRAWS), where=denominator > 0)
        bootstraps[candidate.name] = f1_samples
        measured.append({
            "model": candidate.name, "threshold": candidate.threshold,
            "validation_f1": candidate.validation_f1,
            **_metrics(labels.astype(int), decisions, values),
            "f1_ci95": np.quantile(f1_samples, (.025, .975)).tolist(),
            "delta_f1_vs_baseline_ci95": np.quantile(f1_samples - bootstraps["Baseline"], (.025, .975)).tolist(),
        })
        predictions.extend(
            {"model": candidate.name, "shipment": shipment, "target": int(label),
             "score": value, "predicted": int(decision)}
            for shipment, label, value, decision in zip(test.shipment_id, labels, values, decisions, strict=True)
        )
    return measured, predictions, bootstraps


def distortion(kind, level, seed, coverage):
    def apply(readings, shipment_index):
        rng = np.random.default_rng([seed, shipment_index])
        changed = []
        for index, row in enumerate(readings):
            if kind == "lag_min":
                shift = level // 10
                source = readings[index - shift] if index >= shift else RawReading(row.sample_seq, None, None)
                changed.append(replace(source, sample_seq=row.sample_seq))
            elif row.temperature_c is None:
                changed.append(row)
            else:
                offset = rng.normal(0, level) if kind == "noise_c" else level
                changed.append(replace(row, temperature_c=str(float(row.temperature_c) + offset)))
        summary = summarize([Sample.from_reading(row, 0) for row in changed], 20, 80)
        coverage.append(summary.valid_bps >= 9000 and summary.max_gap_seconds <= 1200)
        return changed
    return apply


def robustness(candidates):
    results = []
    # Each severity shares the clean temperatures and labels for a given repeat.
    for repeat in range(REPEATS):
        seed = HOLDOUT_SEED + repeat
        for kind, levels in DISTORTIONS.items():
            for level in (0, *levels):
                eligible = []
                frame = generate_holdout(seed, distortion(kind, level, seed, eligible))
                for candidate in candidates:
                    values, decisions = scores(candidate, frame)
                    results.append({
                        "repeat": repeat + 1, "seed": seed, "kind": kind, "level": level,
                        "model": candidate.name, "eligible_fraction": float(np.mean(eligible)),
                        **_metrics(frame.target.to_numpy(), decisions, values),
                    })
    return results


def learning_curve(selected, train, validation, test):
    features = list(FEATURE_ORDER)
    rows = []
    for repeat in range(REPEATS):
        for fraction in (.1, .25, .5, .75, 1):
            subset = train
            if fraction < 1:
                subset, _ = train_test_split(train, train_size=fraction, stratify=train.target, random_state=SEED + repeat)
            candidate = replace(selected, pipeline=clone(selected.pipeline))
            start = perf_counter()
            candidate.pipeline.fit(subset[features], subset.target)
            fit_ms = (perf_counter() - start) * 1000
            values = candidate.scores(validation)
            candidate.threshold = max(BPS_GRID, key=lambda threshold: f1_score(
                validation.target, values >= threshold, zero_division=0,
            ))
            values, decisions = scores(candidate, test)
            rows.append({
                "repeat": repeat + 1, "fraction": fraction, "count": len(subset), "fit_ms": fit_ms,
                "threshold": candidate.threshold, **_metrics(test.target.to_numpy(), decisions, values),
            })
    return rows


def inference(release, model_dir, test):
    model = ModelRelease(model_dir, release["modelHash"], release["manifestHash"])
    inputs = test[list(FEATURE_ORDER)].replace({np.nan: None}).to_dict(orient="records")
    for item in inputs[:50]:
        model.predict_bps(item)
    rows = []
    for repeat in range(REPEATS):
        for index in range(1000):
            item = inputs[index % len(inputs)]
            start = perf_counter()
            model.predict_bps(item)
            rows.append({"repeat": repeat + 1, "sample": index, "ms": (perf_counter() - start) * 1000})
    return rows


def run(output: Path, model_dir: Path):
    output.mkdir(parents=True, exist_ok=True)
    model_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = Path("data/raw")
    train, validation = chronological_split(load_development(raw_dir))
    candidates, _ = select_models(train, validation)
    selected = max(candidates[1:], key=lambda candidate: candidate.validation_f1)
    test = generate_holdout()
    if validation.started_at.max() >= test.started_at.min():
        raise ValueError("The test must follow the development set")
    split = canonical_json({key: frame.shipment_id.to_list() for key, frame in (
        ("train", train), ("validation", validation), ("holdout", test),
    )})
    split_hash = sha256_hex(split)
    comparison, predictions, samples = paired_results(candidates, test)
    result = next(row for row in comparison if row["model"] == selected.name)
    release = write_release(model_dir, selected, result, train, split_hash)
    (output / "split.json").write_bytes(split)
    repeat_rows = []
    metrics = ("precision", "recall", "f1", "roc_auc", "pr_auc")
    for repeat in range(REPEATS):
        again_train, again_validation = chronological_split(load_development(raw_dir))
        again_test = generate_holdout()
        again_split = sha256_hex(canonical_json({key: frame.shipment_id.to_list() for key, frame in (
            ("train", again_train), ("validation", again_validation), ("holdout", again_test),
        )}))
        again, _ = select_models(again_train, again_validation)
        for candidate, original in zip(again, comparison, strict=True):
            values, decisions = scores(candidate, again_test)
            fresh = _metrics(again_test.target.to_numpy(), decisions, values)
            repeat_rows.append({"repeat": repeat + 1, "model": candidate.name, "split_hash": again_split,
                                "same_split": again_split == split_hash,
                                "same_threshold": candidate.threshold == original["threshold"],
                                "max_metric_delta": max(abs(fresh[key] - original[key]) for key in metrics)})
    save_csv(output / "ml-predictions.csv", predictions)
    save_csv(output / "ml-bootstrap.csv", [
        {"draw": index + 1, **{name: values[index] for name, values in samples.items()}}
        for index in range(DRAWS)
    ])
    save_csv(output / "ml-reproducibility.csv", repeat_rows)
    save_csv(output / "ml-learning.csv", learning_curve(selected, train, validation, test))
    save_csv(output / "ml-inference.csv", inference(release, model_dir, test))
    save_csv(output / "ml-robustness.csv", robustness(candidates))
    (output / "ml.json").write_text(json.dumps({
        "selected": selected.name, "results": comparison, "release": release,
        "sizes": {"train": len(train), "validation": len(validation), "holdout": len(test)},
        "holdout_seed": HOLDOUT_SEED, "bootstrap_draws": DRAWS, "split_hash": split_hash,
    }, indent=2) + "\n", encoding="utf-8")
    print(f"{selected.name}: F1={result['f1']:.3f}, recall={result['recall']:.3f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("docs/lr4/results"))
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIR)
    args = parser.parse_args()
    run(args.output, args.model_dir)
