"""Measure how many saved generated tests really compile.

``generation_ok`` in ``results/nvidia/*/summary.json`` only means that the LLM
returned a file. This script compiles every saved ``*Test.java`` against the
project it was generated for. It makes no LLM calls.

Each project is fetched at its original upstream commit and built with Maven.
Each test is then compiled alone with ``javac``, so one broken test cannot
affect another.

Usage:
    python scripts/measure_compile_rate.py --workdir /tmp/compile-rate

If a project fails or a test cannot be measured, the rest still runs. The results
then stay in ``<workdir>/partial``, the published files are not changed, and the
exit code is 1.

Requires git, Maven and a JDK (17 was used for the published numbers).
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import os
import re
import shutil
import signal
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
# Limits in seconds, so a stalled download or compiler cannot block the run.
BUILD_TIMEOUT = 900
JAVAC_TIMEOUT = 120
NOT_MEASURED = "not_measured"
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
    """Compile one test alone and describe the outcome.

    A timeout or a compiler crash says nothing about the test, so it is reported
    as ``not_measured`` instead of as a compile failure.
    """
    with tempfile.TemporaryDirectory(prefix="compile_rate_") as out:
        command = ["javac", "-J-XX:TieredStopAtLevel=1", "-XDrawDiagnostics", "-proc:none"]
        command += ["-nowarn", "-encoding", "UTF-8", "-Xmaxerrs", "1000", "-d", out]
        command += ["-cp", classpath or out, str(test_file)]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=JAVAC_TIMEOUT)
        except subprocess.TimeoutExpired:
            return {"status": NOT_MEASURED, "errors": 0, "first_error": "timeout"}
    diagnostics = result.stderr + result.stdout
    status = classify(diagnostics)
    if (result.returncode == 0) != (status == "ok"):
        reason = f"javac exit code {result.returncode}"
        return {"status": NOT_MEASURED, "errors": 0, "first_error": reason}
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


def _percent(part: int, whole: int) -> float:
    return round(100 * part / whole, 1) if whole else 0.0


def _summary_row(project: str, attempts: int, counts: Counter) -> dict:
    return {
        "project": project,
        "attempts": attempts,
        "saved": counts.total(),
        "syntax_valid": counts["ok"] + counts["semantic"],
        "compiled": counts["ok"],
        "not_measured": counts[NOT_MEASURED],
        "compiled_pct_of_attempts": _percent(counts["ok"], attempts),
        "compiled_pct_of_saved": _percent(counts["ok"], counts.total()),
    }


def _run(command: list[str], cwd: Path, timeout: int = BUILD_TIMEOUT) -> None:
    """Run a command and stop it, with its child processes, after ``timeout`` seconds."""
    process = subprocess.Popen(
        command,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    problem = "failed"
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(process)
        output, _ = process.communicate()
        problem = f"timed out after {timeout} seconds"
    except BaseException:
        _kill_group(process)
        raise
    if process.returncode != 0:
        raise RuntimeError(f"{' '.join(command)} {problem} in {cwd}:\n{output[-2000:]}")


def _kill_group(process: subprocess.Popen) -> None:
    """Kill the command and its children, which could otherwise keep the pipe open."""
    if hasattr(os, "killpg"):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    else:
        process.kill()


def _maven(workdir: Path) -> list[str]:
    skips = ["rat.skip", "checkstyle.skip", "enforcer.skip", "forbiddenapis.skip"]
    skips.append("animal.sniffer.skip")
    # On Windows Maven is mvn.cmd, which is only found by its full path.
    return [shutil.which("mvn") or "mvn", "-q", "-B", f"-Dmaven.repo.local={workdir / 'm2'}"] + [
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
    present = subprocess.run(
        ["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=source, capture_output=True
    )
    if present.returncode != 0:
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


def measure_project(project: str, workdir: Path, libraries: str, jobs: int) -> list[dict]:
    """Build one project and compile each of its saved tests."""
    classpath = os.pathsep.join([prepare_project(project, workdir), libraries])
    tests = saved_tests(project)
    with ThreadPoolExecutor(jobs) as pool:
        outcomes = pool.map(compile_test, tests, [classpath] * len(tests))
        return [
            {"project": project, "test": test.relative_to(REPO_ROOT).as_posix(), **outcome}
            for test, outcome in zip(tests, outcomes, strict=True)
        ]


def write_results(folder: Path, rows: list[dict], projects: list[str]) -> dict:
    """Write both CSV files and return the total row."""
    summary = summarize(rows, {project: attempts_for(project) for project in projects})
    write_csv(folder / "per-test.csv", rows)
    write_csv(folder / "summary.csv", summary)
    return summary[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True, help="Folder for clones and builds.")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR, help="Folder for the CSV files.")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = parser.parse_args(argv)

    workdir = args.workdir.resolve()
    partial = workdir / "partial"
    libraries = test_libraries_classpath(workdir)
    rows: list[dict] = []
    done: list[str] = []
    for project in PROJECTS:
        print(f"{project}: building and compiling...", flush=True)
        try:
            measured = measure_project(project, workdir, libraries, args.jobs)
        except (OSError, RuntimeError) as error:
            print(f"{project}: skipped. {error}", file=sys.stderr, flush=True)
            continue
        rows += measured
        done.append(project)
        # Saved after each project, so an interrupted run keeps what it measured.
        write_results(partial, rows, done)
        print(f"{project}: {dict(Counter(row['status'] for row in measured))}", flush=True)

    if len(done) < len(PROJECTS) or any(row["status"] == NOT_MEASURED for row in rows):
        where = f"Results so far: {partial}" if done else "Nothing was measured."
        print(f"Incomplete run. {where}", file=sys.stderr)
        return 1
    print(json.dumps(write_results(args.output, rows, done)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
