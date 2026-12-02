"""Summarize LR4 raw samples and generate report figures without rerunning the stands."""

import argparse
import json
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
from matplotlib import pyplot as plt

COLORS = ("#146c85", "#bc6039", "#6576a9")


def describe(data):
    values = np.asarray(list(data), dtype=float)
    if not len(values):
        return {"n": 0}
    return {
        "n": len(values), "min": float(values.min()), "p50": float(np.median(values)),
        "p95": float(np.percentile(values, 95)), "p99": float(np.percentile(values, 99)), "max": float(values.max()),
    }


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(fig, output, filename):
    fig.tight_layout()
    fig.savefig(output / f"{filename}.png", dpi=150, bbox_inches="tight")
    plt.close(fig)


def box(values, names, ylabel, title, output, filename, *, log=False):
    fig, axis = plt.subplots(figsize=(7.8, 4))
    axis.boxplot(values, tick_labels=names, patch_artist=True, boxprops={"facecolor": "#a8d1d8"})
    axis.set(title=title, ylabel=ylabel)
    if log:
        axis.set_yscale("log")
    axis.grid(axis="y", alpha=.28)
    save(fig, output, filename)


def chain(source, figures):
    local = read(source / "chain-local.json")
    networks = {"Hardhat": local["latency"]}
    public = source / "chain-sepolia.json"
    if public.exists():
        networks["Sepolia"] = read(public)["latency"]
    values = {name: [row["latencyMs"] for row in samples if row["latencyMs"] is not None]
              for name, samples in networks.items()}
    box(list(values.values()), list(values), "Час до першого receipt, мс (log)", "Реєстрація партії",
        figures, "01-confirmation", log=True)
    gas = pd.DataFrame(local["gas"])
    medians = gas.groupby(["existingBatches", "documentBytes"]).gasUsed.median().unstack()
    fig, axis = plt.subplots(figsize=(7.8, 4))
    for color, size in zip(COLORS, medians.columns, strict=True):
        axis.plot(medians.index, medians[size], "o-", color=color, label=f"{size} Б")
    axis.set(xlabel="Кількість наявних партій", ylabel="Газ, gas units", title="Газ registerBatch за розміром документа")
    axis.legend(title="Документ")
    axis.grid(alpha=.28)
    save(fig, figures, "02-gas-register")
    result = {
        "receiptMs": {name: describe(samples) for name, samples in values.items()},
        "registerGasMedian": medians.to_dict(orient="index"),
        "localCalldataBytes": int(gas.calldataBytes.iloc[0]),
    }
    if "Sepolia" in networks:
        result["sepoliaTransactions"] = len(networks["Sepolia"])
        result["sepoliaTotalFeeWei"] = sum(int(item["effectiveGasPriceWei"]) * item["gasUsed"] for item in networks["Sepolia"])
    return result


