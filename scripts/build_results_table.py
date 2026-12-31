#!/usr/bin/env python3
"""Build the results table, one row per model and prompt, from the stored CSV files.

It runs no test and makes no model calls. Each line of ``runs.csv`` names a model, a
prompt and the CSV files of that run, so a new run needs only a new line.

    python scripts/build_results_table.py

Scopes in the output:

- ``compiled``: mean over the tests that compile and have a value.
- ``all_saved``: every saved test. A missing value counts as 0, unless the class has
  nothing to measure (no lines, branches, methods or mutants): then it is left out.
- ``all_saved_strict``: the same, but classes with nothing to measure also count as 0.
- ``same_classes_compiled`` and ``same_classes_all``: only the classes that also have a
  human test, with the same two rules. Each value uses the same classes in both rows.
"""

from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BENCHMARKS = REPO_ROOT / "docs" / "benchmarks"
OUTPUT_DIR = BENCHMARKS / "results-table"
# Metric -> the column of classes.csv that says how much there is to measure.
METRICS = {"branch": "branches", "line": "lines", "method": "methods", "mutation": "mutants"}
TABLE_SMELLS = ("AR", "EH", "EA", "UT", "MNT")
# The detector needs the class under test for these, so they can cover fewer files.
NEEDS_CLASS = ("EA", "LT")
HUMAN = "human"
TITLES = {
    "compiled": "Compiling tests only",
    "all_saved": "All saved tests, failures count as 0",
    "all_saved_strict": "All saved tests, classes with nothing to measure also count as 0",
    "same_classes_compiled": "Same classes, compiling tests only",
    "same_classes_all": "Same classes, failures count as 0",
}


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def metric_values(row: dict | None) -> dict[str, float | None]:
    """Read the percentages of one measured test. ``None`` means that it has no value."""
    row = row or {}
    values = {
        name: float(row[f"{name}_pct"]) if row.get(f"{name}_pct") else None
        for name in ("branch", "line", "method")
    }
    mutants = int(row.get("mutants") or 0)
    values["mutation"] = 100 * int(row["killed"]) / mutants if mutants else None
    return values


def read_smells(path: Path | None) -> dict[tuple[str, str], dict[str, float]]:
    """Read the smell counts by project and test. Files that were not measured are left out.

    Smell columns are the ones that start with a capital letter, such as ``AR``.
    """
    if path is None or not path.exists():
        return {}
    smells = {}
    for row in read_csv(path):
        counts = {k: float(v) for k, v in row.items() if re.match("[A-Z]", k) and v != ""}
        if counts:
            counts["tests_per_file"] = float(row["detected_tests"])
            smells[row["project"], row["test"]] = counts
    return smells


def load_run(compile_rate: Path, effectiveness: Path, classes: Path, smells: Path | None) -> list:
    """Join the files of one run. The result has one record per saved test."""
    measured = {(r["project"], r["test"]): r for r in read_csv(effectiveness)}
    sizes = {(r["project"], r["test"]): r for r in read_csv(classes)}
    found = read_smells(smells)
    tests = []
    for row in read_csv(compile_rate):
        key = row["project"], row["test"]
        tests.append(_record(row, row["status"] == "ok", measured.get(key), sizes[key], found))
    return tests


def load_human(human: Path, class_sizes: list[dict], smells: Path | None) -> list[dict]:
    """Read the human tests. The sizes of their classes come from the generated runs.

    A file in which JUnit finds no test, such as an abstract base class, is left out.
    """
    sizes = {(r["project"], r["class"]): r for r in class_sizes}
    found = read_smells(smells)
    return [
        _record(
            row,
            not row["problem"].startswith("does_not_compile"),
            row,
            sizes[row["project"], row["class"]],
            found,
        )
        for row in read_csv(human)
        if row["tests"] != "0"
    ]


def _record(row: dict, compiled: bool, measured: dict | None, size: dict, smells: dict) -> dict:
    return {
        "class": (row["project"], size["class"]),
        "compiled": compiled,
        "values": metric_values(measured),
        # An unknown size is not a zero: the test still counts as a failure.
        "empty": {name for name, column in METRICS.items() if size[column] == "0"},
        "smells": smells.get((row["project"], row["test"]), {}),
    }


def scores(test: dict, metric: str, scope: str) -> float | None:
    """Return the value that a test adds to an average, or ``None`` to leave it out."""
    value = test["values"][metric]
    if value is not None or scope.endswith("compiled"):
        return value
    return None if metric in test["empty"] and scope != "all_saved_strict" else 0.0


