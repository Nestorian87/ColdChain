"""Train, select on validation, and evaluate one fixed synthetic holdout."""

import argparse
import json
from pathlib import Path

import matplotlib
import pandas as pd

from coldchain.documents.canonical import canonical_json, sha256_hex
from coldchain.forecasting.training.artifacts import write_release
from coldchain.forecasting.training.dataset import HOLDOUT_SEED, chronological_split, generate_holdout, load_development
from coldchain.forecasting.training.evaluation import BOOTSTRAP_DRAWS, evaluate
from coldchain.forecasting.training.selection import select_models


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/lr3"))
    args = parser.parse_args()
    matplotlib.use("Agg")
    from coldchain.forecasting.training.plots import write_plots
    from coldchain.forecasting.training.model_card import write_model_card

    train, validation = chronological_split(load_development(args.raw_dir))
    candidates, search = select_models(train, validation)
    # Freeze the family and threshold before generating the final holdout.
    selected = max(candidates[1:], key=lambda candidate: candidate.validation_f1)
    holdout = generate_holdout()
    if validation.started_at.max() >= holdout.started_at.min():
        raise ValueError("Generated holdout must follow every development shipment")

    output = args.output
    output.mkdir(exist_ok=True, parents=True)
    splits = {"train": train, "validation": validation, "holdout": holdout}
    split_manifest = {key: frame.shipment_id.to_list() for key, frame in splits.items()}
    split_bytes = canonical_json(split_manifest)
    (output / "split.json").write_bytes(split_bytes)
    pd.DataFrame(search).assign(params=lambda frame: frame.params.map(json.dumps)).to_csv(
        output / "validation-search.csv", index=False
    )
    comparison = [evaluate(candidate, holdout) for candidate in candidates]
    selected_result = next(row for row in comparison if row["model"] == selected.name)
    release = write_release(output, selected, selected_result, train, sha256_hex(split_bytes))
    metrics = {
        "selected": selected.name, "holdout_seed": HOLDOUT_SEED, "bootstrap_draws": BOOTSTRAP_DRAWS,
        "splits": {key: {"count": len(frame), "positive": int(frame.target.sum())} for key, frame in splits.items()},
        "results": comparison,
        "release": release,
    }
    (output / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    pd.DataFrame(comparison).drop(columns=["ci95", "params"]).to_csv(output / "comparison.csv", index=False)
    write_plots(output / "figures", candidates, selected, train, validation, holdout, comparison, search)
    write_model_card(output, metrics)
    print(pd.DataFrame(comparison)[["model", "validation_f1", "f1", "recall", "pr_auc"]].to_string(index=False))
    print(f"Selected on validation: {selected.name}. Artifacts written to {output}")


if __name__ == "__main__":
    main()