def ml(source, figures):
    metrics = read(source / "ml.json")
    rows = metrics["results"]
    names = [row["model"] for row in rows]
    fig, axis = plt.subplots(figsize=(8, 4))
    f1 = np.array([row["f1"] for row in rows])
    lower, upper = np.array([row["f1_ci95"] for row in rows]).T
    axis.bar(names, f1, yerr=[f1 - lower, upper - f1], color=COLORS, capsize=6, label="F1, 95% ДІ")
    axis.scatter(names, [row["recall"] for row in rows], color="#243349", marker="D", label="Recall")
    axis.axhline(.7, color="#14794b", linestyle="--", label="Ціль F1")
    axis.axhline(.8, color="#243349", linestyle=":", label="Ціль recall")
    axis.set(ylim=(0, 1), ylabel="Оцінка позитивного класу", title="Якість на відкладених рейсах")
    axis.legend(loc="upper left", ncols=2)
    axis.grid(axis="y", alpha=.28)
    save(fig, figures, "03-ml-comparison")

    fig, axis = plt.subplots(figsize=(7.8, 3.8))
    delta = f1[1:] - f1[0]
    lower, upper = np.array([row["delta_f1_vs_baseline_ci95"] for row in rows[1:]]).T
    axis.errorbar(delta, names[1:], xerr=[delta - lower, upper - delta], fmt="o", capsize=6, color=COLORS[0])
    axis.axvline(0, color="#666666", linestyle="--")
    axis.set(xlabel="Різниця F1 до порогового правила", title="Парні 95% bootstrap-інтервали")
    axis.grid(axis="x", alpha=.28)
    save(fig, figures, "04-paired-bootstrap")

    distorted = pd.read_csv(source / "ml-robustness.csv")
    selected = distorted[distorted.model == metrics["selected"]]
    fig, axes = plt.subplots(1, 3, figsize=(13.2, 4), sharey=True)
    specifications = (("noise_c", "σ шуму, °C"), ("lag_min", "Зсув, хв"), ("bias_c", "Зміщення, °C"))
    robustness = {}
    for axis, (kind, label) in zip(axes, specifications, strict=True):
        part = selected[selected.kind == kind]
        main = part.groupby("level").f1.agg(["mean", "min", "max"])
        coverage = part.groupby("level").eligible_fraction.mean()
        axis.plot(main.index, main["mean"], "o-", color=COLORS[0], label="F1")
        axis.fill_between(main.index, main["min"], main["max"], alpha=.15, color=COLORS[0])
        axis.plot(coverage.index, coverage, "s--", color=COLORS[1], label="Пройшли контроль вікна")
        axis.set(xlabel=label, ylim=(-.03, 1.04))
        axis.grid(alpha=.28)
        robustness[kind] = {"f1": main["mean"].to_dict(), "eligible": coverage.to_dict()}
    axes[0].set_ylabel("Частка або F1")
    axes[-1].legend(loc="best")
    fig.suptitle("Стійкість моделі. Середнє й діапазон п’яти наборів")
    save(fig, figures, "05-robustness")

    curves = pd.read_csv(source / "ml-learning.csv")
    curve = curves.groupby("count").f1.agg(["mean", "min", "max"])
    fig, axis = plt.subplots(figsize=(7.8, 4))
    axis.plot(curve.index, curve["mean"], "o-", color=COLORS[0])
    axis.fill_between(curve.index, curve["min"], curve["max"], alpha=.2, color=COLORS[0], label="Мінімум і максимум")
    axis.axhline(.70, linestyle="--", color="#14794b", label="Ціль F1")
    axis.set(xlabel="Кількість навчальних рейсів", ylabel="F1", ylim=(0, 1), title="Крива навчання")
    axis.legend()
    axis.grid(alpha=.28)
    save(fig, figures, "06-learning-curve")

    timings = pd.read_csv(source / "ml-inference.csv")
    box([series.ms for _, series in timings.groupby("repeat")], [str(i) for i in sorted(timings.repeat.unique())],
        "Тривалість одного прогнозу, мс (log)", "Інференс на CPU після прогріву",
        figures, "07-inference", log=True)
    reproducibility = pd.read_csv(source / "ml-reproducibility.csv")
    return {
        "models": rows, "selected": metrics["selected"], "sizes": metrics["sizes"],
        "robustness": robustness, "learningF1": curve["mean"].to_dict(),
        "inferenceMs": describe(timings.ms), "inferenceRepeatMs": {
            str(repeat): describe(series.ms) for repeat, series in timings.groupby("repeat")
        },
        "reproducibleSplits": bool(reproducibility.same_split.all() and reproducibility.same_threshold.all()),
        "largestMetricDifference": float(reproducibility.max_metric_delta.max()),
    }


