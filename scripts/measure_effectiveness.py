#!/usr/bin/env python3
"""Run the saved tests that compile and measure whether they are useful.

For each test it reports the test methods that pass, the line, branch and method
coverage of the class under test (JaCoCo) and its mutation score (PIT). It makes
no model calls. Run scripts/measure_compile_rate.py first: this script reuses the
projects that it clones and builds.

    python scripts/measure_effectiveness.py --workdir /tmp/compile-rate --jobs 8

``--what human`` measures the project's own test of the same classes instead, and
``--what classes`` counts what each class has to cover, without running its tests.

Results are saved one by one. Run the same command again to continue a stopped run.
A row that differs from the published file is repeated alone five times. The most common
result is kept, and ``*.repeats.csv`` lists every value.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from postproc.coverage import parse_coverage

COMPILE_RATE = REPO_ROOT / "docs" / "benchmarks" / "compile-rate" / "per-test.csv"
OUTPUT_DIR = REPO_ROOT / "docs" / "benchmarks" / "effectiveness"
CENTRAL = "https://repo1.maven.org/maven2/"
TOOLS = {
    "console": "org/junit/platform/junit-platform-console-standalone/1.10.2/"
    "junit-platform-console-standalone-1.10.2.jar",
    "agent": "org/jacoco/org.jacoco.agent/0.8.12/org.jacoco.agent-0.8.12-runtime.jar",
    "jacococli": "org/jacoco/org.jacoco.cli/0.8.12/org.jacoco.cli-0.8.12-nodeps.jar",
    "pitest": "org/pitest/pitest/1.17.0/pitest-1.17.0.jar",
    "pitest-entry": "org/pitest/pitest-entry/1.17.0/pitest-entry-1.17.0.jar",
    "pitest-cli": "org/pitest/pitest-command-line/1.17.0/pitest-command-line-1.17.0.jar",
    "pitest-junit5": "org/pitest/pitest-junit5-plugin/1.2.1/pitest-junit5-plugin-1.2.1.jar",
    "commons-text": "org/apache/commons/commons-text/1.12.0/commons-text-1.12.0.jar",
    "commons-lang3": "org/apache/commons/commons-lang3/3.14.0/commons-lang3-3.14.0.jar",
}
RUN_TIMEOUT = 45
MUTATION_TIMEOUT = 150
# Human tests are larger: some inherit hundreds of methods from a base class.
HUMAN_RUN_TIMEOUT = 180
HUMAN_MUTATION_TIMEOUT = 900
# How often to repeat a row that differs from the published value.
REPEATS = 5
# Milliseconds that PIT adds to the normal time of a test before it stops a mutant. The
# default, 4000, is too short for a test that starts slowly on a busy computer.
PATIENT_MUTANT_TIMEOUT = 30000
# The ice4j libraries include Kotest, which scans the whole classpath for its settings at
# each test start. No measured test uses Kotest.
NO_KOTEST_SCAN = ",".join(
    f"-Dkotest.framework.classpath.scanning.{name}.disable=true" for name in ("config", "autoscan")
)
METRICS = ("line_pct", "branch_pct", "method_pct")
# The columns that decide whether two runs of a test agree.
MEASURED = ("tests", "passed", *METRICS, "mutants", "killed")
KILLED = {"KILLED", "TIMED_OUT", "MEMORY_ERROR", "RUN_ERROR"}


def class_under_test(test_name: str, test_code: str, source_root: Path) -> str | None:
    """Return the full name of the class that ``FooTest`` tests, or None if unclear."""
    simple = test_name.removesuffix("Test")
    names = []
    for path in source_root.rglob(f"{simple}.java"):
        parts = path.relative_to(source_root).parts
        if "test" in parts or "target" in parts:
            continue
        package = re.search(r"^\s*package\s+([\w.]+)\s*;", path.read_text(encoding="utf-8"), re.M)
        names.append(f"{package[1]}.{simple}" if package else simple)
    if len(names) > 1:
        names = [name for name in names if f"import {name};" in test_code]
    return names[0] if len(names) == 1 else None


def test_class_name(test_file: Path, test_code: str) -> str:
    package = re.search(r"^\s*package\s+([\w.]+)\s*;", test_code, re.M)
    return f"{package[1]}.{test_file.stem}" if package else test_file.stem


def parse_summary(output: str) -> tuple[int, int]:
    """Read ``(found, successful)`` test methods from the JUnit console summary."""
    found = re.search(r"\[\s*(\d+) tests found", output)
    passed = re.search(r"\[\s*(\d+) tests successful", output)
    if not found or not passed:
        raise ValueError("no JUnit summary")
    return int(found[1]), int(passed[1])


def first_failure(output: str) -> str:
    """Return the exception type of the first failed test method, if any."""
    found = re.search(r"^\s*=> ([\w.$]+)", output, re.M)
    return found[1] if found else ""


def mutation_score(report: Path) -> tuple[int, int, int]:
    """Read ``(mutants, killed, timed out)`` from a PIT XML report. A time-out is a kill."""
    states = [m.get("status") for m in ET.parse(report).getroot().iter("mutation")]
    return len(states), sum(state in KILLED for state in states), states.count("TIMED_OUT")


def library_classpath(workdir: Path, project: str) -> str:
    """Join the project dependencies and the test libraries, in the order of the compile run."""
    folders = (workdir / "src" / project, workdir / "test-libraries")
    paths = [(f / "compile-rate.classpath").read_text(encoding="utf-8").strip() for f in folders]
    return os.pathsep.join(filter(None, paths))


def junit_launcher(classpath: str, folder: Path) -> Path:
    """Return the JUnit launcher that matches the project: PIT crashes with any other version."""
    version = re.search(r"junit-platform-engine-([\d.]+)\.jar", classpath)
    if version is None:
        raise ValueError("no JUnit Platform engine in the classpath")
    name = f"junit-platform-launcher-{version[1]}.jar"
    if not (folder / name).exists():
        location = f"org/junit/platform/junit-platform-launcher/{version[1]}/{name}"
        urllib.request.urlretrieve(CENTRAL + location, folder / name)
    return folder / name


def _run(command: list[str], cwd: Path, timeout: int) -> str:
    result = subprocess.run(
        command, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout
    )
    return result.stdout + result.stderr


def _empty_record(project: str, test: str) -> dict:
    fields = ["class", *MEASURED, "timed_out", "first_failure", "problem"]
    return {"project": project, "test": test, **dict.fromkeys(fields, "")}


def measure(
    row: dict, workdir: Path, tools: dict[str, Path], mutate: bool, patient: bool = False
) -> dict:
    """Run one test alone and describe the outcome."""
    project, test_file = row["project"], REPO_ROOT / row["test"]
    source = workdir / "src" / project
    code = test_file.read_text(encoding="utf-8")
    record = _empty_record(project, row["test"])
    target = class_under_test(test_file.stem, code, source)
    if target is None:
        return record | {"problem": "class_not_identified"}
    record["class"] = target
    with tempfile.TemporaryDirectory(prefix="effect_", ignore_cleanup_errors=True) as folder:
        run = Path(folder)
        (run / "out").mkdir()
        classes = source / "target" / "classes"
        classpath = os.pathsep.join(
            filter(None, [str(run / "out"), str(classes), library_classpath(workdir, project)])
        )
        limits = (RUN_TIMEOUT, MUTATION_TIMEOUT)
        try:
            _run(_javac(run / "out", classpath, test_file), run, RUN_TIMEOUT)
            name = test_class_name(test_file, code)
            _execute(record, name, run, run, classpath, classes, tools, mutate, limits, patient)
        except subprocess.TimeoutExpired as error:
            record["problem"] = _timeout_problem(error)
    return record


def human_test(target: str, source: Path) -> Path | None:
    """Return the project's own test of a class: same package, usual JUnit file names."""
    *package, simple = target.split(".")
    folder = source.joinpath("src", "test", "java", *package)
    for name in (f"{simple}Test", f"Test{simple}", f"{simple}Tests"):
        if (folder / f"{name}.java").exists():
            return folder / f"{name}.java"
    return None


