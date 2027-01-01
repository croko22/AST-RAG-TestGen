#!/usr/bin/env python3
"""Measure how far fixed rules take the saved tests, without calling a model.

Each step starts from the files that still fail: format fixes, missing imports, and
removal of the test methods with errors. Then every test that compiles is run with
JUnit, JaCoCo and PIT, as in scripts/measure_effectiveness.py.

Run scripts/measure_compile_rate.py first: this script only reads its workdir.

    python scripts/measure_free_repair.py --workdir /tmp/compile-rate --jobs 8

Each result is saved at once in per-test.partial.jsonl: run the same command again to
continue a stopped run.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from core.free_repair import (
    CompileError,
    TypeIndex,
    add_missing_imports,
    count_tests,
    remove_broken_tests,
)
from core.java_output import GenerationError, ensure_package, extract_java_code
from scripts import measure_effectiveness as effectiveness

OUTPUT_DIR = REPO_ROOT / "docs" / "benchmarks" / "free-repair"
COMPILER = Path(__file__).with_name("CompileEach.java")
STEPS = ["as_generated", "format", "imports", "removal"]
IMPORT_ROUNDS = 2
REMOVAL_ROUNDS = 3
RUN_TIMEOUT = 120  # The published run used 45 s on an idle machine.


def java(*arguments: str) -> list[str]:
    options = ["-XX:ActiveProcessorCount=1", "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8"]
    return ["java", *options, "-Xmx1500m", str(COMPILER), *arguments]


def group_types(names: list[str]) -> dict[str, list[str]]:
    """Group full type names by simple name."""
    grouped = defaultdict(list)
    for name in names:
        grouped[name.rpartition(".")[2]].append(name)
    return dict(grouped)


def project_types(classes: Path) -> dict[str, set[str]]:
    """Index the compiled types of a project, without anonymous and local classes."""
    names = [p.relative_to(classes).with_suffix("").as_posix() for p in classes.rglob("*.class")]
    named = [n.replace("/", ".").replace("$", ".") for n in names if not re.search(r"\$\d", n)]
    return {simple: set(full) for simple, full in group_types(named).items()}


def main_packages(source: Path) -> dict[str, str]:
    """Map each main class of a project to its package. The first file wins."""
    packages: dict[str, str] = {}
    for path in sorted(source.rglob("*.java")):
        if "/src/test/" not in path.as_posix() and path.stem not in packages:
            code = path.read_text("utf-8", errors="ignore")
            match = re.search(r"^\s*package\s+([\w.]+)", code, re.MULTILINE)
            packages[path.stem] = match[1] if match else ""
    return packages


def fix_format(code: str, package: str) -> str:
    """Remove text around the class and declare its package."""
    try:
        code = extract_java_code(code)
    except GenerationError:
        pass  # Keep the file: the package line can still help.
    return ensure_package(code, package)


def parse_errors(output: str) -> dict[int, list[CompileError]]:
    """Read the output of CompileEach.java. A source that compiles has an empty list."""
    found: dict[int, list[CompileError]] = {}
    for line in output.splitlines():
        index, number, code, message = line.split("\t", 3)
        errors = found.setdefault(int(index), [])
        if code != "ok":
            errors.append(CompileError(int(number), code, message))
    return found


class Compiler:
    """Compiles many tests, each one alone, against its project."""

    def __init__(self, workdir: Path, folder: Path, jobs: int) -> None:
        self.workdir, self.folder, self.jobs = workdir, folder, jobs

    def classpath(self, project: str) -> Path:
        path = self.folder / f"{project}.cp"
        if not path.exists():
            classes = self.workdir / "src" / project / "target" / "classes"
            libraries = effectiveness.library_classpath(self.workdir, project)
            path.write_text(os.pathsep.join([str(classes), libraries]), "utf-8")
        return path

    def compile(self, rows: list[dict], codes: dict[int, str]) -> dict[int, list[CompileError]]:
        lines = []
        for index, code in codes.items():
            source = self.folder / f"{index}.java"
            source.write_text(code, encoding="utf-8", newline="\n")
            project, name = rows[index]["project"], Path(rows[index]["test"]).name
            lines.append(f"{index}\t{self.classpath(project)}\t{name}\t{source}")

        def run(part: int) -> str:
            listing = self.folder / f"part-{part}.tsv"
            listing.write_text("\n".join(lines[part :: self.jobs]) + "\n", "utf-8")
            result = subprocess.run(java(str(listing)), capture_output=True, encoding="utf-8")
            if result.returncode:
                raise RuntimeError(result.stderr)
            return result.stdout

        with ThreadPoolExecutor(self.jobs) as pool:
            return parse_errors("".join(pool.map(run, range(min(self.jobs, len(lines))))))


def repair(
    rows: list[dict],
    codes: dict[int, str],
    packages: dict[str, dict[str, str]],
    types: dict[str, TypeIndex],
    compiler: Compiler,
) -> tuple[dict[int, str], dict[int, str], dict[int, list[CompileError]]]:
    """Apply the steps in order.

    Returns the step at which each test first compiles, its source at that point, and the
    errors that were left after the imports, which are the ones a model has to answer for.
    """
    step: dict[int, str] = {}
    done: dict[int, str] = {}

    def check(name: str, attempts: dict[int, str]) -> dict[int, list[CompileError]]:
        errors = compiler.compile(rows, attempts) if attempts else {}
        for index, found in errors.items():
            if not found:
                step[index], done[index] = name, attempts[index]
        print(f"{name}: {len(done)} of {len(rows)} compile", file=sys.stderr, flush=True)
        return {index: found for index, found in errors.items() if found}

    failing = check("as_generated", codes)
    current = {}
    for index in failing:
        row = rows[index]
        simple = Path(row["test"]).stem.removesuffix("Test")
        current[index] = fix_format(codes[index], packages[row["project"]].get(simple, ""))
    failing = check("format", current)
    for _ in range(IMPORT_ROUNDS):
        for index, errors in failing.items():
            known = types[rows[index]["project"]]
            current[index] = add_missing_imports(current[index], errors, known)
        failing = check("imports", {index: current[index] for index in failing})
    left = failing
    for _ in range(REMOVAL_ROUNDS):
        attempts = {}
        for index, errors in failing.items():
            code = remove_broken_tests(current[index], [error.line for error in errors])
            if code is not None:
                attempts[index] = current[index] = code
        failing = check("removal", attempts)
    return step, done, left


def _mean(values: list[float], over: int) -> float | None:
    return round(sum(values) / over, 1) if over else None


def summarize(rows: list[dict]) -> list[dict]:
    """Accumulate the results step by step, counting every saved test that fails as zero."""
    table, written = [], sum(row["tests_written"] for row in rows)
    for position, name in enumerate(STEPS):
        chosen = [row for row in rows if row["step"] in STEPS[: position + 1]]
        ran = [row for row in chosen if row.get("tests") not in ("", None)]
        line = [float(row["line_pct"]) for row in ran if row["line_pct"] != ""]
        scores = [
            100 * int(r["killed"]) / int(r["mutants"]) for r in ran if r["mutants"] not in ("", 0)
        ]
        kept = sum(row["tests_kept"] for row in chosen)
        passed = sum(row["passed"] for row in ran)
        table.append(
            {
                "step": name,
                "files": len(chosen),
                "files_pct": _mean([100.0] * len(chosen), len(rows)),
                "tests_compile": kept,
                "tests_compile_pct": _mean([100.0] * kept, written),
                "tests_pass": passed,
                "tests_pass_pct": _mean([100.0] * passed, written),
                "files_some_pass": sum(row["passed"] > 0 for row in ran),
                "files_all_pass": sum(row["passed"] == row["tests"] > 0 for row in ran),
                "line_pct_measured": _mean(line, len(line)),
                "line_pct_all_saved": _mean(line, len(rows)),
                "mutation_pct_measured": _mean(scores, len(scores)),
                "mutation_pct_all_saved": _mean(scores, len(rows)),
                "line_n": len(line),
                "mutation_n": len(scores),
            }
        )
    return table


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True, help="Folder of the compile run.")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR, help="Folder for the CSV files.")
    parser.add_argument(
        "--sources", type=Path, help="Folder of the repaired tests (default: in the workdir)."
    )
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    parser.add_argument("--project", help="Measure only this project.")
    parser.add_argument("--no-run", action="store_true", help="Compile, but do not run the tests.")
    parser.add_argument("--no-mutation", action="store_true", help="Skip PIT.")
    args = parser.parse_args(argv)

    workdir = args.workdir.resolve()
    with effectiveness.COMPILE_RATE.open(encoding="utf-8") as handle:
        saved = [r for r in csv.DictReader(handle) if args.project in (None, r["project"])]
    rows = [{"project": row["project"], "test": row["test"]} for row in saved]
    codes = {i: (REPO_ROOT / r["test"]).read_text("utf-8") for i, r in enumerate(rows)}
    listing = subprocess.run(java("--jdk-types"), capture_output=True, text=True, check=True)
    jdk = group_types(listing.stdout.split())
    projects = sorted({row["project"] for row in rows})
    sources = {project: workdir / "src" / project for project in projects}
    packages = {project: main_packages(source) for project, source in sources.items()}
    types = {p: TypeIndex(project_types(s / "target" / "classes"), jdk) for p, s in sources.items()}

    with tempfile.TemporaryDirectory(prefix="free_repair_", ignore_cleanup_errors=True) as folder:
        compiler = Compiler(workdir, Path(folder), args.jobs)
        step, done, left = repair(rows, codes, packages, types, compiler)
        changed = (args.sources or workdir / "free-repair-sources").resolve()
        jobs = []
        for index, row in enumerate(rows):
            row["step"] = step.get(index, "never")
            row["tests_written"] = count_tests(codes[index])
            row["tests_kept"] = count_tests(done[index]) if index in done else 0
            row["errors_after_imports"] = len(left.get(index, []))
            if index in done:
                # A new repair gets a new path, so a saved result is never reused for it.
                digest = hashlib.sha1(done[index].encode()).hexdigest()[:8]
                target = changed / f"{index}-{digest}" / Path(row["test"]).name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(done[index], encoding="utf-8", newline="\n")
                # measure() joins this to the repository root: an absolute path replaces it.
                jobs.append((index, {"project": row["project"], "test": str(target)}))
        partial = args.output / "per-test.partial.jsonl"
        if not args.no_run:
            run_tests(rows, jobs, workdir, args.jobs, not args.no_mutation, partial)
    effectiveness.write_csv(args.output / "per-test.csv", rows)
    effectiveness.write_csv(
        args.output / "errors.csv",
        [
            {"test": rows[i]["test"], "line": e.line, "error": e.code, "message": e.message}
            for i, errors in sorted(left.items())
            for e in errors
        ],
    )
    if not args.no_run:
        table = summarize(rows)
        effectiveness.write_csv(args.output / "summary.csv", table)
        partial.unlink(missing_ok=True)
        print(json.dumps(table, indent=1))
    return 0


def run_tests(
    rows: list[dict], jobs: list, workdir: Path, workers: int, mutate: bool, partial: Path
) -> None:
    """Run each repaired test alone and add its results to its row."""
    effectiveness.RUN_TIMEOUT = RUN_TIMEOUT
    tools = effectiveness.fetch_tools(workdir / "effectiveness-tools")
    for project in {job["project"] for _, job in jobs}:
        classpath = effectiveness.library_classpath(workdir, project)
        effectiveness.junit_launcher(classpath, tools["pitest"].parent)
    fields = ["class", *effectiveness.MEASURED, "timed_out", "first_failure", "problem"]
    for row in rows:
        row.update(dict.fromkeys(fields, ""))
    results = effectiveness.run_all(
        lambda test, patient=False: effectiveness.measure(test, workdir, tools, mutate, patient),
        [job for _, job in jobs],
        workers,
        partial,
    )
    for (index, _), result in zip(jobs, results, strict=True):
        rows[index].update({name: result[name] for name in fields})


if __name__ == "__main__":
    raise SystemExit(main())