def stage_groups(item):
    groups = {"Початок": 0., "Оракул 12 год": 0., "Оракул 24 год": 0., "Звірення": 0., "Розрахунок": 0.}
    for label, duration in item["stages_ms"].items():
        if label == "oracleForecastWindow":
            group = "Оракул 12 год"
        elif label == "oracleCloseWindow":
            group = "Оракул 24 год"
        elif label in {"oracleReconciliation", "proofVerified"}:
            group = "Звірення"
        elif label in {"modelRegistered", "batchRegistered", "shipmentAuthorized", "shipmentCreated",
                       "custodyOfferedToCarrier", "custodyAcceptedByCarrier", "shipmentStarted"}:
            group = "Початок"
        else:
            group = "Розрахунок"
        groups[group] += duration / 1000
    groups["Інше"] = max(0., item["total_ms"] / 1000 - sum(groups.values()))
    return groups


def workflows(source, figures):
    evm = read(source / "workflow-evm.json")
    central = read(source / "workflow-central.json")
    records = evm + central
    labels = ("EVM / стандартний", "EVM / пропуски", "SQL / стандартний", "SQL / пропуски")
    groups = [[row for row in records if row["architecture"] == architecture and row["mode"] == mode]
              for architecture in ("evm", "central") for mode in ("normal", "missing")]
    box([[row["total_ms"] / 1000 for row in group] for group in groups],
        labels, "Повний час обробки, с", "Один рейс на двох архітектурах", figures, "08-workflow-times")
    phases = pd.DataFrame([pd.DataFrame([stage_groups(row) for row in group]).mean() for group in groups], index=labels)
    axis = phases.plot(kind="bar", stacked=True, rot=12, figsize=(9.2, 4.7), colormap="tab20c")
    axis.set(ylabel="Середній час етапу, с", title="Розподіл часу між етапами рейсу")
    axis.legend(ncols=3, fontsize=8)
    save(axis.figure, figures, "09-workflow-stages")

    receipts = pd.read_csv(source / "workflow-gas.csv")
    packets = receipts[receipts.operation == "commitPacket"].groupby("packet_sequence").gas_used.agg(["median", "min", "max"])
    fig, axis = plt.subplots(figsize=(8, 4))
    axis.plot(packets.index, packets["median"], "o-", color=COLORS[0])
    axis.fill_between(packets.index, packets["min"], packets["max"], color=COLORS[0], alpha=.22)
    axis.set(xlabel="Позиція погодинного пакета", ylabel="Газ, gas units", title="Газ commitPacket за позицією")
    axis.grid(alpha=.28)
    save(fig, figures, "10-gas-packets")
    return {
        "durationMs": {label: describe(row["total_ms"] for row in group) for label, group in zip(labels, groups, strict=True)},
        "meanStageSeconds": phases.to_dict(orient="index"),
        "medianComponents": pd.DataFrame([row["components"] for row in evm]).median().to_dict(),
        "packetGasFirst": float(packets.loc[0, "median"]),
        "packetGasLaterRange": [int(packets.iloc[1:]["min"].min()), int(packets.iloc[1:]["max"].max())],
        "telemetry": {row["mode"]: {key: row[key] for key in
                      ("validBps", "maxGapSeconds", "breachSeconds", "buyerCreditWei", "carrierCreditWei")} for row in evm},
    }, receipts


def load_runs(frame):
    records = []
    for (mode, users, repeat), run in frame.groupby(["mode", "users", "repeat"]):
        success = run[run.status == 200]
        seconds = float(run.run_s.iloc[0])
        record = {"mode": mode, "users": int(users), "repeat": int(repeat), "seconds": seconds,
                  "requests": len(run), "errors": len(run) - len(success), "req_s": len(success) / seconds,
                  "p95": np.nan}
        record.update(describe(success.ms))
        for component in ("sql_ms", "rpc_ms", "server_ms"):
            record[component] = float(success[component].median()) if success[component].notna().any() else None
        records.append(record)
    return pd.DataFrame(records)