def service_sources(tests: Path) -> list[Path]:
    """List the test classes that JUnit loads by name from ``META-INF/services``.

    No test refers to them, so javac would not find them, and JUnit stops without them.
    """
    sources = []
    for path in sorted((tests / "resources" / "META-INF" / "services").glob("*")):
        for line in path.read_text(encoding="utf-8").splitlines():
            name = line.split("#")[0].strip()
            source = (tests / "java").joinpath(*name.split(".")).with_suffix(".java")
            if name and source.exists():
                sources.append(source)
    return sources


def measure_human(
    row: dict, workdir: Path, tools: dict[str, Path], mutate: bool, patient: bool = False
) -> dict:
    """Run the project's own test of ``row["class"]`` with the same tools.

    It runs in a copy of the project, because some tests read files by relative path
    and could write there. javac also compiles the helper classes that the test uses.
    """
    project, target = row["project"], row["class"]
    source = workdir / "src" / project
    test_file = source / row["test"]
    code = test_file.read_text(encoding="utf-8")
    record = _empty_record(project, row["test"]) | {"class": target}
    with tempfile.TemporaryDirectory(prefix="human_", ignore_cleanup_errors=True) as folder:
        run = Path(folder)
        (run / "out").mkdir()
        copy = run / "project"
        shutil.copytree(source, copy, ignore=shutil.ignore_patterns(".git", "target"))
        (copy / "target").mkdir()
        classes = source / "target" / "classes"
        own = [run / "out", copy / "src" / "test" / "resources", classes]
        classpath = os.pathsep.join([*map(str, own), library_classpath(workdir, project)])
        command = _javac(run / "out", classpath, test_file)
        command += map(str, service_sources(source / "src" / "test"))
        command += ["-implicit:class", "-sourcepath", str(source / "src" / "test" / "java")]
        try:
            messages = _run(command, run, HUMAN_RUN_TIMEOUT)
            name = test_class_name(test_file, code)
            if not (run / "out" / Path(*name.split("."))).with_suffix(".class").exists():
                error = re.search(r"error: .*", messages)
                return record | {"problem": f"does_not_compile: {error[0] if error else ''}"}
            limits = (HUMAN_RUN_TIMEOUT, HUMAN_MUTATION_TIMEOUT)
            _execute(record, name, run, copy, classpath, classes, tools, mutate, limits, patient)
        except subprocess.TimeoutExpired as error:
            record["problem"] = _timeout_problem(error)
    return record


