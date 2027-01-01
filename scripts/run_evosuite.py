"""Run EvoSuite as a baseline and measure its tests.

EvoSuite 1.2.0 generates tests for one class at a time. Each suite is then compiled
and run alone, and measured with JaCoCo and PIT (on that class only), the tools of
scripts/measure_effectiveness.py. Test smells come from the detector of
scripts/measure_test_smells.py. It makes no LLM calls.

Usage (from the repository root):
    python scripts/run_evosuite.py --workdir /tmp/evosuite-baseline \
        --humaneval datasets/humaneval-java --seeds 1 2 3
    python scripts/run_evosuite.py --workdir /tmp/evosuite-baseline \
        --classes docs/benchmarks/evosuite/real-classes.csv \
        --sources /tmp/compile-rate/src --seeds 1

The jars and a portable JDK 11 are downloaded into <workdir> and checked against a
SHA-256. Nothing is installed. A run can be stopped and started again: finished
(class, seed, budget) runs are kept. A run that hits a timeout is repeated alone.

If a run is missing, the results stay in ``<workdir>/partial`` and the exit code is 1.
Requires git and a JDK on PATH (17 was used) for the smell detector.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS.parent)]

import measure_test_smells as smells
from measure_compile_rate import write_csv
from measure_effectiveness import fetch_tools, first_failure, mutation_score, parse_summary

from postproc.coverage import _class_elements, _extract_counter, parse_coverage

OUTPUT_DIR = SCRIPTS.parent / "docs" / "benchmarks" / "evosuite"
CENTRAL = "https://repo1.maven.org/maven2/"
RELEASE = "https://github.com/EvoSuite/evosuite/releases/download/v1.2.0/"
JDK_URL = (
    "https://github.com/adoptium/temurin11-binaries/releases/download/jdk-11.0.33.1%2B1/"
    "OpenJDK11U-jdk_x64_windows_hotspot_11.0.33.1_1.zip"
)
# name -> (path under the work folder, URL, SHA-256). Adoptium publishes the JDK
# digest and Maven Central a SHA-1 for the JUnit jars. GitHub publishes none for the
# EvoSuite 1.2.0 jars, so those two were computed from the first download.
DOWNLOADS = {
    "evosuite": (
        "evosuite/evosuite-1.2.0.jar",
        RELEASE + "evosuite-1.2.0.jar",
        "0bc0062fdec70c35089ad736c9b88ccf87308c2f0aaaafe43176f3c4a89ddeba",
    ),
    "runtime": (
        "evosuite/evosuite-standalone-runtime-1.2.0.jar",
        RELEASE + "evosuite-standalone-runtime-1.2.0.jar",
        "cc856a6d02b391367d2a4516346c699c67e4b4a370203471df1f3d78b46b74dc",
    ),
    "junit4": (
        "junit/junit-4.13.2.jar",
        CENTRAL + "junit/junit/4.13.2/junit-4.13.2.jar",
        "8e495b634469d64fb8acfa3495a065cbacc8a0fff55ce1e31007be4c16dc57d3",
    ),
    "hamcrest": (
        "junit/hamcrest-core-1.3.jar",
        CENTRAL + "org/hamcrest/hamcrest-core/1.3/hamcrest-core-1.3.jar",
        "66fdef91e9739348df7a096aa384a5685f4e875584cce89386a7a47251c4d8e9",
    ),
    "jdk": (
        "jdk11/jdk.zip",
        JDK_URL,
        "e4018284a707cbf7b76ac0daaaa8cfad256fb3282a4b0c1d8b2da2e8f3d14fcb",
    ),
}
JAVA_MAJOR = 55  # Class file version of Java 11.
BUDGET = 150  # MUTGEN's budget per class, in seconds.
MAX_JOBS = 6
# Limits in seconds. They only stop a stalled process.
GENERATION_MARGIN = 600  # On top of the search budget.
RUN_TIMEOUT = 300
MUTATION_TIMEOUT = 900
# Windows exit codes of a process that a shutdown, logoff or Ctrl+C stopped.
STOPPED = {0x40010004, 0xC000013A, 0xC0000142, 0xC000026B}
JAVA_OPTIONS = ["-Djdk.attach.allowAttachSelf=true", "-Djava.awt.headless=true"]

COLUMNS = [
    "dataset",
    "project",
    "id",
    "class",
    "seed",
    "budget",
    "processed",
    "compiled",
    "tests",
    "passed",
    "lines_total",
    "branches_total",
    "methods_total",
    "line_pct",
    "branch_pct",
    "method_pct",
    "mutants",
    "killed",
    "mutation_pct",
    "generation_seconds",
    "first_failure",
    "problem",
]
COVERAGE = ("line_pct", "branch_pct", "method_pct")


@dataclass(frozen=True)
class Subject:
    dataset: str
    project: str
    id: str
    class_name: str
    source: Path
    classes: Path
    libraries: tuple[str, ...]


def humaneval_subjects(folder: Path) -> list[Subject]:
    """The classes of MUTGEN's index, as prepared by prepare_humaneval_java.py."""
    with (folder / "subjects.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [
        Subject(
            "humaneval",
            "humaneval-java",
            row["id"],
            row["class_name"],
            (folder / row["source_file"]).resolve(),
            (folder / row["classes_dir"]).resolve(),
            (),
        )
        for row in rows
        if row["in_paper_index"] == "yes" and row["build"] == "ok"
    ]


