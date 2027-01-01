"""Check the evaluation commands of the pilot manifests with one passing test per project.

Runs the real benchmark evaluator with the ``evaluation`` block of each manifest and
writes what came back for the class under test. It makes no LLM calls.

Usage:
    python -m benchmark.pilot_projects --source /tmp/compile-rate/src --output /tmp/pilot-projects
    python scripts/check_evaluation.py --workdir /tmp

``--workdir`` is the folder that contains ``pilot-projects``. Maven downloads the
missing plugins. The exit code is 1 if a project lacks one of the results.

Requires Maven and JDK 17.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from benchmark import evaluator
from benchmark.isolation import check_baseline, locate_target
from benchmark.schemas import EvaluationConfig

OUTPUT_DIR = REPO_ROOT / "docs" / "benchmarks" / "context-arms"
SAVED = "results/nvidia"
# project: (test, class under test). commons-cli has no saved test that compiles.
CHECKS = {
    "commons-cli": (
        "docs/benchmarks/context-arms/evaluation-check/OptionGroupTest.java",
        "org/apache/commons/cli/OptionGroup",
    ),
    "commons-collections4": (
        f"{SAVED}/commons-collections4/run_0068/EditScriptTest.java",
        "org/apache/commons/collections4/sequence/EditScript",
    ),
    "ice4j": (f"{SAVED}/ice4j/run_0105/NetworkUtilsTest.java", "org/ice4j/ice/NetworkUtils"),
    "jsoup": (f"{SAVED}/jsoup/run_0061/TagTest.java", "org/jsoup/parser/Tag"),
    "morel": (f"{SAVED}/morel/run_0040/MapEntryTest.java", "net/hydromatic/morel/util/MapEntry"),
    "rtree": (
        f"{SAVED}/rtree/run_0050/LineFloatTest.java",
        "com/github/davidmoten/rtree/geometry/internal/LineFloat",
    ),
}


def check_project(project: str, workdir: Path) -> dict:
    """Evaluate the chosen test with the manifest's own commands."""
    manifest = json.loads((OUTPUT_DIR / "manifests" / f"{project}.json").read_text("utf-8"))
    config = EvaluationConfig(**manifest["evaluation"])
    root = workdir / manifest["project_root"]
    test, source = CHECKS[project]
    java_file = f"src/main/java/{source}.java"

    baseline = check_baseline(root, java_file, config)
    start = time.perf_counter()
    result = evaluator.evaluate_test_file(REPO_ROOT / test, root, config, java_file=java_file)
    seconds = round(time.perf_counter() - start, 1)
    run = result.test_run
    return {
        "project": project,
        "class": locate_target(java_file).class_name,
        "test": test,
        "baseline": baseline or "ok",
        "compiled": bool(result.compile and result.compile.success),
        "tests": run.test_count if run else 0,
        "passed": run.passed if run else 0,
        "line_pct": result.coverage.line_pct,
        "branch_pct": result.coverage.branch_pct,
        "mutants": result.total_mutations,
        "killed": result.killed_mutations,
        "mutation_pct": result.mutation_score_pct,
        "seconds": seconds,
        "problem": result.failure_message or result.coverage.reason or "",
    }


def is_complete(row: dict) -> bool:
    """Tell whether every measure came back for a test that passes."""
    measured = all(row[key] is not None for key in ("line_pct", "branch_pct", "mutation_pct"))
    return row["baseline"] == "ok" and row["tests"] > 0 and not row["problem"] and measured


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workdir", type=Path, required=True, help="Has pilot-projects in it.")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR / "evaluation-check.csv")
    parser.add_argument("--projects", nargs="+", choices=CHECKS, default=list(CHECKS))
    # Maven starts a second JVM for the tests and for PIT, so each job uses two.
    parser.add_argument("--jobs", type=int, default=2, help="Projects at a time.")
    args = parser.parse_args(argv)

    with ThreadPoolExecutor(args.jobs) as pool:
        rows = list(pool.map(lambda name: check_project(name, args.workdir), args.projects))
    with args.output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        print(json.dumps(row))
    return 0 if all(map(is_complete, rows)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