def _javac(out: Path, classpath: str, test_file: Path) -> list[str]:
    options = ["javac", "-proc:none", "-nowarn", "-encoding", "UTF-8", "-d", str(out)]
    return [*options, "-cp", classpath, str(test_file)]


def _timeout_problem(error: subprocess.TimeoutExpired) -> str:
    return f"{'mutation' if 'pitest' in ' '.join(error.cmd) else 'run'}_timeout"


def class_files(classes: Path, target: str) -> list[Path]:
    """List the compiled files of a class and its nested classes."""
    relative = Path(*target.split("."))
    return [
        path
        for path in (classes / relative.parent).glob(f"{relative.name}*.class")
        if path.stem == relative.name or path.stem.startswith(f"{relative.name}$")
    ]


def _execute(
    record: dict,
    test: str,
    run: Path,
    cwd: Path,
    classpath: str,
    classes: Path,
    tools: dict[str, Path],
    mutate: bool,
    limits: tuple[int, int],
    patient: bool,
) -> None:
    """Run a compiled test in ``cwd`` and fill in the record. Reports go to ``run``."""
    target = record["class"]
    output = _run(
        ["java", "-XX:TieredStopAtLevel=1", "-Djava.awt.headless=true"]
        + [f"-javaagent:{tools['agent']}=destfile={run / 'jacoco.exec'},includes={target}*"]
        + ["-jar", str(tools["console"]), "execute", "-cp", classpath]
        + ["--select-class", test, "--details", "summary", "--disable-banner"],
        cwd,
        limits[0],
    )
    if "tests found" not in output:
        record["problem"] = "no_junit_summary"
        return
    record["tests"], record["passed"] = parse_summary(output)
    record["first_failure"] = first_failure(output)
    report = ["java", "-jar", str(tools["jacococli"]), "report", str(run / "jacoco.exec")]
    for path in class_files(classes, target):
        report += ["--classfiles", str(path)]
    _run([*report, "--xml", str(run / "jacoco.xml")], run, limits[0])
    coverage = parse_coverage(run / "jacoco.xml", target)
    for key in METRICS:
        value = getattr(coverage, key)
        record[key] = "" if value is None else round(value, 1)
    if mutate and record["passed"]:
        _mutate(record, target, test, run, cwd, classpath, tools, limits[1], patient)


