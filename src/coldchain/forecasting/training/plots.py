"""Diagnostic figures for LR3. Validation plots use development data only."""

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.inspection import permutation_importance
from sklearn.metrics import (
    ConfusionMatrixDisplay, f1_score, precision_recall_curve, roc_curve,
)

from coldchain.forecasting.training.dataset import SEED
from coldchain.forecasting.features import FEATURE_ORDER, score_bps


def _save(output: Path, name: str, fig=None) -> None:
    if fig is None:
        fig = plt.gcf()
    fig.tight_layout()
    fig.savefig(output / f"{name}.png", dpi=160)
    plt.close(fig)


def _learning_curve(output, selected, train, validation):
    sizes, scores = [], []
    x_val = validation[list(FEATURE_ORDER)]
    for size in np.linspace(len(train) * .2, len(train), 5, dtype=int):
        prefix = train.iloc[:size]
        if prefix.target.nunique() < 2:
            continue
        learner = clone(selected.pipeline).fit(prefix[list(FEATURE_ORDER)], prefix.target)
        values = learner.predict_proba(x_val)[:, 1]
        scores.append(f1_score(validation.target, [score_bps(float(p)) >= selected.threshold for p in values]))
        sizes.append(size)
    plt.plot(sizes, scores, marker="o")
    plt.ylim(0, 1)
    plt.xlabel("Кількість рейсів у навчанні")
    plt.ylabel("F1 на валідації")
    _save(output, "01_learning_curve")


def _ranking_curves(output, candidates, holdout):
    roc_fig, roc = plt.subplots()
    pr_fig, pr = plt.subplots()
    for candidate in candidates:
        scores = candidate.scores(holdout)
        fpr, tpr, _ = roc_curve(holdout.target, scores)
        precision, recall, _ = precision_recall_curve(holdout.target, scores)
        roc.plot(fpr, tpr, label=candidate.name)
        pr.plot(recall, precision, label=candidate.name)
    roc.plot([0, 1], [0, 1], linestyle=":", color="gray")
    roc.set(xlabel="Частка хибнопозитивних", ylabel="Частка істинно позитивних")
    roc.legend()
    pr.axhline(holdout.target.mean(), linestyle=":", color="gray", label="Частка позитивного класу")
    pr.set(xlabel="Recall", ylabel="Precision")
    pr.legend()
    _save(output, "03_roc", roc_fig)
    _save(output, "04_precision_recall", pr_fig)


def _importance(output, selected, holdout):
    def scorer(model, features, labels):
        scores = model.predict_proba(features)[:, 1]
        return f1_score(labels, [score_bps(float(value)) >= selected.threshold for value in scores])

    importance = permutation_importance(
        selected.pipeline, holdout[list(FEATURE_ORDER)], holdout.target,
        scoring=scorer, n_repeats=20, random_state=SEED,
    )
    order = np.argsort(importance.importances_mean)
    plt.barh(np.asarray(FEATURE_ORDER)[order], importance.importances_mean[order],
             xerr=importance.importances_std[order])
    plt.xlabel("Зниження F1 після перемішування ознаки")
    _save(output, "05_feature_importance")


def _comparison(output, comparison):
    fig, ax = plt.subplots(figsize=(7, 4))
    positions = np.arange(len(comparison))
    for index, metric in enumerate(("precision", "recall", "f1")):
        scores = np.array([row[metric] for row in comparison])
        lows, highs = np.array([row["ci95"][metric] for row in comparison]).T
        ax.bar(positions + (index - 1) * .24, scores, .22,
               yerr=np.maximum(0, [scores - lows, highs - scores]), capsize=3, label=metric)
    ax.set_xticks(positions, [row["model"] for row in comparison])
    ax.set(ylim=(0, 1.05), ylabel="Метрика та 95% bootstrap-інтервал")
    ax.legend()
    _save(output, "06_comparison", fig)


def _tuning(output, search):
    # Use each configuration's best validation threshold, as in model selection.
    forest = pd.DataFrame([
        {**row["params"], "f1": row["validation_f1"]} for row in search if row["model"] == "Random Forest"
    ])
    by_param = forest.groupby(["max_depth", "min_samples_leaf"]).f1.max().unstack()
    by_param.plot(marker="o")
    plt.xlabel("Максимальна глибина Random Forest")
    plt.ylabel("Найкращий F1 на валідації")
    plt.legend(title="Мінімум зразків у листку")
    _save(output, "07_hyperparameter")


def _errors(output, holdout, decisions):
    errors = holdout.assign(failed=holdout.target.to_numpy() != decisions)
    specs = [
        ("08_errors_by_age", "initial_age_h", [0, 10, 20, 30], "Початковий вік, год"),
        ("09_errors_by_temp", "temp_max", [-5, 8, 12, 16, 30], "Максимум температури, °C"),
    ]
    for name, feature, boundaries, label in specs:
        bins = pd.cut(errors[feature], boundaries, include_lowest=True)
        grouped = errors.groupby(bins, observed=False).failed.agg(["sum", "count"])
        rates = grouped["sum"] / grouped["count"].replace(0, np.nan)
        fig, ax = plt.subplots()
        ax.bar(np.arange(len(grouped)), rates)
        ax.set_xticks(np.arange(len(grouped)), [
            f"{lo}–{hi}\nn={n}" for lo, hi, n in zip(boundaries, boundaries[1:], grouped["count"])
        ])
        ax.set(xlabel=label, ylabel="Частка помилок", ylim=(0, 1))
        _save(output, name, fig)


def write_plots(output, candidates, selected, train, validation, holdout, comparison, search) -> None:
    output.mkdir(exist_ok=True, parents=True)
    _learning_curve(output, selected, train, validation)
    decisions = selected.decisions(selected.scores(holdout))
    confusion = ConfusionMatrixDisplay.from_predictions(
        holdout.target, decisions, labels=[0, 1], display_labels=["Без псування", "Псування"],
        colorbar=False,
    )
    confusion.ax_.set(xlabel="Прогноз", ylabel="Фактична симуляційна мітка")
    _save(output, "02_confusion_matrix", confusion.figure_)
    _ranking_curves(output, candidates, holdout)
    _importance(output, selected, holdout)
    _comparison(output, comparison)
    _tuning(output, search)
    _errors(output, holdout, decisions)
