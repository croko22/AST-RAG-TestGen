"""Count test smells in the saved generated tests.

This runs TestSmellDetector (tsDetect, GPL-3.0) on every saved ``*Test.java``. The
release jar is downloaded and checked against a SHA-256. It makes no LLM calls.

The detector only knows JUnit 3 and 4: it skips every test method that is not
``public``. So it reads a temporary copy of each file in which JUnit 5 test
methods are public and JUnit 5 annotations have their JUnit 4 names. No line
moves and the saved tests are not changed. ``--as-saved`` turns this off.

Usage:
    python scripts/measure_test_smells.py --workdir /tmp/test-smells

The release flags every test method as a Magic Number Test, so that one threshold
is raised from 0 to 1. The other thresholds are the detector's defaults.

``--tests human.csv`` reads the projects' own tests listed by
``measure_effectiveness.py --what human`` instead of the saved ones.

A file that the detector cannot parse, or in which it finds no test, is listed in
``unparsed.csv`` and left out of every average.

Requires git and a JDK (17 was used for the published numbers).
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
import urllib.request
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS.parent)]

from measure_compile_rate import PROJECTS, REPO_ROOT, _run, saved_tests, write_csv

from core.parsing.parser import JavaParser

OUTPUT_DIR = SCRIPTS.parent / "docs" / "benchmarks" / "test-smells"
COMPILE_RESULTS = SCRIPTS.parent / "docs" / "benchmarks" / "compile-rate" / "per-test.csv"

JAR_URL = (
    "https://github.com/TestSmells/TestSmellDetector/releases/download/v2.2/TestSmellDetector.jar"
)
# Computed from the first download: GitHub publishes no digest for this release.
JAR_SHA256 = "6a12de6d1613c7ee9e845a2b69d876834f8ee98379e85d38c0e6027f7110f7bc"
DETECTOR_TIMEOUT = 900

# Detector name -> column. The columns are the abbreviations AgoneTest uses; VT and
# DpT are the two detector smells that AgoneTest does not list.
SMELLS = {
    "Assertion Roulette": "AR",
    "Conditional Test Logic": "CTL",
    "Constructor Initialization": "CI",
    "Default Test": "DT",
    "Duplicate Assert": "DA",
    "Eager Test": "EA",
    "EmptyTest": "EM",
    "Exception Catching Throwing": "EH",
    "General Fixture": "GF",
    "IgnoredTest": "IT",
    "Lazy Test": "LT",
    "Magic Number Test": "MNT",
    "Mystery Guest": "MG",
    "Print Statement": "RP",
    "Redundant Assertion": "RA",
    "Resource Optimism": "RO",
    "Sensitive Equality": "SE",
    "Sleepy Test": "ST",
    "Unknown Test": "UT",
    "Verbose Test": "VT",
    "Dependent Test": "DpT",
}
# These need the class under test and stay empty without it.
NEEDS_PRODUCTION = ("EA", "LT")

TEST_ANNOTATIONS = {"Test", "ParameterizedTest", "RepeatedTest", "TestFactory", "TestTemplate"}
JUNIT4_NAMES = dict.fromkeys(TEST_ANNOTATIONS, "Test") | {
    "Disabled": "Ignore",
    "BeforeEach": "Before",
}
ACCESS_MODIFIERS = {"public", "protected", "private"}

# The detector's own command line stops at the first file it cannot parse. This
# calls the same classes and reports each file on its own line.
RUNNER_JAVA = r"""
import com.github.javaparser.JavaParser;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import testsmell.*;
import thresholds.DefaultThresholds;

public class SmellRunner {
    public static void main(String[] args) throws Exception {
        // v2.2 tests "magic numbers >= threshold" with a default of 0, which flags every
        // method. A threshold of 1 gives the intended rule, as upstream has since done.
        TestSmellDetector detector = new TestSmellDetector(new DefaultThresholds() {
            @Override
            public int getMagicNumberTest() {
                return 1;
            }
        });
        List<String> names = detector.getTestSmellNames();
        try (PrintWriter out = new PrintWriter(args[1], "UTF-8")) {
            for (String line : Files.readAllLines(Paths.get(args[0]), StandardCharsets.UTF_8)) {
                String[] paths = line.split("\t", -1);
                out.println(measure(detector, names, paths[0], paths[1]));
            }
        }
    }