def _pit(
    targets: str,
    test: str,
    run: Path,
    classpath: str,
    tools: dict[str, Path],
    patient: bool = False,
) -> list[str]:
    """Build the PIT command. Its report goes to ``run/pit/mutations.xml``."""
    pit = [str(tools[name]) for name in tools if name.startswith(("pitest", "commons"))]
    launcher = str(junit_launcher(classpath, tools["pitest"].parent))
    return (
        ["java", "-cp", os.pathsep.join([*pit, classpath, launcher])]
        + ["org.pitest.mutationtest.commandline.MutationCoverageReport"]
        + ["--reportDir", str(run / "pit"), "--targetClasses", targets]
        + ["--targetTests", test, "--sourceDirs", str(run), "--outputFormats", "XML"]
        + ["--timestampedReports=false", "--skipFailingTests=true", "--threads", "1"]
        + (
            ["--timeoutConst", str(PATIENT_MUTANT_TIMEOUT), "--jvmArgs", NO_KOTEST_SCAN]
            if patient
            else []
        )
    )


def _mutate(
    record: dict,
    target: str,
    test: str,
    run: Path,
    cwd: Path,
    classpath: str,
    tools: dict[str, Path],
    timeout: int,
    patient: bool = False,
) -> None:
    output = _run(_pit(f"{target},{target}$*", test, run, classpath, tools, patient), cwd, timeout)
    report = run / "pit" / "mutations.xml"
    if not report.exists():
        found_none = "No mutations found" in output
        record["problem"] = "no_mutants" if found_none else "no_mutation_report"
        return
    try:
        record["mutants"], record["killed"], record["timed_out"] = mutation_score(report)
    except ET.ParseError:
        # PIT stopped while it was writing the report.
        record["problem"] = "broken_mutation_report"


def count_mutants(report: Path) -> Counter:
    """Count the mutants of each top-level class in a PIT XML report."""
    names = (m.findtext("mutatedClass", "") for m in ET.parse(report).getroot().iter("mutation"))
    return Counter(name.split("$")[0] for name in names)


def package_globs(classes: Path) -> list[str]:
    """Return one PIT class filter per package root, such as ``org.jsoup.*``.

    A short filter such as ``org.*`` would match PIT itself, which PIT refuses.
    """
    globs = []
    for root in sorted(classes.iterdir()):
        if not any(root.rglob("*.class")) or root.name == "META-INF":
            continue
        while len(inside := list(root.iterdir())) == 1 and inside[0].is_dir():
            root = inside[0]
        globs.append(".".join(root.relative_to(classes).parts) + ".*")
    return globs


