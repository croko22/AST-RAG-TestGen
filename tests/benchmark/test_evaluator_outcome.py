"""Tests for evaluating one test file through the shared evaluation module."""

from __future__ import annotations

from pathlib import Path

import pytest

from benchmark.evaluator import EvaluationCommands, evaluate_run, evaluate_test_file
from benchmark.schemas import EvaluationConfig
from postproc._runner import CommandResult

pytestmark = pytest.mark.slow


def _test_file(tmp_path: Path, code: str = "package com.example;\n\npublic class Test {}") -> Path:
    test_file = tmp_path / "run" / "Test.java"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(code, encoding="utf-8")
    return test_file


def test_evaluation_reports_compile_tests_and_coverage(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    test_file = _test_file(tmp_path)
    outputs = iter(
        [
            CommandResult(True, "", "", 0),
            CommandResult(True, "Tests run: 3, Failures: 0, Errors: 0", "", 0),
            CommandResult(True, "", "", 0),
        ]
    )

    def fake_run_command(cmd: str, cwd: Path, **kwargs) -> CommandResult:
        result = next(outputs)
        if "jacoco" in cmd.lower():
            jacoco = cwd / "target" / "site" / "jacoco"
            jacoco.mkdir(parents=True, exist_ok=True)
            (jacoco / "jacoco.xml").write_text(
                '<report><counter type="LINE" missed="1" covered="3"/>'
                '<counter type="BRANCH" missed="1" covered="1"/></report>',
                encoding="utf-8",
            )
        return result

    monkeypatch.setattr("benchmark.evaluator.run_command", fake_run_command)
    commands = EvaluationCommands(
        compile_cmd="mvn compile",
        test_cmd="mvn test",
        coverage_cmd="mvn jacoco:report",
    )

    evaluation = evaluate_test_file(test_file, project, commands)

    assert evaluation.compile is not None
    assert evaluation.compile.success is True
    assert evaluation.test_run is not None
    assert evaluation.test_run.success is True
    assert (evaluation.test_run.passed, evaluation.test_run.failed) == (3, 0)
    assert evaluation.test_run.test_count == 3
    assert evaluation.coverage.line_pct == pytest.approx(75.0)
    assert evaluation.coverage.branch_pct == pytest.approx(50.0)
    assert evaluation.coverage.source == "jacoco_xml"
    assert evaluation.coverage.reason is None
    metrics = evaluation.to_metrics()
    assert metrics.compile_pass is True
    assert metrics.test_pass is True
    assert metrics.test_count == evaluation.quality.test_count


def test_evaluate_run_uses_the_same_evaluation(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    test_file = _test_file(tmp_path)
    config = EvaluationConfig(
        compile_cmd="mvn compile",
        test_cmd="mvn test",
        coverage_cmd="mvn jacoco:report",
    )
    outputs = [
        CommandResult(True, "", "", 0),
        CommandResult(True, "Tests run: 2, Failures: 0, Errors: 0", "", 0),
        CommandResult(True, "Total instruction coverage: 60%", "", 0),
    ]

    def fake_run_command(cmd: str, cwd: Path, **kwargs) -> CommandResult:
        return outputs.pop(0)

    monkeypatch.setattr("benchmark.evaluator.run_command", fake_run_command)

    metrics = evaluate_run(test_file.parent, config, project)

    outputs[:] = [
        CommandResult(True, "", "", 0),
        CommandResult(True, "Tests run: 2, Failures: 0, Errors: 0", "", 0),
        CommandResult(True, "Total instruction coverage: 60%", "", 0),
    ]
    shared = evaluate_test_file(test_file, project, config).to_metrics()

    assert metrics == shared


def test_coverage_reason_is_explicit_without_a_coverage_command(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    test_file = _test_file(tmp_path)
    monkeypatch.setattr(
        "benchmark.evaluator.run_command",
        lambda cmd, cwd, **kwargs: CommandResult(True, "", "", 0),
    )
    commands = EvaluationCommands(compile_cmd="mvn compile", test_cmd="mvn test")

    evaluation = evaluate_test_file(test_file, project, commands)

    assert evaluation.coverage.line_pct is None
    assert evaluation.coverage.source is None
    assert evaluation.coverage.reason == "coverage_cmd_not_configured"


def test_no_commands_evaluates_quality_only(tmp_path):
    test_file = _test_file(
        tmp_path, "package a;\n@Test public void testFoo() { assertEquals(1, 1); }\n"
    )

    evaluation = evaluate_test_file(test_file, tmp_path, EvaluationCommands())

    assert evaluation.compile is None
    assert evaluation.test_run is None
    assert evaluation.quality.test_count == 1
    assert evaluation.coverage.line_pct is None
    assert evaluation.coverage.reason == "coverage_cmd_not_configured"


def test_pit_only_commands_are_not_skipped(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    test_file = _test_file(tmp_path)
    calls: list[str] = []
    monkeypatch.setattr(
        "benchmark.evaluator.run_command",
        lambda cmd, cwd, **kwargs: calls.append(cmd) or CommandResult(True, "", "", 0),
    )
    monkeypatch.setattr(
        "benchmark.evaluator.parse_pit_report",
        lambda path, class_name=None: {
            "mutation_score_pct": 50.0,
            "killed_mutations": 5,
            "total_mutations": 10,
        },
    )
    commands = EvaluationCommands(pit_cmd="mvn org.pitest:pitest-maven:mutationCoverage")

    evaluation = evaluate_test_file(test_file, project, commands)

    assert calls == [commands.pit_cmd]
    assert evaluation.mutation_score_pct == 50.0
    assert evaluation.killed_mutations == 5
    assert evaluation.total_mutations == 10
