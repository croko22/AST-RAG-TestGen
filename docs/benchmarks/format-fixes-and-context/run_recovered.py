"""Run the tests that compile only after the format fixes. No model calls.

Reuses ``measure`` from the published effectiveness script: JUnit results and JaCoCo
coverage for each recovered test, alone. PIT is skipped. The workdir is only read.

Usage (after ``format_fixes.py``):
  python run_recovered.py --repo <AST-RAG-TestGen> --workdir <compile-rate workdir> --jobs 3
"""

import argparse
import csv
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def mean(rows: list[dict], key: str) -> str:
    values = [float(row[key]) for row in rows if row[key] != ""]
    return f"{sum(values) / len(values):.1f} (n={len(values)}, sum={sum(values):.1f})"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    sys.path[:0] = [str(args.repo), str(args.repo / "scripts")]
    import measure_effectiveness as me

    from core.java_output import GenerationError, ensure_package, extract_java_code

    me.RUN_TIMEOUT = 120  # The published run used 45 s on an idle machine.
    work = args.workdir.resolve()
    tools = {
        name: work / "effectiveness-tools" / location.rsplit("/", 1)[1]
        for name, location in me.TOOLS.items()
    }
    with (HERE / "format-fixes.csv").open(encoding="utf-8") as handle:
        chosen = [
            r
            for r in csv.DictReader(handle)
            if r["as_generated"] != "ok" and r["package_code"] == "ok"
        ]
    with tempfile.TemporaryDirectory(prefix="recovered_") as folder:
        jobs = []
        for index, row in enumerate(chosen):
            original = (args.repo / row["test"]).read_text(encoding="utf-8")
            simple = Path(row["test"]).stem.removesuffix("Test")
            package = find_package(work / "src" / row["project"], simple)
            try:
                code = ensure_package(extract_java_code(original), package)
            except GenerationError:
                code = ensure_package(original, package)
            target = Path(folder) / str(index) / Path(row["test"]).name
            target.parent.mkdir()
            target.write_text(code, encoding="utf-8")
            jobs.append({"project": row["project"], "test": str(target)})
        with ThreadPoolExecutor(args.jobs) as pool:
            rows = []
            for row, result in zip(
                chosen, pool.map(lambda j: me.measure(j, work, tools, False), jobs), strict=True
            ):
                rows.append(result | {"test": row["test"]})
                print(len(rows), result["class"], result["passed"], result["problem"], flush=True)
    for row in rows:
        del row["mutants"], row["killed"]
    me.write_csv(HERE / "recovered-tests.csv", rows)
    ran = [row for row in rows if row["tests"] != ""]
    print(f"recovered {len(rows)}, ran {len(ran)}")
    print("some method passes", sum(r["passed"] > 0 for r in ran))
    print("all methods pass", sum(r["passed"] == r["tests"] > 0 for r in ran))
    print("methods", sum(r["passed"] for r in ran), "of", sum(r["tests"] for r in ran))
    print("line", mean(ran, "line_pct"), "branch", mean(ran, "branch_pct"))


def find_package(source: Path, simple: str) -> str:
    """Same rule as format_fixes.py: the first main source with that name."""
    for path in sorted(source.rglob(f"{simple}.java")):
        if "/src/test/" not in path.as_posix():
            found = re.search(r"^\s*package\s+([\w.]+)", path.read_text("utf-8"), re.MULTILINE)
            return found.group(1) if found else ""
    return ""


if __name__ == "__main__":
    main()