def project_subjects(listing: Path, sources: Path) -> list[Subject]:
    """Classes of the projects built by measure_compile_rate.py, which are only read."""
    with listing.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    subjects = []
    for row in rows:
        project = (sources / row["project"]).resolve()
        classpath = (project / "compile-rate.classpath").read_text(encoding="utf-8").strip()
        relative = row["java_file"].removeprefix("src/main/java/").removesuffix(".java")
        subjects.append(
            Subject(
                "real",
                row["project"],
                relative.rsplit("/", 1)[-1],
                relative.replace("/", "."),
                project / row["java_file"],
                project / "target" / "classes",
                tuple(filter(None, classpath.split(os.pathsep))),
            )
        )
    return subjects


def _too_new(archive: zipfile.ZipFile, name: str) -> bool:
    if not name.endswith(".class"):
        return False
    with archive.open(name) as entry:
        return int.from_bytes(entry.read(8)[6:8], "big") > JAVA_MAJOR


def readable_libraries(libraries: tuple[str, ...], folder: Path) -> tuple[str, ...]:
    """Replace each jar that holds classes newer than Java 11 with a copy without them.

    EvoSuite reads every class of the classpath and stops at one it cannot parse.
    Java 11 cannot load those classes either.
    """
    result = []
    for library in libraries:
        if not library.endswith(".jar"):
            result.append(library)
            continue
        with zipfile.ZipFile(library) as archive:
            too_new = {name for name in archive.namelist() if _too_new(archive, name)}
            if not too_new:
                result.append(library)
                continue
            folder.mkdir(parents=True, exist_ok=True)
            copy = folder / Path(library).name
            with zipfile.ZipFile(copy, "w") as target:
                for info in archive.infolist():
                    if info.filename not in too_new:
                        target.writestr(info, archive.read(info))
        result.append(str(copy))
    return tuple(result)


def verify(path: Path, sha256: str) -> None:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != sha256:
        raise RuntimeError(f"{path} has checksum {digest}, expected {sha256}")


def fetch(workdir: Path) -> dict[str, Path]:
    """Download what is missing, check every file, and unpack the JDK."""
    tools = {}
    for name, (location, url, sha256) in DOWNLOADS.items():
        path = workdir / location
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(url, path)
        verify(path, sha256)
        tools[name] = path
    folder = tools["jdk"].parent
    if not list(folder.glob("*/bin")):
        with zipfile.ZipFile(tools["jdk"]) as archive:
            archive.extractall(folder)
    tools["java_home"] = next(folder.glob("*/bin")).parent
    tools.update(fetch_tools(workdir / "tools"))
    return tools


def run_tree(command: list[str], cwd: Path, log: Path, timeout: int, env=None) -> int:
    """Run a command into a log file. On timeout stop it and every process it started."""
    with log.open("w", encoding="utf-8", errors="replace") as handle:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            code = process.wait(timeout)
        except BaseException:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True
                )
            else:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise
    if code in STOPPED:
        # What it left behind says nothing about the class, so nothing is saved.
        raise RuntimeError(f"{command[0]} was stopped from outside (exit code {code:#x})")
    return code


