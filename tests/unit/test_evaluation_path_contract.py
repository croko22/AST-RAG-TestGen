"""Contract probes for the single evaluation path (issue #38)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmark.evaluator import EvaluationCommands, evaluate_test_file
from postproc._runner import CommandResult


def test_postproc_exports_coverage_parser_and_drops_validator():
    import postproc
    import postproc._runner as runner
    import postproc.coverage as coverage

    assert postproc.parse_coverage is coverage.parse_coverage
    assert postproc.CoverageResult is coverage.CoverageResult
    assert importlib.util.find_spec("postproc.validator") is None
    assert not hasattr(runner, "classify_output")
    assert not hasattr(postproc, "validate_compilation")
    assert not hasattr(postproc, "run_tests")
    assert callable(runner.parse_test_totals)


def test_evaluate_test_file_does_not_accept_project_path(tmp_path):
    test_file = tmp_path / "T.java"
    test_file.write_text("@Test public void t() { assertEquals(1, 1); }", encoding="utf-8")

    with pytest.raises(TypeError):
        evaluate_test_file(
            test_file,
            tmp_path,
            EvaluationCommands(),
            project_path=tmp_path,  # type: ignore[call-arg]
        )


def test_evaluate_test_file_uses_project_root_for_maven_copy_and_scoped_coverage(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    project.mkdir()
    (project / "pom.xml").write_text("<project/>", encoding="utf-8")
    main = project / "src" / "main" / "java" / "com" / "example"
    main.mkdir(parents=True)
    (main / "Service.java").write_text(
        "package com.example; public class Service {}", encoding="utf-8"
    )
    human = project / "src" / "test" / "java" / "com" / "example"
    human.mkdir(parents=True)
    (human / "HumanTest.java").write_text(
        "package com.example; public class HumanTest {}", encoding="utf-8"
    )
    test_file = tmp_path / "run" / "ServiceTest.java"
    test_file.parent.mkdir()
    test_file.write_text(
        "package com.example;\n@Test public void t() { assertEquals(1, 1); }", encoding="utf-8"
    )

    seen: dict[str, bool] = {}
    jacoco_xml = (
        '<report><package name="com/example">'
        '<class name="com/example/Service">'
        '<counter type="LINE" missed="2" covered="2"/>'
        '<counter type="BRANCH" missed="1" covered="3"/>'
        "</class>"
        '<class name="com/example/Other"><counter type="LINE" missed="0" covered="100"/></class>'
        "</package>"
        '<counter type="LINE" missed="2" covered="102"/>'
        "</report>"
    )

    def fake_run(cmd: str, cwd: Path, **kwargs) -> CommandResult:
        cwd = Path(cwd)
        seen["pom"] = (cwd / "pom.xml").exists()
        seen["main"] = (cwd / "src/main/java/com/example/Service.java").exists()
        seen["human"] = (cwd / "src/test/java/com/example/HumanTest.java").exists()
        seen["staged"] = (cwd / "src/test/java/com/example/ServiceTest.java").exists()
        if cmd == "coverage":
            report_dir = cwd / "target" / "site" / "jacoco"
            report_dir.mkdir(parents=True)
            (report_dir / "jacoco.xml").write_text(jacoco_xml, encoding="utf-8")
        return CommandResult(True, "", "", 0)

    monkeypatch.setattr("benchmark.evaluator.run_command", fake_run)

    result = evaluate_test_file(
        test_file,
        project,
        EvaluationCommands(compile_cmd="compile", test_cmd="test", coverage_cmd="coverage"),
        java_file="src/main/java/com/example/Service.java",
    )

    assert seen == {"pom": True, "main": True, "human": False, "staged": True}
    assert not (project / "target").exists()
    assert result.coverage.line_pct == pytest.approx(50.0)
    assert result.coverage.branch_pct == pytest.approx(75.0)
    assert result.coverage.source == "jacoco_xml"
    assert result.coverage.reason is None


def test_mcp_coverage_suggestions_crosses_shared_evaluation(tmp_path, monkeypatch):
    from mcp_server.server import _handle_coverage_suggestions

    test_file = tmp_path / "ServiceTest.java"
    test_file.write_text("@Test public void testFoo() { assertEquals(1, 1); }", encoding="utf-8")
    captured: dict[str, object] = {}
    original = evaluate_test_file

    def spy(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return original(*args, **kwargs)

    monkeypatch.setattr("benchmark.evaluator.evaluate_test_file", spy)
    config = SimpleNamespace(
        postproc=SimpleNamespace(
            quality_threshold=0.5,
            auto_compile=False,
            compile_cmd="mvn compile",
            auto_run=False,
            test_cmd="mvn test",
            coverage_cmd="mvn jacoco:report",
        )
    )

    response = _handle_coverage_suggestions(str(test_file), str(tmp_path), config)

    args = captured["args"]
    assert isinstance(args[2], EvaluationCommands)
    assert str(args[1]) == str(tmp_path)
    assert response["coverage"]["reason"] == "coverage_cmd_not_configured"
    assert response["compile"] is None
    assert response["test_run"] is None
