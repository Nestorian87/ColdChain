from pathlib import Path


def write_model_card(output: Path, metrics: dict) -> None:
    model = next(result for result in metrics["results"] if result["model"] == metrics["selected"])
    release = metrics["release"]
    splits = metrics["splits"]
    lines = [
        "# Картка моделі ColdChain Monitor",
        "",
        f"Версія **{release['modelVersion']}**, сімейство **{model['model']}**.",
        "Модель оцінює ризик симуляційного псування до 24-ї години за телеметрією перших 12 годин рейсу.",
        f"Поріг прогнозу — {release['thresholdBps']} bps. Сімейство, параметри та поріг обрано за F1 на валідації.",
        "",
        "## Дані та підготовка",
        "",
        f"- Train — {splits['train']['count']} рейсів, із них {splits['train']['positive']} позитивних.",
        f"- Validation — {splits['validation']['count']} рейсів, із них {splits['validation']['positive']} позитивних.",
        f"- Holdout — {splits['holdout']['count']} нових синтетичних рейсів, із них "
        f"{splits['holdout']['positive']} позитивних, seed {metrics['holdout_seed']}.",
        "",
        "Train і validation поділені за часом початку рейсу. Нормалізація вимірювань і побудова ознак спільні з оракулом.",
        "Медіани для заповнення пропусків і параметри масштабування обчислюються під час fit лише на train.",
        "",
        "## Результати на holdout",
        "",
        "| Метрика | Значення | 95% bootstrap-інтервал |",
        "|---|---:|---:|",
    ]
    for name in ("precision", "recall", "f1", "roc_auc", "pr_auc"):
        lower, upper = model["ci95"][name]
        lines.append(f"| {name} | {model[name]:.3f} | {lower:.3f}–{upper:.3f} |")
    lines.extend([
        "",
        "Інтервали оцінено повторними вибірками рейсів із поверненням.",
        "",
        "## Застосування та обмеження",
        "",
        "Модель призначена для навчального сценарію ColdChain зі схемою coldchain-v1.",
        "Навчання й оцінювання ґрунтуються на припущеннях одного генератора, тому зовнішню якість ще потрібно перевірити на реальній телеметрії.",
        "Оцінку ймовірності не калібрували. Рішення про придатність продукту потребує окремої перевірки.",
        "",
        f"- SHA-256 pipeline — `{release['modelHash']}`",
        f"- SHA-256 маніфесту — `{release['manifestHash']}`",
        "",
    ])
    (output / "MODEL_CARD.md").write_text("\n".join(lines), encoding="utf-8")
