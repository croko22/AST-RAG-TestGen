"""Tests for scripts/measure_compile_rate.py."""

import csv
import importlib.util
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "measure_compile_rate.py"
spec = importlib.util.spec_from_file_location("measure_compile_rate", SCRIPT)
measure = importlib.util.module_from_spec(spec)
spec.loader.exec_module(measure)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", "ok"),
        ("A.java:3:9: compiler.err.cant.resolve.location: kindname.class, Foo", "semantic"),
        ("A.java:1:1: compiler.err.illegal.char: `", "syntax"),
        ("A.java:9:1: compiler.err.premature.eof", "syntax"),
        ("- compiler.warn.source.no.bootclasspath: 11", "ok"),
    ],
)
def test_classify_separates_syntax_from_semantic_errors(raw, expected):
    assert measure.classify(raw) == expected


def test_summarize_counts_attempts_that_saved_no_file():
    rows = [
        {"project": "p", "status": "ok"},
        {"project": "p", "status": "syntax"},
        {"project": "p", "status": "semantic"},
    ]
    summary = measure.summarize(rows, {"p": 4})
    assert summary[0] == {
        "project": "p",
        "attempts": 4,
        "saved": 3,
        "syntax_valid": 2,
        "compiled": 1,
        "not_measured": 0,
        "compiled_pct_of_attempts": 25.0,
        "compiled_pct_of_saved": 33.3,
    }
    assert summary[-1]["project"] == "TOTAL"
    assert summary[-1]["attempts"] == 4


@pytest.mark.skipif(shutil.which("javac") is None, reason="needs a JDK")
def test_compile_test_runs_real_javac(tmp_path):
    good = tmp_path / "GoodTest.java"
    good.write_text("class GoodTest { int x = 1; }")
    fenced = tmp_path / "FencedTest.java"
    fenced.write_text("class FencedTest {}\n```\nExplanation")
    missing = tmp_path / "MissingTest.java"
    missing.write_text("class MissingTest { Missing m; }")

    assert measure.compile_test(good, "")["status"] == "ok"
    assert measure.compile_test(fenced, "")["status"] == "syntax"
    result = measure.compile_test(missing, "")
    assert result["status"] == "semantic"
    assert result["first_error"] == "compiler.err.cant.resolve.location"


def test_compile_test_records_a_timeout_instead_of_raising(monkeypatch, tmp_path):
    def slow(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(measure.subprocess, "run", slow)

    result = measure.compile_test(tmp_path / "SlowTest.java", "")

    assert result == {"status": "not_measured", "errors": 0, "first_error": "timeout"}


def test_compile_test_records_an_unexpected_javac_outcome(monkeypatch, tmp_path):
    crashed = subprocess.CompletedProcess([], 3, stdout="", stderr="java.lang.OutOfMemoryError")
    monkeypatch.setattr(measure.subprocess, "run", lambda *args, **kwargs: crashed)

    result = measure.compile_test(tmp_path / "CrashTest.java", "")

    assert result["status"] == "not_measured"
    assert result["first_error"] == "javac exit code 3"


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")
def test_run_stops_a_stalled_command_and_its_children(tmp_path):
    start = time.monotonic()

    with pytest.raises(RuntimeError, match="timed out after 1 seconds"):
        measure._run(["sh", "-c", "sleep 20 & wait"], tmp_path, timeout=1)

    assert time.monotonic() - start < 10


def fake_projects(monkeypatch, tmp_path, broken=()):
    """Replace builds and javac so that main runs without network, Maven or a JDK."""

    def prepare(project, workdir):
        if project in broken:
            raise RuntimeError(f"{project} build failed")
        return ""

    monkeypatch.setattr(measure, "PROJECTS", {"one": None, "two": None, "three": None})
    monkeypatch.setattr(measure, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(measure, "test_libraries_classpath", lambda workdir: "")
    monkeypatch.setattr(measure, "prepare_project", prepare)
    monkeypatch.setattr(measure, "saved_tests", lambda project: [tmp_path / f"{project}Test.java"])
    monkeypatch.setattr(measure, "attempts_for", lambda project: 1)
    ok = {"status": "ok", "errors": 0, "first_error": ""}
    monkeypatch.setattr(measure, "compile_test", lambda test, classpath: dict(ok))
    return ["--workdir", str(tmp_path / "work"), "--output", str(tmp_path / "out"), "--jobs", "1"]


def projects_in(path):
    with path.open(encoding="utf-8") as handle:
        return [row["project"] for row in csv.DictReader(handle)]


def test_main_keeps_other_projects_when_one_fails(monkeypatch, tmp_path, capsys):
    args = fake_projects(monkeypatch, tmp_path, broken=("two",))
    published = tmp_path / "out" / "summary.csv"
    published.parent.mkdir()
    published.write_text("published")

    assert measure.main(args) == 1

    assert projects_in(tmp_path / "work" / "partial" / "per-test.csv") == ["one", "three"]
    assert projects_in(tmp_path / "work" / "partial" / "summary.csv") == ["one", "three", "TOTAL"]
    assert published.read_text() == "published"
    assert "two build failed" in capsys.readouterr().err


def test_main_does_not_publish_when_a_test_was_not_measured(monkeypatch, tmp_path):
    args = fake_projects(monkeypatch, tmp_path)
    skipped = {"status": "not_measured", "errors": 0, "first_error": "timeout"}
    monkeypatch.setattr(measure, "compile_test", lambda test, classpath: skipped)

    assert measure.main(args) == 1

    assert not (tmp_path / "out").exists()


def test_main_writes_the_output_when_everything_was_measured(monkeypatch, tmp_path):
    args = fake_projects(monkeypatch, tmp_path)

    assert measure.main(args) == 0

    assert projects_in(tmp_path / "out" / "per-test.csv") == ["one", "two", "three"]
    assert projects_in(tmp_path / "out" / "summary.csv") == ["one", "two", "three", "TOTAL"]


def test_prepare_project_does_not_fetch_a_commit_it_already_has(monkeypatch, tmp_path):
    source = tmp_path / "src" / "p"
    source.mkdir(parents=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], cwd=source, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], cwd=source, check=True)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=source, check=True, capture_output=True, text=True
    ).stdout.strip()
    monkeypatch.setattr(measure, "PROJECTS", {"p": ("nobody/none", head)})
    monkeypatch.setattr(measure, "_build_classpath", lambda *args: "")
    commands = []
    monkeypatch.setattr(measure, "_run", lambda command, cwd: commands.append(command[1]))

    measure.prepare_project("p", tmp_path)

    assert commands == ["checkout"]
