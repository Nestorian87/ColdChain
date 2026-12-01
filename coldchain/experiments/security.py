"""Repeat local security regression checks against the existing interfaces."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from time import perf_counter

from psycopg.conninfo import conninfo_to_dict

from coldchain.experiments import MODEL_DIR

CONTRACT_CHECKS = (
    "LR4 permission matrix",
    "replaces the oracle atomically even while paused",
    "emits the new root and rejects a replay",
    "records the complete unique forecast event",
    "leaves credit intact upon a failed transfer",
    "verifies the live penalty proof, rejects one changed byte",
)
PYTHON_CHECKS = (
    "test_api.ApiTests.test_forged_role_is_denied",
    "test_api.ApiTests.test_buyer_cannot_start_replay",
    "test_api.ApiTests.test_tampered_and_empty_files_are_rejected",
    "test_oracle_integration.OracleIntegrationTests.test_adapter_rejects_premature_packets_and_store_detects_tampering",
    "test_model_release.ModelReleaseTests.test_loading_validates_artifact_before_using_it",
    "test_telemetry.TelemetryTests.test_rounding_and_closed_window",
)
EXPECTED_CONTRACT_TESTS = 29
MATRIX_DENIALS = 21 * 7 + 7 + 7 + 6


def run(output, model_dir):
    database = os.environ["LR4_DATABASE_URL"]
    if conninfo_to_dict(database).get("host") not in {"127.0.0.1", "localhost"}:
        raise ValueError("Use a dedicated local PostgreSQL database for LR4")
    env = os.environ.copy()
    env["DATABASE_URL"] = database
    env["COLDCHAIN_TEST_MODEL_DIR"] = str(model_dir.resolve())
    paths = (str(Path("tests").resolve()), env.get("PYTHONPATH", ""))
    env["PYTHONPATH"] = os.pathsep.join(path for path in paths if path)
    sequences = (
        ("contracts", ["node", "node_modules/hardhat/internal/cli/cli.js", "test", "--grep",
                       "|".join(re.escape(check) for check in CONTRACT_CHECKS)], r"(\d+) passing", EXPECTED_CONTRACT_TESTS),
        ("api_storage_model", [sys.executable, "-m", "unittest", "-v", *PYTHON_CHECKS],
         r"Ran (\d+) tests?", len(PYTHON_CHECKS)),
    )
    results = []
    for repeat in range(1, 6):
        for name, command, pattern, expected in sequences:
            begin = perf_counter()
            test = subprocess.run(command, env=env, text=True, encoding="utf-8", errors="replace",
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180, check=False)
            ms = (perf_counter() - begin) * 1000
            match = re.search(pattern, test.stdout)
            if test.returncode or match is None or int(match[1]) != expected or "skipped" in test.stdout.lower():
                raise RuntimeError(f"Regression run failed ({name}, {repeat})\n{test.stdout}")
            results.append({
                "repeat": repeat, "suite": name, "passed": int(match[1]), "elapsedMs": ms,
                "permissionDenials": MATRIX_DENIALS if name == "contracts" else None,
            })
            print(f"{name} {repeat}/5: {match[1]} passed", flush=True)
    output.mkdir(parents=True, exist_ok=True)
    (output / "security.json").write_text(json.dumps({
        "contractChecks": CONTRACT_CHECKS, "pythonChecks": PYTHON_CHECKS, "runs": results,
    }, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("docs/lr4/results"))
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIR)
    args = parser.parse_args()
    run(args.output, args.model_dir)