def loads(source, figures):
    frame = pd.concat([pd.read_csv(source / f"load-{mode}.csv.gz") for mode in ("central", "evm")])
    grouped = load_runs(frame)
    stats = []
    styles = (("central", "PostgreSQL", COLORS[0]), ("evm", "EVM", COLORS[1]))
    for mode, _, _ in styles:
        subset = grouped[grouped["mode"] == mode].groupby("users")
        for users, part in subset:
            total = frame[(frame["mode"] == mode) & (frame.users == users)]
            components = {component: float(part[component].median()) if part[component].notna().any() else None
                          for component in ("rpc_ms", "sql_ms", "server_ms")}
            stats.append({"mode": mode, "users": users, "requests": len(total), "errors": int(part.errors.sum()),
                          "req_s": describe(part.req_s), "latencyMs": describe(total[total.status == 200].ms),
                          **components})
    for key, title, unit, filename in (
        ("req_s", "Пропускна здатність", "Успішні HTTP-запити/с", "11-load-throughput"),
        ("p95", "Затримка API під навантаженням", "p95 запиту, мс", "12-load-latency"),
    ):
        fig, axis = plt.subplots(figsize=(8, 4))
        for mode, name, color in styles:
            curve = grouped[grouped["mode"] == mode].groupby("users")[key].agg(["median", "min", "max"])
            axis.plot(curve.index, curve["median"], "o-", color=color, label=name)
            axis.fill_between(curve.index, curve["min"], curve["max"], color=color, alpha=.19)
        axis.set(xlabel="Одночасні клієнти", ylabel=unit, title=title)
        axis.legend()
        axis.grid(alpha=.28)
        save(fig, figures, filename)
    path = source / "api-sustained.csv.gz"
    sustained = None
    if path.exists() and path.stat().st_size:
        data = pd.read_csv(path)
        windows = load_runs(data)
        sustained = {
            "windows": windows.astype(object).where(pd.notna(windows), None).to_dict(orient="records"),
            "durationSeconds": float(windows.seconds.sum()), "latencyMs": describe(data[data.status == 200].ms),
            "errors": int(windows.errors.sum()), "requests": len(data), "users": int(data.users.iloc[0]),
        }
        fig, axis = plt.subplots(figsize=(8, 4))
        elapsed = windows.seconds.cumsum() / 60
        axis.plot(elapsed, windows.p95, "o-", color=COLORS[0])
        axis.axhline(500, color=COLORS[1], linestyle="--", label="Ціль NFR-01")
        axis.set(xlabel="Кінець інтервалу, хв", ylabel="p95 запиту, мс", title="20 клієнтів протягом 10 хвилин")
        axis.legend()
        axis.grid(alpha=.28)
        save(fig, figures, "13-sustained-api")
    return {"series": stats, "sustained": sustained}


def cost(receipts, args, figures):
    normal = receipts[(receipts["mode"] == "normal") & (receipts.operation != "modelRegistered")]
    gas_per_trip = float(normal.groupby("repeat").gas_used.sum().mean())
    transactions = float(normal.groupby("repeat").size().mean())
    monthly_ops = args.ops_per_day * 30
    gas_per_operation = gas_per_trip / transactions

    def network_fee(price, data=0., operator=0.):
        execution = gas_per_operation * price * 1e-9
        total = execution + data + operator
        return {"fee_eth_per_operation": total, "fee_usd_per_operation": total * args.eth_usd,
                "total_usd_per_operation": total * args.eth_usd + args.hosting_usd / monthly_ops,
                "fee_usd_per_shipment": total * transactions * args.eth_usd,
                "total_usd_per_month": total * monthly_ops * args.eth_usd + args.hosting_usd}

    result = {
        "gasPerShipment": gas_per_trip, "transactionsPerShipment": transactions, "meanGasPerTransaction": gas_per_operation,
        "operationsPerDay": args.ops_per_day, "monthsDays": 30, "ethUsdScenario": args.eth_usd,
        "hostingUsdPerMonth": args.hosting_usd, "l1Gwei": args.l1_gwei, "l2Gwei": args.l2_gwei,
        "l2DataEthPerOperation": args.l2_data_eth, "l2OperatorEthPerOperation": args.l2_operator_eth,
        "l1": network_fee(args.l1_gwei), "l2": network_fee(args.l2_gwei, args.l2_data_eth, args.l2_operator_eth),
        "central": {"total_usd_per_month": args.hosting_usd, "usd_per_operation": args.hosting_usd / monthly_ops},
    }
    fig, axis = plt.subplots(figsize=(7.8, 4))
    names = ("Ethereum L1", "OP-подібний L2", "PostgreSQL")
    total = [result[option]["total_usd_per_month"] for option in ("l1", "l2", "central")]
    axis.bar(names, total, color=COLORS)
    if min(total) > 0:
        axis.set_yscale("log")
    axis.set(ylabel="Вартість за 30 днів, USD", title=f"Сценарій витрат за {args.ops_per_day:,} операцій/день")
    axis.grid(axis="y", alpha=.28)
    save(fig, figures, "15-operating-cost")
    return result