def generate_command(java: Path, jar: Path, subject: Subject, seed: int, budget: int) -> list[str]:
    """EvoSuite's defaults (DynaMOSA), except for the seed and the time budget.

    ``use_separate_classloader`` only changes an annotation in the written test.
    With the default (true) JaCoCo cannot see the class and reports 0.
    ``new_statistics`` only reports progress to the master process, which aborted
    the whole run on some project classes.
    """
    classpath = os.pathsep.join([str(subject.classes), *subject.libraries])
    return [
        str(java),
        "-jar",
        str(jar),
        "-class",
        subject.class_name,
        "-projectCP",
        classpath,
        "-seed",
        str(seed),
        f"-Dsearch_budget={budget}",
        "-Duse_separate_classloader=false",
        "-Dnew_statistics=false",
        "-Dtest_dir=tests",
        "-Dreport_dir=report",
    ]


def failure_reason(log: str) -> str:
    """Say why EvoSuite wrote no test suite."""
    if re.search(r"test goals for \w+: 0\b", log):
        return "no_test_goals"
    found = re.search(r"Caused by: (.+)", log) or re.search(
        r"^((?:java|org)\.[\w.$]+(?:Error|Exception).*)$", log, re.M
    )
    if not found:
        found = re.search(r"\bERROR\s+\w+ - (.+)", log)
    return found[1].strip()[:200] if found else "no_test_suite"


def suite_problem(suite: Path) -> str:
    if not suite.exists():
        return "no_test_suite"
    if "notGeneratedAnyTest" in suite.read_text(encoding="utf-8", errors="replace"):
        return "no_tests_generated"
    return ""


def empty_suite_reason(log: str) -> str:
    """Say why the suite that EvoSuite wrote has no test."""
    if re.search(r"test goals for \w+: 0\b", log):
        return "no_test_goals"
    found = re.search(r"Issue in scaffolding of the test suite: (.+)", log)
    return f"scaffolding_failed: {found[1].strip()[:150]}" if found else "no_tests_generated"


def run_folder(workdir: Path, subject: Subject, seed: int, budget: int) -> Path:
    name = f"{subject.dataset}-b{budget}"
    return workdir / "runs" / name / f"seed-{seed}" / subject.project / subject.id


def suite_path(folder: Path, subject: Subject) -> Path:
    *package, name = subject.class_name.split(".")
    return folder.joinpath("tests", *package, f"{name}_ESTest.java")


def generate(subject: Subject, seed: int, budget: int, folder: Path, tools: dict) -> dict:
    """Run EvoSuite once. Return how long it took and why there is no suite, if so."""
    command = generate_command(
        tools["java_home"] / "bin" / "java", tools["evosuite"], subject, seed, budget
    )
    # EvoSuite starts its client JVM from JAVA_HOME.
    env = os.environ | {"JAVA_HOME": str(tools["java_home"])}
    log = folder / "evosuite.log"
    start = time.monotonic()
    try:
        run_tree(command, folder, log, budget + GENERATION_MARGIN, env)
    except subprocess.TimeoutExpired:
        return {"seconds": round(time.monotonic() - start), "problem": "generation_timeout"}
    problem = suite_problem(suite_path(folder, subject))
    if problem == "no_test_suite":
        problem = failure_reason(log.read_text(encoding="utf-8", errors="replace"))
    return {"seconds": round(time.monotonic() - start), "problem": problem}


def read_coverage(report: Path, class_name: str) -> dict:
    """Line, branch and method percentages of one class. Empty when it has none."""
    coverage = parse_coverage(report, class_name)
    root = ET.parse(report).getroot()
    method_pct = _extract_counter(_class_elements(root, class_name), "METHOD")[0]
    values = (coverage.line_pct, coverage.branch_pct, method_pct)
    return {
        key: "" if value is None else round(value, 1)
        for key, value in zip(COVERAGE, values, strict=True)
    }


def class_totals(report: Path, class_name: str) -> dict:
    scopes = _class_elements(ET.parse(report).getroot(), class_name)
    totals = {}
    for key, counter in (("lines", "LINE"), ("branches", "BRANCH"), ("methods", "METHOD")):
        _, missed, covered = _extract_counter(scopes, counter)
        totals[f"{key}_total"] = missed + covered
    return totals


def jacoco_report(subject: Subject, folder: Path, execution: Path | None, tools: dict) -> Path:
    """Write the JaCoCo XML for the class and its nested classes."""
    relative = Path(*subject.class_name.split("."))
    command = [str(tools["java_home"] / "bin" / "java"), "-jar", str(tools["jacococli"]), "report"]
    if execution and execution.exists():
        command.append(str(execution))
    for path in (subject.classes / relative.parent).glob(f"{relative.name}*.class"):
        if path.stem == relative.name or path.stem.startswith(f"{relative.name}$"):
            command += ["--classfiles", str(path)]
    xml = folder / ("jacoco.xml" if execution else "totals.xml")
    run_tree([*command, "--xml", str(xml)], folder, folder / "report.log", RUN_TIMEOUT)
    return xml