def table_row(
    scope: str, model: str, prompt: str, tests: list[dict], partners: list[dict] | None = None
) -> dict:
    """Average the tests of one row. With ``partners``, use a value only if both have one."""
    if scope.endswith("compiled"):
        kept = [i for i, test in enumerate(tests) if test["compiled"]]
    else:
        kept = list(range(len(tests)))

    def averaged(read) -> tuple[float | None, int]:
        values = [
            read(tests[i])
            for i in kept
            if read(tests[i]) is not None and (partners is None or read(partners[i]) is not None)
        ]
        return (sum(values) / len(values) if values else None), len(values)

    compiled = sum(test["compiled"] for test in tests)
    row: dict = {"scope": scope, "model": model, "prompt": prompt}
    row |= {"tests": len(tests), "compiled": compiled}
    row["compile_pct"] = round(100 * compiled / len(tests), 1) if tests else ""
    for metric in METRICS:
        mean, count = averaged(lambda test, m=metric: scores(test, m, scope))
        row[f"{metric}_pct"] = "" if mean is None else round(mean, 1)
        row[f"{metric}_n"] = count
    if scope != "all_saved_strict":
        names = {name for test in tests for name in test["smells"]} - {"tests_per_file"}
        for name in ["tests_per_file", *sorted(names)]:
            mean, count = averaged(lambda test, n=name: test["smells"].get(n))
            row[name] = "" if mean is None else round(mean, 2)
            if name in ("tests_per_file", *NEEDS_CLASS):
                row["smell_files" if name == "tests_per_file" else f"{name}_n"] = count
    return row


def build(runs: list[tuple[str, str, list[dict]]], human: list[dict]) -> list[dict]:
    """Return every row of the table, ordered by scope."""
    rows = []
    for scope in ("compiled", "all_saved", "all_saved_strict"):
        rows += [table_row(scope, model, prompt, tests) for model, prompt, tests in runs]
        if human:
            rows.append(table_row(scope, HUMAN, "", human))
    if not human:
        return rows
    by_class = {test["class"]: test for test in human}
    for scope in ("same_classes_compiled", "same_classes_all"):
        for model, prompt, tests in runs:
            ours = [test for test in tests if test["class"] in by_class]
            if scope == "same_classes_compiled":
                ours = [test for test in ours if test["compiled"]]
            theirs = [by_class[test["class"]] for test in ours]
            rows.append(table_row(scope, model, prompt, ours, theirs))
            # The human row repeats for each run, because each run covers other classes.
            rows.append(table_row(scope, HUMAN, f"classes of {model}, {prompt}", theirs, ours))
    return rows


def to_markdown(rows: list[dict]) -> str:
    """Write one Markdown table per scope. The number of tests follows each percentage."""
    metrics = [f"{name.capitalize()} %" for name in METRICS]
    header = ["Model", "Prompt", "Tests", "Compile %", *metrics, "Tests/file", *TABLE_SMELLS]
    lines = ["# Results by model and prompt", ""]
    lines += ["Built by `scripts/build_results_table.py`. Do not edit it by hand.", ""]
    lines.append("The [README](README.md) has the rules. In brackets: tests behind the average.")
    if not any(row["model"] == HUMAN for row in rows):
        lines += ["", "**The human row is missing:** the human tests were not measured."]
    for scope, title in TITLES.items():
        if not any(row["scope"] == scope for row in rows):
            continue
        lines += ["", f"## {title}", "", "| " + " | ".join(header) + " |"]
        lines.append("| --- | --- |" + " ---: |" * (len(header) - 2))
        for row in (row for row in rows if row["scope"] == scope):
            cells = [row["model"], row["prompt"] or "-", row["tests"], row["compile_pct"]]
            cells += [_cell(row[f"{name}_pct"], row[f"{name}_n"]) for name in METRICS]
            files = row.get("smell_files", 0)
            cells.append(_cell(row.get("tests_per_file", ""), files))
            for name in TABLE_SMELLS:
                count = row.get(f"{name}_n", files)
                cells.append(_cell(row.get(name, ""), None if count == files else count))
            lines.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(lines) + "\n"


def _cell(value: float | str, count: int | None) -> str:
    if value == "":
        return "-"
    return f"{value}" if count is None else f"{value} ({count})"


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(name for row in rows for name in row))
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, restval="", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--runs", type=Path, default=OUTPUT_DIR / "runs.csv")
    parser.add_argument("--human", type=Path, default=BENCHMARKS / "effectiveness" / "human.csv")
    parser.add_argument(
        "--human-smells",
        type=Path,
        default=BENCHMARKS / "effectiveness" / "human-smells" / "per-test.csv",
        help="Optional: the smell columns of the human row stay empty without it.",
    )
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args(argv)

    runs, class_sizes = [], []
    for run in read_csv(args.runs):
        paths = {name: REPO_ROOT / run[name] for name in ("compile_rate", "effectiveness")}
        classes = REPO_ROOT / run["classes"]
        smells = REPO_ROOT / run["smells"] if run["smells"] else None
        runs.append(
            (run["model"], run["prompt"], load_run(**paths, classes=classes, smells=smells))
        )
        class_sizes += read_csv(classes)
    human = []
    if args.human.exists():
        human = load_human(args.human, class_sizes, args.human_smells)
    else:
        print(f"{args.human} is missing: the table has no human row.")
    rows = build(runs, human)
    write_csv(args.output / "table.csv", rows)
    (args.output / "table.md").write_text(to_markdown(rows), encoding="utf-8", newline="\n")
    print(f"{len(rows)} rows written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