def reliability(source, figures):
    rows = pd.DataFrame(read(source / "reliability.json"))
    names = {"oracle_unavailable": "Оракул", "postgres_unavailable": "PostgreSQL",
             "transaction_rejected": "Відхилена транзакція", "postgres_restore": "Відновлення копії"}
    box([rows[rows.check == name].ms for name in names], list(names.values()),
        "Час перевірки, мс (log)", "Поведінка під час відмов", figures, "14-faults", log=True)
    return {name: {"durationMs": describe(rows[rows.check == name].ms),
                   "recoveryMs": describe(rows[rows.check == name].recoveryMs.dropna())} for name in names}


def security_plot(result, figures):
    rows = pd.DataFrame(result["runs"])
    labels = {"contracts": "Контракти", "api_storage_model": "API, сховище, модель"}
    box([series.elapsedMs / 1000 for _, series in rows.groupby("suite")],
        [labels[suite] for suite in sorted(rows.suite.unique())], "Час серії регресій, с",
        "Захисні перевірки у п’яти повторах", figures, "16-security-checks")


def main(args):
    source = args.source
    figures = args.figures
    figures.mkdir(parents=True, exist_ok=True)
    ml_summary = ml(source, figures)
    chain_summary = chain(source, figures)
    workflow_summary, receipts = workflows(source, figures)
    result = {"ml": ml_summary, "chain": chain_summary, "workflow": workflow_summary,
              "load": loads(source, figures), "cost": cost(receipts, args, figures),
              "reliability": reliability(source, figures)}
    security = source / "security.json"
    if security.exists():
        result["security"] = read(security)
        security_plot(result["security"], figures)
    coverage = source / "coverage-summary.json"
    if coverage.exists():
        result["coverage"] = read(coverage)
    (source / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Figures and summary written to {figures} and {source / 'summary.json'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("docs/lr4/results"))
    parser.add_argument("--figures", type=Path, default=Path("docs/lr4/figures"))
    parser.add_argument("--ops-per-day", type=int, default=1000)
    parser.add_argument("--eth-usd", type=float, default=3000)
    parser.add_argument("--hosting-usd", type=float, default=40)
    parser.add_argument("--l1-gwei", type=float, default=10)
    parser.add_argument("--l2-gwei", type=float, default=.1)
    parser.add_argument("--l2-data-eth", type=float, default=.000002)
    parser.add_argument("--l2-operator-eth", type=float, default=0)
    args = parser.parse_args()
    if args.ops_per_day <= 0 or any(not np.isfinite(value) or value < 0 for value in (
        args.eth_usd, args.hosting_usd, args.l1_gwei, args.l2_gwei, args.l2_data_eth, args.l2_operator_eth,
    )):
        parser.error("Use positive daily volume and finite non-negative prices")
    main(args)