def evaluate(subject: Subject, folder: Path, tools: dict, record: dict) -> None:
    """Compile and run the suite, then measure coverage and mutation score."""
    java = str(tools["java_home"] / "bin" / "java")
    classpath = os.pathsep.join(
        [
            str(folder / "out"),
            str(subject.classes),
            *(str(tools[name]) for name in ("junit4", "hamcrest", "runtime")),
            *subject.libraries,
        ]
    )
    shutil.rmtree(folder / "out", ignore_errors=True)
    (folder / "out").mkdir()
    # Long classpaths go through the environment: Windows limits the command line.
    env = os.environ | {"CLASSPATH": classpath, "JAVA_HOME": str(tools["java_home"])}
    sources = [str(path) for path in (folder / "tests").rglob("*.java")]
    compiled = run_tree(
        [str(tools["java_home"] / "bin" / "javac"), "-nowarn", "-encoding", "UTF-8", "-d", "out"]
        + sources,
        folder,
        folder / "javac.log",
        RUN_TIMEOUT,
        env,
    )
    record["compiled"] = "yes" if compiled == 0 else "no"
    # A suite that does not compile or run covers and kills nothing.
    for key, total in zip(
        COVERAGE, ("lines_total", "branches_total", "methods_total"), strict=True
    ):
        record[key] = 0.0 if record[total] else ""
    record["mutation_pct"] = 0.0
    record["tests"] = record["passed"] = 0
    if compiled != 0:
        record["problem"] = "compile_failed"
        return

    test = f"{subject.class_name}_ESTest"
    execution = folder / "jacoco.exec"
    execution.unlink(missing_ok=True)
    agent = f"-javaagent:{tools['agent']}=destfile={execution},includes={subject.class_name}*"
    env["CLASSPATH"] = os.pathsep.join([str(tools["console"]), classpath])
    try:
        run_tree(
            [java, *JAVA_OPTIONS, agent, "org.junit.platform.console.ConsoleLauncher", "execute"]
            + ["--select-class", test, "--details", "summary", "--disable-banner"],
            folder,
            folder / "junit.log",
            RUN_TIMEOUT,
            env,
        )
    except subprocess.TimeoutExpired:
        record["problem"] = "run_timeout"
        return
    output = (folder / "junit.log").read_text(encoding="utf-8", errors="replace")
    if "tests found" not in output:
        record["problem"] = "no_junit_summary"
        return
    record["tests"], record["passed"] = parse_summary(output)
    record["first_failure"] = first_failure(output)
    record.update(
        read_coverage(jacoco_report(subject, folder, execution, tools), subject.class_name)
    )
    if record["passed"]:
        mutate(subject, test, folder, tools, env | {"CLASSPATH": classpath}, record)


def mutate(subject, test: str, folder: Path, tools: dict, env: dict, record: dict) -> None:
    """Run PIT on the class under test only."""
    pit = [str(tools[name]) for name in ("pitest", "pitest-entry", "pitest-cli")]
    pit += [str(tools[name]) for name in ("commons-text", "commons-lang3")]
    env = env | {"CLASSPATH": os.pathsep.join([*pit, env["CLASSPATH"]])}
    shutil.rmtree(folder / "pit", ignore_errors=True)
    target = subject.class_name
    try:
        run_tree(
            [str(tools["java_home"] / "bin" / "java")]
            + ["org.pitest.mutationtest.commandline.MutationCoverageReport"]
            + ["--reportDir", "pit", "--targetClasses", f"{target},{target}$*"]
            + ["--targetTests", test, "--sourceDirs", "tests", "--outputFormats", "XML"]
            + ["--timestampedReports=false", "--skipFailingTests=true", "--threads", "1"]
            + ["--jvmArgs", ",".join(JAVA_OPTIONS)],
            folder,
            folder / "pit.log",
            MUTATION_TIMEOUT,
            env,
        )
    except subprocess.TimeoutExpired:
        record["mutation_pct"] = ""
        record["problem"] = "mutation_timeout"
        return
    report = folder / "pit" / "mutations.xml"
    if report.exists():
        record["mutants"], record["killed"] = mutation_score(report)
        total = record["mutants"]
        record["mutation_pct"] = round(100 * record["killed"] / total, 1) if total else ""
    elif "No mutations found" in (folder / "pit.log").read_text(encoding="utf-8", errors="replace"):
        record["mutants"], record["killed"], record["mutation_pct"] = 0, 0, ""
    else:
        record["mutation_pct"] = ""
        record["problem"] = "no_mutation_report"