def class_sizes(project: str, saved: list[dict], workdir: Path, tools: dict[str, Path]) -> list:
    """Count the lines, branches, methods and mutants of the class of every saved test.

    JaCoCo and PIT list them for the whole project with a test that covers nothing.
    The counts stay empty if the class, or its compiled file, is not identified.
    """
    source = workdir / "src" / project
    classes = source / "target" / "classes"
    with tempfile.TemporaryDirectory(prefix="sizes_", ignore_cleanup_errors=True) as folder:
        run = Path(folder)
        (run / "out").mkdir()
        # META-INF/versions repeats classes for newer Java versions, which JaCoCo rejects.
        roots = [path for path in classes.iterdir() if path.is_dir() and path.name != "META-INF"]
        report = ["java", "-jar", str(tools["jacococli"]), "report"]
        for path in roots:
            report += ["--classfiles", str(path)]
        _run([*report, "--xml", str(run / "jacoco.xml")], run, HUMAN_RUN_TIMEOUT)
        empty = run / "EmptyTest.java"
        empty.write_text("class EmptyTest { @org.junit.jupiter.api.Test void t() {} }", "utf-8")
        classpath = os.pathsep.join(
            [str(run / "out"), str(classes), library_classpath(workdir, project)]
        )
        _run(_javac(run / "out", classpath, empty), run, RUN_TIMEOUT)
        targets = ",".join(package_globs(classes))
        _run(_pit(targets, "EmptyTest", run, classpath, tools), run, HUMAN_MUTATION_TIMEOUT)
        mutants = count_mutants(run / "pit" / "mutations.xml")
        rows = []
        for row in saved:
            test_file = REPO_ROOT / row["test"]
            code = test_file.read_text(encoding="utf-8")
            target = class_under_test(test_file.stem, code, source) or ""
            size = dict.fromkeys(["lines", "branches", "methods", "mutants"], "")
            if target and class_files(classes, target):
                found = parse_coverage(run / "jacoco.xml", target)
                size = {
                    "lines": found.missed_lines + found.covered_lines,
                    "branches": found.missed_branches + found.covered_branches,
                    "methods": found.missed_methods + found.covered_methods,
                    "mutants": mutants[target],
                }
            rows.append({"project": project, "test": row["test"], "class": target, **size})
    return rows


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def summarize(rows: list[dict], saved: int) -> dict:
    """Aggregate over the tests that compile and, as zero otherwise, over all saved tests."""
    ran = [row for row in rows if row["tests"] != ""]
    line = [float(row["line_pct"]) for row in ran if row["line_pct"] != ""]
    branch = [float(row["branch_pct"]) for row in ran if row["branch_pct"] != ""]
    method = [float(row["method_pct"]) for row in ran if row["method_pct"] != ""]
    scores = [
        100 * int(r["killed"]) / int(r["mutants"]) for r in ran if r["mutants"] not in ("", 0)
    ]
    # PIT needs a passing test, so a file where every method fails has no score: it detects nothing.
    nothing_passes = sum(row["passed"] == 0 and row["line_pct"] != "" for row in ran)
    return {
        "saved": saved,
        "compiled": len(rows),
        "ran": len(ran),
        "all_methods_pass": sum(row["tests"] == row["passed"] and row["tests"] > 0 for row in ran),
        "methods": sum(row["tests"] for row in ran),
        "methods_passed": sum(row["passed"] for row in ran),
        "line_pct_compiled": _mean(line),
        "branch_pct_compiled": _mean(branch),
        "method_pct_compiled": _mean(method),
        "mutation_pct_measured": _mean(scores),
        "mutation_pct_with_failing": _mean(scores + [0.0] * nothing_passes),
        "line_n": len(line),
        "branch_n": len(branch),
        "method_n": len(method),
        "mutation_n": len(scores),
        "line_pct_all_saved": round(sum(line) / saved, 1) if saved else None,
    }


