"""Measure how many saved generated tests really compile.

``generation_ok`` in ``results/nvidia/*/summary.json`` only means that the LLM
returned a file. This script compiles every saved ``*Test.java`` against the
project it was generated for. It makes no LLM calls.

Each project is fetched at its original upstream commit and built with Maven.
Each test is then compiled alone with ``javac``, so one broken test cannot
affect another.

Usage:
    python scripts/measure_compile_rate.py --workdir /tmp/compile-rate

Requires git, Maven and a JDK (17 was used for the published numbers).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = REPO_ROOT / "results" / "nvidia"
OUTPUT_DIR = REPO_ROOT / "docs" / "benchmarks" / "compile-rate"

# Upstream commits recorded when the dataset was added (commit 7a6350c). Later
# submodule pointers for some projects are local commits that no remote has.
PROJECTS = {
    "commons-cli": ("apache/commons-cli", "e81a871025cd2dd5bc1d3b473c3c495533e7b8f4"),
    "commons-collections4": (
        "apache/commons-collections",
        "7f7fb0244abc940a2e9dd28b67508c0483a58c3e",
    ),
    "ice4j": ("jitsi/ice4j", "13e24866f113f356a8d8478e7e014232ae3ea90b"),
    "jsoup": ("jhy/jsoup", "e1b0df5fec53710214cd700de38d82e1ca92bd79"),
    "morel": ("hydromatic/morel", "aeb6ad91168977b996bedf505e61c74bd99b87ea"),
    "rtree": ("davidmoten/rtree", "7b08d80d632782aa3e40454005f6ea01469d140e"),
}
TEST_LIBRARIES = [
    "org.junit.jupiter:junit-jupiter:5.10.2",
    "org.mockito:mockito-junit-jupiter:5.11.0",
]
# A second copy of the commons-cli Util test, left by a manual re-run.
IGNORED_RUNS = {"run_missing_util"}

# javac reports parse errors first and stops, so these keys identify files that
# are not valid Java at all.
SYNTAX_ERRORS = re.compile(
    r"compiler\.err\.(expected\d?|illegal\.(char|start\.of\.\w+(\.\w+)*|text\.block\.open"
    r"|esc\.char)|premature\.eof|not\.stmt|unclosed\.\w+(\.\w+)*|orphaned|else\.without\.if"
    r"|catch\.without\.try|try\.without\.\S+|invalid\.meth\.decl\S*|class\.method\.or\.field\.expected"
    r"|variable\.not\.allowed|malformed\.fp\.lit|int\.number\.too\.large)\b"
)
ERROR_KEY = re.compile(r"compiler\.err\.[\w.]+")


def classify(raw_diagnostics: str) -> str:
    """Return ``ok``, ``syntax`` or ``semantic`` for ``javac -XDrawDiagnostics`` output."""
    if not ERROR_KEY.search(raw_diagnostics):
        return "ok"
    return "syntax" if SYNTAX_ERRORS.search(raw_diagnostics) else "semantic"


def compile_test(test_file: Path, classpath: str) -> dict:
    """Compile one test alone and describe the outcome."""
    with tempfile.TemporaryDirectory(prefix="compile_rate_") as out:
        command = ["javac", "-J-XX:TieredStopAtLevel=1", "-XDrawDiagnostics", "-proc:none"]
        command += ["-nowarn", "-encoding", "UTF-8", "-Xmaxerrs", "1000", "-d", out]
        command += ["-cp", classpath or out, str(test_file)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    diagnostics = result.stderr + result.stdout
    status = classify(diagnostics)
    if (result.returncode == 0) != (status == "ok"):
        raise RuntimeError(f"Unexpected javac outcome for {test_file}:\n{diagnostics[:2000]}")
    keys = [key.rstrip(".") for key in ERROR_KEY.findall(diagnostics)]
    return {"status": status, "errors": len(keys), "first_error": keys[0] if keys else ""}


def summarize(rows: list[dict], attempts: dict[str, int]) -> list[dict]:
    """Aggregate per-test rows by project. ``attempts`` includes runs with no saved file."""
    summary = []
    for project in attempts:
        counts = Counter(row["status"] for row in rows if row["project"] == project)
        summary.append(_summary_row(project, attempts[project], counts))
    totals = Counter(row["status"] for row in rows)
    summary.append(_summary_row("TOTAL", sum(attempts.values()), totals))
    return summary


def _summary_row(project: str, attempts: int, counts: Counter) -> dict:
    return {
        "project": project,
        "attempts": attempts,
        "saved": counts.total(),
        "syntax_valid": counts["ok"] + counts["semantic"],
        "compiled": counts["ok"],
        "compiled_pct_of_attempts": round(100 * counts["ok"] / attempts, 1) if attempts else 0.0,
    }


def _run(command: list[str], cwd: Path) -> None:
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        output = (result.stdout + result.stderr)[-2000:]
        raise RuntimeError(f"{' '.join(command)} failed in {cwd}:\n{output}")


def _maven(workdir: Path) -> list[str]:
    skips = ["rat.skip", "checkstyle.skip", "enforcer.skip", "forbiddenapis.skip"]
    skips.append("animal.sniffer.skip")
    return ["mvn", "-q", "-B", f"-Dmaven.repo.local={workdir / 'm2'}"] + [
        f"-D{name}=true" for name in skips
    ]


def test_libraries_classpath(workdir: Path) -> str:
    """Resolve JUnit and Mockito once and return their classpath."""
    target = workdir / "test-libraries"
    target.mkdir(parents=True, exist_ok=True)
    dependencies = "".join(
        "<dependency><groupId>{}</groupId><artifactId>{}</artifactId>"
        "<version>{}</version></dependency>".format(*library.split(":"))
        for library in TEST_LIBRARIES
    )
    (target / "pom.xml").write_text(
        "<project><modelVersion>4.0.0</modelVersion><groupId>local</groupId>"
        "<artifactId>test-libraries</artifactId><version>1</version>"
        f"<dependencies>{dependencies}</dependencies></project>",
        encoding="utf-8",
    )
    return _build_classpath(target, workdir)


def _build_classpath(project_dir: Path, workdir: Path, *goals: str) -> str:
    output = project_dir / "compile-rate.classpath"
    _run(
        [
            *_maven(workdir),
            *goals,
            "dependency:build-classpath",
            f"-Dmdep.outputFile={output}",
            "-Dmdep.includeScope=compile",
        ],
        project_dir,
    )
    return output.read_text(encoding="utf-8").strip()


def prepare_project(project: str, workdir: Path) -> str:
    """Fetch and build a project at its pinned commit. Return its compile classpath."""
    repository, commit = PROJECTS[project]
    source = workdir / "src" / project
    if not (source / ".git").exists():
        source.mkdir(parents=True, exist_ok=True)
        _run(["git", "init", "-q"], source)
    url = f"https://github.com/{repository}.git"
    _run(["git", "fetch", "-q", "--depth", "1", url, commit], source)
    _run(["git", "checkout", "-q", "--force", commit], source)
    dependencies = _build_classpath(source, workdir, "compile")
    return os.pathsep.join(filter(None, [str(source / "target" / "classes"), dependencies]))


def saved_tests(project: str) -> list[Path]:
    """List the generated tests saved for a project, one per run."""
    return sorted(
        path
        for path in (RESULTS_DIR / project).glob("run_*/*Test.java")
        if path.parent.name not in IGNORED_RUNS
    )


def attempts_for(project: str) -> int:
    """Read how many generations were attempted, including those that saved nothing."""
    summary = json.loads((RESULTS_DIR / project / "summary.json").read_text(encoding="utf-8"))
    return int(summary.get("statistics", summary)["total_runs"])


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True, help="Folder for clones and builds.")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR, help="Folder for the CSV files.")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = parser.parse_args()

    workdir = args.workdir.resolve()
    libraries = test_libraries_classpath(workdir)
    rows: list[dict] = []
    for project in PROJECTS:
        classpath = os.pathsep.join([prepare_project(project, workdir), libraries])
        tests = saved_tests(project)
        with ThreadPoolExecutor(args.jobs) as pool:
            outcomes = list(pool.map(compile_test, tests, [classpath] * len(tests)))
        for test, outcome in zip(tests, outcomes, strict=True):
            path = test.relative_to(REPO_ROOT).as_posix()
            rows.append({"project": project, "test": path, **outcome})
        print(f"{project}: {dict(Counter(outcome['status'] for outcome in outcomes))}")

    summary = summarize(rows, {project: attempts_for(project) for project in PROJECTS})
    write_csv(args.output / "per-test.csv", rows)
    write_csv(args.output / "summary.csv", summary)
    print(json.dumps(summary[-1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