def _save(path: Path, value: dict) -> None:
    """Write a whole file or none, so that a stopped run never leaves half a result."""
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(value), encoding="utf-8")
    partial.replace(path)


def run_one(subject: Subject, seed: int, budget: int, workdir: Path, tools: dict) -> dict:
    """Generate and measure one class with one seed, keeping what is already done."""
    folder = run_folder(workdir, subject, seed, budget)
    saved = folder / "result.json"
    if saved.exists():
        return json.loads(saved.read_text(encoding="utf-8"))
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / "generation.json"
    if not marker.exists():
        shutil.rmtree(folder / "tests", ignore_errors=True)
        outcome = generate(subject, seed, budget, folder, tools)
        _save(marker, outcome)
    generation = json.loads(marker.read_text(encoding="utf-8"))

    problem = generation["problem"]
    if problem == "no_tests_generated":
        log = (folder / "evosuite.log").read_text(encoding="utf-8", errors="replace")
        problem = empty_suite_reason(log)
    record = dict.fromkeys(COLUMNS, "")
    record.update(
        {"dataset": subject.dataset, "project": subject.project, "id": subject.id},
        **{"class": subject.class_name, "seed": seed, "budget": budget},
        generation_seconds=generation["seconds"],
        problem=problem,
    )
    record.update(class_totals(jacoco_report(subject, folder, None, tools), subject.class_name))
    record["processed"] = "no" if generation["problem"] else "yes"
    if not generation["problem"]:
        evaluate(subject, folder, tools, record)
    _save(saved, record)
    return record


def run_all(jobs: list, budget: int, workdir: Path, tools: dict, jobs_at_once: int) -> list[dict]:
    """Run every (subject, seed), then repeat alone those that hit a timeout."""
    rows: list = [None] * len(jobs)
    start = time.monotonic()
    with ThreadPoolExecutor(jobs_at_once) as pool:
        futures = {
            pool.submit(run_one, subject, seed, budget, workdir, tools): index
            for index, (subject, seed) in enumerate(jobs)
        }
        for done, future in enumerate(as_completed(futures), 1):
            index = futures[future]
            subject, seed = jobs[index]
            try:
                rows[index] = future.result()
            except (
                OSError,
                RuntimeError,
                ValueError,
                subprocess.SubprocessError,
                ET.ParseError,
            ) as error:
                print(f"{subject.id} seed {seed}: not measured. {error}", file=sys.stderr)
                continue
            minutes = (time.monotonic() - start) / 60
            print(
                f"{done}/{len(jobs)} {minutes:.1f}min {subject.id} seed {seed} "
                f"{rows[index]['problem']}",
                flush=True,
            )
    for index, (subject, seed) in enumerate(jobs):
        if rows[index] and str(rows[index]["problem"]).endswith("_timeout"):
            print(f"{subject.id} seed {seed}: {rows[index]['problem']}, running alone", flush=True)
            shutil.rmtree(run_folder(workdir, subject, seed, budget), ignore_errors=True)
            rows[index] = run_one(subject, seed, budget, workdir, tools)
    return [row for row in rows if row]


def add_smells(rows: list[dict], subjects: list[Subject], workdir: Path, budget: int) -> None:
    """Count the smells of every generated suite in one detector run."""
    by_key = {(s.dataset, s.project, s.id): s for s in subjects}
    measured, files = [], []
    for row in rows:
        subject = by_key[row["dataset"], row["project"], row["id"]]
        row.update(dict.fromkeys(smells.SMELLS.values(), ""))
        if row["processed"] == "yes":
            folder = run_folder(workdir, subject, row["seed"], budget)
            measured.append(row)
            files.append((suite_path(folder, subject), subject.source))
    if not files:
        return
    jar = smells.fetch_detector(workdir / "smells")
    with tempfile.TemporaryDirectory(prefix="smells_", ignore_cleanup_errors=True) as temp:
        outcomes = smells.run_detector(jar, files, Path(temp))
    for row, outcome in zip(measured, outcomes, strict=True):
        if outcome.get("detected_tests"):
            for name, column in smells.SMELLS.items():
                row[column] = outcome["counts"].get(name, "")