def fetch_tools(folder: Path) -> dict[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, location in TOOLS.items():
        paths[name] = folder / location.rsplit("/", 1)[1]
        if not paths[name].exists():
            urllib.request.urlretrieve(CENTRAL + location, paths[name])
    return paths


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _inconclusive(row: dict) -> bool:
    """Tell whether a busy computer, not the test, may explain the result.

    PIT counts a mutant that times out as killed, and a slow start also looks like that.
    """
    stopped = row["problem"].endswith("_timeout") or row["problem"] == "broken_mutation_report"
    return stopped or bool(int(row.get("timed_out") or 0))


def run_all(
    measure_one: Callable[..., dict], tests: list[dict], jobs: int, partial: Path
) -> list[dict]:
    """Measure the tests in parallel. An inconclusive test runs again, alone
    and with more time for each mutant.

    Each result is saved in ``partial`` at once, one JSON object per line. If the run is
    stopped, the next one reads them and measures only the rest. The caller deletes the
    file after it writes the final CSV.
    """
    done: dict[tuple, dict] = {}
    partial.parent.mkdir(parents=True, exist_ok=True)
    if partial.exists():
        text = partial.read_text(encoding="utf-8")
        for line in text.splitlines():
            # A shutdown can cut off the last line.
            with contextlib.suppress(json.JSONDecodeError):
                row = json.loads(line)
                done[row["project"], row["test"]] = row
        if text and not text.endswith("\n"):
            partial.write_text(text + "\n", encoding="utf-8")
    todo = [test for test in tests if (test["project"], test["test"]) not in done]

    with partial.open("a", encoding="utf-8") as handle:

        def save(row: dict, label: str) -> None:
            done[row["project"], row["test"]] = row
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            print(f"{label} {row['class']} {row['problem']}", file=sys.stderr)

        with ThreadPoolExecutor(jobs) as pool:
            for future in as_completed([pool.submit(measure_one, test) for test in todo]):
                save(future.result(), f"{len(done) + 1}/{len(tests)}")
        for test in tests:
            if _inconclusive(done[test["project"], test["test"]]):
                save(measure_one(test, patient=True), "again")
    return [done[test["project"], test["test"]] for test in tests]


def settle(
    measure_one: Callable[..., dict], tests: list[dict], rows: list[dict], published: Path
) -> tuple[list[dict], list[dict]]:
    """Repeat alone every row that differs from the published file.

    The most common of the repeats is kept, whichever value it is. The second result
    lists each column that differed, with all its values.
    """
    if not published.exists():
        return rows, []
    with published.open(encoding="utf-8") as handle:
        before = {(row["project"], row["test"]): row for row in csv.DictReader(handle)}
    settled, log = [], []
    for test, row in zip(tests, rows, strict=True):
        old = before.get((row["project"], row["test"]), {})
        changed = [key for key in MEASURED if old.get(key, str(row.get(key))) != str(row.get(key))]
        if changed:
            repeats = [measure_one(test, patient=True) for _ in range(REPEATS)]
            texts = [json.dumps(repeat) for repeat in repeats]
            kept = json.loads(Counter(texts).most_common(1)[0][0])
            for key in changed:
                log.append(
                    {
                        "project": row["project"],
                        "test": row["test"],
                        "column": key,
                        "published_before": old[key],
                        "this_run": str(row[key]),
                        "repeats_alone": " ".join(str(repeat[key]) for repeat in repeats),
                        "kept": str(kept[key]),
                    }
                )
            row = kept
        settled.append(row)
    return settled, log


def human_tests(sizes: list[dict], workdir: Path) -> list[dict]:
    """List the classes of the saved tests that also have a human test, once each."""
    found = {}
    for row in sizes:
        source = workdir / "src" / row["project"]
        test = human_test(row["class"], source) if row["class"] else None
        if test is not None:
            path = test.relative_to(source).as_posix()
            found[row["project"], row["class"]] = {**row, "test": path}
    return list(found.values())


def stability_groups(rows: list[dict], size: int, seed: int, extra: set[str]) -> dict:
    """Choose the classes to measure again: a random sample, and the ones in doubt.

    ``extra`` holds classes measured on a busy computer. A class can be in two groups.
    """
    scored = [row for row in rows if row["mutants"] not in ("", "0")]
    return {
        "random": random.Random(seed).sample(scored, min(size, len(scored))),
        "busy": [row for row in scored if row["class"] in extra],
        "timed_out": [row for row in scored if row.get("timed_out") not in (None, "", "0")],
    }


def compare_runs(first: dict, again: dict) -> dict:
    """Put two runs of one test side by side."""
    pairs = {key: (first[key], str(again[key])) for key in MEASURED if key in first}

    def score(index: int) -> float:
        mutants, killed = pairs["mutants"][index], pairs["killed"][index]
        return 100 * int(killed) / int(mutants) if mutants else 0.0

    return {
        **{key: again[key] for key in ("project", "test", "class")},
        **{f"{key}_first": pairs[key][0] for key in ("mutants", "killed")},
        **{f"{key}_again": pairs[key][1] for key in ("mutants", "killed")},
        "timed_out_again": again["timed_out"],
        "score_change": round(score(1) - score(0), 1),
        "changed": " ".join(key for key, (old, new) in pairs.items() if old != new),
        "problem_again": again["problem"],
    }


def measure_and_write(
    measure_one: Callable[..., dict], tests: list[dict], jobs: int, output: Path
) -> list[dict]:
    """Measure the tests, settle the differences with ``output`` and replace it."""
    partial = output.with_suffix(".partial.jsonl")
    rows = run_all(measure_one, tests, jobs, partial)
    rows, log = settle(measure_one, tests, rows, output)
    if log:
        write_csv(output.with_suffix(".repeats.csv"), log)
    write_csv(output, rows)
    partial.unlink()
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True, help="Folder of the compile run.")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR, help="Folder for the CSV files.")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    parser.add_argument("--project", help="Measure only this project.")
    parser.add_argument("--no-mutation", action="store_true", help="Skip PIT.")
    parser.add_argument(
        "--compile-rate", type=Path, default=COMPILE_RATE, help="per-test.csv of the compile run."
    )
    parser.add_argument(
        "--what",
        choices=["generated", "human", "classes", "stability"],
        default="generated",
        help="Saved tests, the project's own tests (needs classes.csv), class sizes, or a "
        "second run of a random sample of human.csv.",
    )
    parser.add_argument("--sample", type=int, default=30, help="Classes in the stability check.")
    parser.add_argument(
        "--busy", type=Path, help="Classes to add to the check, one full name per line."
    )
    parser.add_argument("--seed", type=int, default=48, help="Seed of that sample.")
    args = parser.parse_args(argv)

    workdir = args.workdir.resolve()
    tools = fetch_tools(workdir / "effectiveness-tools")
    with args.compile_rate.open(encoding="utf-8") as handle:
        saved = [r for r in csv.DictReader(handle) if args.project in (None, r["project"])]
    projects = list(dict.fromkeys(row["project"] for row in saved))
    for project in projects:
        # Download before the threads start, so that they never write the same file.
        junit_launcher(library_classpath(workdir, project), tools["pitest"].parent)

    if args.what == "classes":
        by_project = [[r for r in saved if r["project"] == project] for project in projects]
        with ThreadPoolExecutor(args.jobs) as pool:
            sizes = pool.map(lambda p, r: class_sizes(p, r, workdir, tools), projects, by_project)
            write_csv(args.output / "classes.csv", [row for rows in sizes for row in rows])
        return 0
    if args.what == "human":
        with (args.output / "classes.csv").open(encoding="utf-8") as handle:
            sizes = [r for r in csv.DictReader(handle) if r["project"] in projects]
        measure_and_write(
            lambda r, patient=False: measure_human(
                r, workdir, tools, not args.no_mutation, patient
            ),
            human_tests(sizes, workdir),
            args.jobs,
            args.output / "human.csv",
        )
        return 0

    if args.what == "stability":
        with (args.output / "human.csv").open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        extra = set(args.busy.read_text(encoding="utf-8").split()) if args.busy else set()
        groups = stability_groups(rows, args.sample, args.seed, extra)
        tests = {row["class"]: row for group in groups.values() for row in group}
        partial = args.output / "human.stability.partial.jsonl"
        again = run_all(
            lambda r, patient=False: measure_human(r, workdir, tools, True, patient),
            list(tests.values()),
            args.jobs,
            partial,
        )
        compared = {row["class"]: compare_runs(tests[row["class"]], row) for row in again}
        result = [
            {"group": name, **compared[row["class"]]} for name in groups for row in groups[name]
        ]
        write_csv(args.output / "human.stability.csv", result)
        partial.unlink()
        for name in groups:
            changes = [row["score_change"] for row in result if row["group"] == name]
            if changes:
                mean = sum(changes) / len(changes)
                moved = sum(change != 0 for change in changes)
                print(f"{name}: {len(changes)} classes, {moved} changed, mean {mean:+.2f} points")
        return 0

    compiled = [row for row in saved if row["status"] == "ok"]
    if not compiled:
        print("No saved test of this project compiles.")
        return 0
    rows = measure_and_write(
        lambda r, patient=False: measure(r, workdir, tools, not args.no_mutation, patient),
        compiled,
        args.jobs,
        args.output / "per-test.csv",
    )
    summary = []
    for project in [*projects, "TOTAL"]:
        chosen = [r for r in rows if project in ("TOTAL", r["project"])]
        count = sum(project in ("TOTAL", r["project"]) for r in saved)
        summary.append({"project": project, **summarize(chosen, count)})
    write_csv(args.output / "summary.csv", summary)
    print(json.dumps(summary[-1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
