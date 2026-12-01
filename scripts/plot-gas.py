"""Render the measured per-function gas, plus each deployment on its own scale."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from matplotlib.ticker import StrMethodFormatter

out = Path("docs/results")
data = json.loads((out / "gas.json").read_text(encoding="utf-8"))
summary = data["summary"]
groups = [("Deployments", [r for r in summary if r["action"].startswith("deploy.")])]
for contract in ("BatchRegistry", "TelemetryRegistry", "ShipmentEscrow"):
    groups.append((contract, [r for r in summary if r["action"].startswith(contract + ".")]))
figure, axes = plt.subplots(2, 2, figsize=(18, 12), layout="constrained")
for axis, (label, rows) in zip(axes.flat, groups):
    bars = axis.bar(
        range(len(rows)), [r["mean"] for r in rows],
        color=["#a15e39" if r["measurement"] == "gross-call-trace" else "#296b78" for r in rows],
    )
    axis.set_xticks(range(len(rows)), [r["action"].split(".", 1)[1] for r in rows], rotation=43, ha="right")
    axis.set_title(label, loc="left")
    axis.set_ylabel("Gas")
    axis.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
    axis.grid(axis="y", alpha=0.25)
    axis.set_axisbelow(True)
    axis.margins(y=0.17)
    if any(row["measurement"] == "gross-call-trace" for row in rows):
        axis.legend(handles=[Patch(color="#296b78", label="Transaction receipt"),
                             Patch(color="#a15e39", label="Internal CALL trace")], loc="upper right")
    if len(rows) < 10:
        axis.bar_label(bars, labels=[f'{r["mean"]:,.0f}' for r in rows], padding=3, fontsize=8)
figure.suptitle("ColdChain LR2 | Mean measured gas per operation", fontsize=17)
figure.savefig(out / "gas.png", dpi=160)