def _pass_pct(row: dict):
    if row["processed"] != "yes":
        return ""
    return 100 * row["passed"] / row["tests"] if row["tests"] else 0.0


def _class_values(rows: list[dict], scope: str) -> dict:
    """Average one class over its seeds. In scope ``all`` a failed seed counts as 0."""
    values = {}
    for name in ("compiled", "pass", *COVERAGE, "mutation_pct", *smells.SMELLS.values()):
        found = []
        for row in rows:
            if row["processed"] == "yes":
                if name == "compiled":
                    value = 100.0 if row["compiled"] == "yes" else 0.0
                elif name == "pass":
                    value = _pass_pct(row)
                else:
                    value = row.get(name, "")
                if value != "":
                    found.append(float(value))
            elif scope == "all" and name not in smells.SMELLS.values():
                found.append(0.0)  # A missing file has no smells to count.
        values[name] = sum(found) / len(found) if found else None
    return values


def summarize(rows: list[dict]) -> list[dict]:
    """One row per dataset, seed and scope, plus the mean over seeds."""
    summary = []
    for dataset in dict.fromkeys(row["dataset"] for row in rows):
        chosen = [row for row in rows if row["dataset"] == dataset]
        seeds = sorted({row["seed"] for row in chosen})
        for seed in [*seeds, "mean"]:
            selected = [row for row in chosen if seed in ("mean", row["seed"])]
            classes: dict = {}
            for row in selected:
                classes.setdefault((row["project"], row["id"]), []).append(row)
            processed = sum(any(r["processed"] == "yes" for r in c) for c in classes.values())
            for scope in ("processed", "all"):
                per_class = [_class_values(c, scope) for c in classes.values()]
                line = {
                    "dataset": dataset,
                    "seed": seed,
                    "scope": scope,
                    "classes": len(classes),
                    "processed": processed,
                    "runs": len(selected),
                    "processed_runs": sum(row["processed"] == "yes" for row in selected),
                }
                for name in (
                    "compiled",
                    "pass",
                    *COVERAGE,
                    "mutation_pct",
                    *smells.SMELLS.values(),
                ):
                    found = [values[name] for values in per_class if values[name] is not None]
                    column = f"{name}_pct" if name in ("compiled", "pass") else name
                    digits = 2 if name in smells.SMELLS.values() else 1
                    line[column] = round(sum(found) / len(found), digits) if found else ""
                    if name in (*COVERAGE, "mutation_pct"):
                        line[name.replace("_pct", "_n")] = len(found)
                summary.append(line)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workdir", type=Path, required=True, help="Folder outside the repository."
    )
    parser.add_argument("--humaneval", type=Path, help="Folder of prepare_humaneval_java.py.")
    parser.add_argument("--classes", type=Path, help="CSV with columns project,java_file.")
    parser.add_argument("--sources", type=Path, help="Built projects of the --classes list.")
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    parser.add_argument("--budget", type=int, default=BUDGET, help="Search seconds per class.")
    parser.add_argument("--jobs", type=int, default=MAX_JOBS)
    parser.add_argument("--limit", type=int, help="Only the first N classes, to time a run.")
    parser.add_argument("--name", help="Prefix of the CSV files (default: the dataset).")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args(argv)
    if bool(args.humaneval) == bool(args.classes) or (args.classes and not args.sources):
        parser.error("give either --humaneval, or --classes with --sources")

    workdir = args.workdir.resolve()
    subjects = (
        humaneval_subjects(args.humaneval)
        if args.humaneval
        else project_subjects(args.classes, args.sources)
    )[: args.limit]
    tools = fetch(workdir)
    subjects = [
        replace(s, libraries=readable_libraries(s.libraries, workdir / "libraries" / s.project))
        for s in subjects
    ]
    jobs = [(subject, seed) for seed in args.seeds for subject in subjects]
    rows = run_all(jobs, args.budget, workdir, tools, args.jobs)
    if not rows:
        print("Nothing was measured.", file=sys.stderr)
        return 1
    add_smells(rows, subjects, workdir, args.budget)

    complete = len(rows) == len(jobs) and not args.limit
    output = args.output if complete else workdir / "partial"
    name = args.name or rows[0]["dataset"]
    summary = summarize(rows)
    write_csv(output / f"{name}-per-class.csv", rows)
    write_csv(output / f"{name}-summary.csv", summary)
    print(json.dumps(summary[-1]))
    print(f"Results: {output}")
    return 0 if complete else 1


if __name__ == "__main__":
    sys.exit(main())
