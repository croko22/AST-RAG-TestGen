#!/usr/bin/env python3
"""Check how well the random context matches the length of the real one, without a model.

    python scripts/check_random_context.py --workdir /tmp/compile-rate --output balance.csv

Lists every class with a saved test that uses other project types. Small projects do not
have enough unrelated types for some classes: those cannot take part in the experiment.
"""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from core.prompt_builder import DEFAULT_MAX_DEPTH, DEPENDENCY_HEADING, build_prompt
from core.random_context import choose_unrelated
from orchestration.generator import GenerationPipeline
from rag.retriever import DependencyResolver, JavaFileRetriever

PER_TEST = REPO_ROOT / "docs" / "benchmarks" / "compile-rate" / "per-test.csv"


def check_project(root: Path, classes: set[str], limit: int, seed: int) -> list[dict]:
    """Compare both contexts for each class of one project."""
    types = GenerationPipeline()._project_types(str(root))
    resolver, rows = DependencyResolver(JavaFileRetriever(str(root))), []
    done = set()
    for parsed in sorted(types, key=lambda t: Path(t.file_path).as_posix()):
        if parsed.name not in classes or parsed.name in done:
            continue
        done.add(parsed.name)
        needed = resolver.resolve_class_dependencies(parsed, max_depth=DEFAULT_MAX_DEPTH)
        if not needed:
            continue
        row = {"project": root.name, "class": parsed.name, "types": min(limit, len(needed))}
        real = _length(build_prompt(parsed, needed, max_dependencies=limit)[1])
        try:
            drawn = choose_unrelated(parsed, needed, types, limit=limit, seed=seed)
            placebo = _length(build_prompt(parsed, drawn, max_dependencies=limit)[1])
            row |= {"ast_chars": real, "random_chars": placebo, "ratio": round(placebo / real, 3)}
        except ValueError:
            row |= {"ast_chars": real, "random_chars": "", "ratio": ""}
        rows.append(row)
    return rows


def _length(context: str) -> int:
    return len(context.partition(DEPENDENCY_HEADING)[2])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-dependencies", type=int, default=30)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    classes: dict[str, set[str]] = {}
    with PER_TEST.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = Path(row["test"]).stem.removesuffix("Test")
            classes.setdefault(row["project"], set()).add(name)
    roots = [args.workdir / "src" / project for project in classes]
    limits, seeds = [args.max_dependencies] * len(roots), [args.seed] * len(roots)
    with ProcessPoolExecutor(3) as pool:
        groups = pool.map(check_project, roots, classes.values(), limits, seeds)
        rows = [row for group in groups for row in group]
    with args.output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    for project in [*classes, "TOTAL"]:
        group = [r for r in rows if project in ("TOTAL", r["project"])]
        ratios = [r["ratio"] for r in group if r["ratio"] != ""]
        close = sum(0.9 <= ratio <= 1.1 for ratio in ratios)
        middle = round(statistics.median(ratios), 3) if ratios else ""
        print(
            project,
            "classes",
            len(group),
            "possible",
            len(ratios),
            "within 10%",
            close,
            "median",
            middle,
        )


if __name__ == "__main__":
    main()