    static String measure(TestSmellDetector detector, List<String> names, String test,
            String production) {
        try (InputStream in = new FileInputStream(test)) {
            JavaParser.parse(in);
        } catch (Throwable error) {
            return "error\t" + describe(error);
        }
        String productionError = "";
        TestFile result;
        try {
            try {
                result = detector.detectSmells(new TestFile("app", test, production));
            } catch (Throwable error) {
                if (production.isEmpty()) {
                    throw error;
                }
                productionError = describe(error);
                result = detector.detectSmells(new TestFile("app", test, ""));
            }
        } catch (Throwable error) {
            return "error\t" + describe(error);
        }
        List<AbstractSmell> smells = result.getTestSmells();
        // Assertion Roulette holds one element per method that the detector sees as a test.
        StringBuilder row = new StringBuilder("ok\t" + smells.get(0).getSmellyElements().size());
        row.append('\t').append(productionError);
        for (int i = 0; i < names.size(); i++) {
            AbstractSmell smell = smells.get(i);
            row.append('\t').append(names.get(i)).append('=');
            if (smell != null) {
                row.append(smell.getNumberOfSmellyTests());
            }
        }
        return row.toString();
    }

    static String describe(Throwable error) {
        String text = error.getClass().getSimpleName() + ": " + error.getMessage();
        text = text.replaceAll("\\s+", " ");
        return text.length() > 200 ? text.substring(0, 200) : text;
    }
}
"""


def adapt(source: str) -> tuple[str, int]:
    """Rewrite JUnit 5 syntax for the detector and count the tests JUnit would run.

    Annotations get their JUnit 4 names, and package-private test and setup methods
    become public. Every line keeps its number.
    """
    code = source.encode("utf-8")
    edits: list[tuple[int, int, bytes]] = []
    tests = 0
    pending = [JavaParser().parser.parse(code).root_node]
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        if node.type != "modifiers":
            continue
        annotations = [child for child in node.children if child.type.endswith("annotation")]
        names = [
            child.child_by_field_name("name").text.decode().rsplit(".", 1)[-1]
            for child in annotations
        ]
        for annotation, name in zip(annotations, names, strict=True):
            if name in JUNIT4_NAMES:
                newlines = annotation.text.count(b"\n")
                replacement = f"@{JUNIT4_NAMES[name]}".encode() + b"\n" * newlines
                edits.append((annotation.start_byte, annotation.end_byte, replacement))
        is_test = bool(TEST_ANNOTATIONS.intersection(names))
        if node.parent.type != "method_declaration" or not (is_test or "BeforeEach" in names):
            continue
        access = ACCESS_MODIFIERS.intersection(child.type for child in node.children)
        if is_test and "Disabled" not in names and "private" not in access:
            tests += 1
        if not access:
            end = annotations[-1].end_byte
            edits.append((end, end, b" public"))
    # Applied from the end so that earlier positions stay valid. At one position
    # the replacement must come before the insertion.
    for start, end, replacement in sorted(edits, key=lambda edit: edit[:2], reverse=True):
        code = code[:start] + replacement + code[end:]
    return code.decode("utf-8"), tests


def index_sources(project_dir: Path) -> dict[str, list[Path]]:
    """Map each class name to the production files that declare it."""
    index: dict[str, list[Path]] = {}
    for path in sorted(project_dir.rglob("*.java")):
        if "src/main/" in path.relative_to(project_dir).as_posix():
            index.setdefault(path.stem, []).append(path)
    return index


def find_production(test: Path, source: str, index: dict[str, list[Path]]) -> Path | None:
    """Return the class under test, or ``None`` when the name does not settle it."""
    candidates = index.get(test.stem.removesuffix("Test"), [])
    if len(candidates) > 1:
        package = re.search(r"^\s*package\s+([\w.]+)\s*;", source, re.MULTILINE)
        folder = package[1].replace(".", "/") if package else None
        candidates = [p for p in candidates if folder and p.parent.as_posix().endswith(folder)]
    return candidates[0] if len(candidates) == 1 else None


def fetch_detector(folder: Path) -> Path:
    """Download the pinned jar once and refuse any other content."""
    jar = folder / "TestSmellDetector.jar"
    if not jar.exists():
        folder.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(JAR_URL, jar)
    digest = hashlib.sha256(jar.read_bytes()).hexdigest()
    if digest != JAR_SHA256:
        jar.unlink()
        raise RuntimeError(f"{jar.name} has checksum {digest}, expected {JAR_SHA256}")
    return jar


def fetch_sources(project: str, sources: Path) -> Path:
    """Return the project at its pinned commit. An existing clone is only read."""
    repository, commit = PROJECTS[project]
    folder = sources / project
    if not (folder / ".git").exists():
        folder.mkdir(parents=True, exist_ok=True)
        _run(["git", "init", "-q"], folder)
        url = f"https://github.com/{repository}.git"
        _run(["git", "fetch", "-q", "--depth", "1", url, commit], folder)
        _run(["git", "checkout", "-q", commit], folder)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=folder, check=True, capture_output=True, text=True
    ).stdout.strip()
    if head != commit:
        raise RuntimeError(f"{folder} is at {head}, expected {commit}")
    return folder


def run_detector(jar: Path, files: list[tuple[Path, Path | None]], workdir: Path) -> list[dict]:
    """Run the detector on (test, production) pairs in one JVM, keeping their order."""
    runner = workdir / "runner"
    runner.mkdir(parents=True, exist_ok=True)
    (runner / "SmellRunner.java").write_text(RUNNER_JAVA, encoding="utf-8")
    _run(["javac", "-nowarn", "-cp", str(jar), "-d", ".", "SmellRunner.java"], runner)
    listing = runner / "input.tsv"
    listing.write_text(
        "".join(f"{test}\t{production or ''}\n" for test, production in files), encoding="utf-8"
    )
    output = runner / "output.tsv"
    classpath = os.pathsep.join([str(runner), str(jar)])
    subprocess.run(
        ["java", "-cp", classpath, "SmellRunner", str(listing), str(output)],
        check=True,
        stdout=subprocess.DEVNULL,  # The detector prints every object type it visits.
        timeout=DETECTOR_TIMEOUT,
    )
    results = []
    for line in output.read_text(encoding="utf-8").splitlines():
        status, *fields = line.split("\t")
        if status == "error":
            results.append({"error": fields[0]})
            continue
        detected, production_error, *counts = fields
        results.append(
            {
                "detected_tests": int(detected),
                "production_error": production_error,
                "counts": dict(count.split("=", 1) for count in counts),
            }
        )
    return results


def compile_statuses() -> dict[str, str]:
    """Read which saved tests compile, from the compile-rate measurement."""
    with COMPILE_RESULTS.open(encoding="utf-8") as handle:
        return {row["test"]: row["status"] for row in csv.DictReader(handle)}


def summarize(rows: list[dict], projects: list[str]) -> list[dict]:
    """Average each smell per file, for compiling files and for all saved files."""
    summary = []
    for project in [*projects, "TOTAL"]:
        saved = [row for row in rows if project in ("TOTAL", row["project"])]
        compiled = [row for row in saved if row["compile_status"] == "ok"]
        for scope, selected in (("compiled", compiled), ("all", saved)):
            summary.append({"project": project, "scope": scope, **_averages(selected)})
    return summary


def _averages(rows: list[dict]) -> dict:
    measured = [row for row in rows if row["status"] == "measured"]
    result = {
        "saved": len(rows),
        "measured": len(measured),
        "unparsed": sum(row["status"] == "unparsed" for row in rows),
        "no_tests": sum(row["status"] == "no_tests" for row in rows),
        "files_EA_LT": sum(row[NEEDS_PRODUCTION[0]] != "" for row in measured),
    }
    for column in SMELLS.values():
        values = [int(row[column]) for row in measured if row[column] != ""]
        result[column] = round(sum(values) / len(values), 2) if values else ""
    return result


def _row(about: dict, outcome: dict) -> dict:
    """Describe one file. Counts stay empty unless the detector really measured it."""
    detected = outcome.get("detected_tests", "")
    if "error" in outcome:
        status, reason = "unparsed", outcome["error"]
    elif detected == 0:
        status, reason = "no_tests", "the detector found no test method"
    else:
        status, reason = "measured", outcome.get("production_error", "")
    counts = outcome.get("counts", {}) if status == "measured" else {}
    return {
        "project": about["project"],
        "test": about["test"],
        "status": status,
        "compile_status": about["compile_status"],
        "production": about["production"],
        "junit_tests": about["junit_tests"],
        "detected_tests": detected,
        **{column: counts.get(name, "") for name, column in SMELLS.items()},
        "reason": reason,
    }


def listed_tests(listing: Path, sources: Path) -> dict[str, list[tuple[Path, str, str]]]:
    """Read ``(file, name, compile status)`` by project from a list of project tests."""
    tests: dict[str, list[tuple[Path, str, str]]] = {}
    with listing.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            broken = row["problem"].startswith("does_not_compile")
            found = (sources / row["project"] / row["test"], row["test"], "" if broken else "ok")
            tests.setdefault(row["project"], []).append(found)
    return tests


def measure(
    workdir: Path, sources: Path, as_saved: bool, listing: Path | None = None
) -> list[dict]:
    """Prepare every test and run the detector once over all of them."""
    jar = fetch_detector(workdir / "tool")
    listed = listed_tests(listing, sources) if listing else None
    statuses = {} if listing else compile_statuses()
    files, described = [], []
    for project in PROJECTS:
        index = index_sources(fetch_sources(project, sources))
        if listed is None:
            names = [
                (test, test.relative_to(REPO_ROOT).as_posix()) for test in saved_tests(project)
            ]
            tests = [(test, name, statuses[name]) for test, name in names]
        else:
            tests = listed.get(project, [])
        for test, name, compile_status in tests:
            source = test.read_text(encoding="utf-8", errors="replace")
            adapted, junit_tests = adapt(source)
            copy = workdir / "input" / project / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_text(source if as_saved else adapted, encoding="utf-8")
            production = find_production(test, source, index)
            files.append((copy, production))
            described.append(
                {
                    "project": project,
                    "test": name,
                    "compile_status": compile_status,
                    "production": production.relative_to(sources).as_posix() if production else "",
                    "junit_tests": junit_tests,
                }
            )
    print(f"Running the detector on {len(files)} files...", flush=True)
    outcomes = run_detector(jar, files, workdir)
    return [_row(about, outcome) for about, outcome in zip(described, outcomes, strict=True)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True, help="Folder for jar and copies.")
    parser.add_argument("--sources", type=Path, help="Project clones (default: <workdir>/src).")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR, help="Folder for the CSV files.")
    parser.add_argument("--as-saved", action="store_true", help="Do not adapt JUnit 5 syntax.")
    parser.add_argument("--tests", type=Path, help="CSV list of project tests to read instead.")
    args = parser.parse_args(argv)

    workdir = args.workdir.resolve()
    sources = (args.sources or workdir / "src").resolve()
    rows = measure(workdir, sources, args.as_saved, args.tests)
    summary = summarize(rows, list(PROJECTS))
    write_csv(args.output / "per-test.csv", rows)
    write_csv(args.output / "summary.csv", summary)
    unparsed = [
        {key: row[key] for key in ("project", "test", "status", "reason")}
        for row in rows
        if row["status"] != "measured"
    ]
    if unparsed:
        write_csv(args.output / "unparsed.csv", unparsed)
    else:
        (args.output / "unparsed.csv").unlink(missing_ok=True)
    print(json.dumps(summary[-1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
