"""Prepare a model release on a clean Docker volume."""

import json
from pathlib import Path

from coldchain.forecasting.release import ModelRelease


def main() -> None:
    folder = Path("artifacts/lr3")
    release_file = folder / "release.json"
    if not release_file.exists():
        from coldchain.forecasting.training.__main__ import main as train

        train()
    release = json.loads(release_file.read_bytes())
    ModelRelease(folder, release["modelHash"], release["manifestHash"])


if __name__ == "__main__":
    main()
