"""End-to-end smoke test: real Java parser and real Maven, stubbed LLM.

Unit tests mock most of the pipeline, so they can pass while it is broken.
These tests make no LLM calls. Maven downloads its dependencies on first use.
"""

import os
import re
import shutil
from pathlib import Path

import pytest

from benchmark.evaluator import evaluate_run
from benchmark.isolation import check_baseline
from benchmark.schemas import EvaluationConfig
from core.parsing.parser import JavaParser
from orchestration.generator import generate_test_for_file

pytestmark = [pytest.mark.integration, pytest.mark.smoke]

FIXTURE = Path(__file__).parent.parent / "fixtures" / "smoke_project"
TARGET = Path("src/main/java/com/example/smoke/PriceService.java")

VALID_TEST = """```java
package com.example.smoke;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import org.junit.jupiter.api.Test;

class PriceServiceTest {
    private final PriceService service = new PriceService(new TaxPolicy());

    @Test
    void addsTax() {
        assertEquals(110, service.total(100));
    }

    @Test
    void rejectsNegativeAmounts() {
        assertThrows(IllegalArgumentException.class, () -> service.total(-1));
    }
}
```"""


FAILING_HUMAN_TEST = """package com.example.smoke;

import static org.junit.jupiter.api.Assertions.fail;

import org.junit.jupiter.api.Test;

class TaxPolicyTest {
    @Test
    void alwaysFails() {
        fail("human test must not run");
    }
}
"""


class StubLLM:
    """Return a canned response and record the prompt inputs."""

    def __init__(self, response: str) -> None:
        self.response = response
        self.code_under_test = ""
        self.dependency_context = ""

    def generate_test(self, code_under_test: str, dependency_context: str) -> str:
        self.code_under_test = code_under_test
        self.dependency_context = dependency_context
        return self.response


@pytest.fixture
def maven() -> str:
    """Path to Maven. Missing tools skip locally but fail in CI."""
    path = shutil.which("mvn")
    if path and shutil.which("javac"):
        return path
    message = "Maven and a JDK are required for the smoke test"
    if os.environ.get("CI"):
        pytest.fail(message)
    pytest.skip(message)


@pytest.fixture
def java_project(tmp_path: Path) -> Path:
    # Copied because JavaFileScanner ignores any path containing a "tests" directory.
    project = Path(shutil.copytree(FIXTURE, tmp_path / "project"))
    # Noise that must not affect the result: a failing human test and an uncovered class.
    human_tests = project / "src/test/java/com/example/smoke"
    human_tests.mkdir(parents=True)
    (human_tests / "TaxPolicyTest.java").write_text(FAILING_HUMAN_TEST, encoding="utf-8")
    (project / TARGET.parent / "Uncovered.java").write_text(
        "package com.example.smoke;\n\nclass Uncovered {\n    int one() {\n        return 1;\n    }\n}\n",
        encoding="utf-8",
    )
    return project


def _config(maven: str) -> EvaluationConfig:
    return EvaluationConfig(
        compile_cmd=f"{maven} -B -q test-compile",
        # Real manifests list every target class, including human tests.
        test_cmd=f"{maven} -B -q test -Dtest=TaxPolicyTest,PriceServiceTest",
        coverage_cmd=f"{maven} -B -q jacoco:report",
    )


def _run_pipeline(project: Path, run_dir: Path, maven: str, llm: StubLLM, target: Path = TARGET):
    result = generate_test_for_file(
        java_file_path=str(project / target),
        java_project_path=str(project),
        output_dir=str(run_dir),
        llm_client=llm,
    )
    return evaluate_run(
        run_dir,
        _config(maven),
        project,
        generation_result=result,
        java_file=target.as_posix(),
    )


def test_real_java_parser_loads():
    """Must never be skipped: without the parser there is no pipeline."""
    parsed = JavaParser().parse_file(str(FIXTURE / TARGET))

    assert parsed.name == "PriceService"
    assert parsed.package == "com.example.smoke"
    assert [method.name for method in parsed.methods] == ["total"]


def test_generated_test_compiles_passes_and_reports_coverage(java_project, tmp_path, maven):
    llm = StubLLM(VALID_TEST)

    metrics = _run_pipeline(java_project, tmp_path / "run", maven, llm)

    assert "class PriceService" in llm.code_under_test
    assert "int taxFor(int amount)" in llm.dependency_context
    assert metrics.compile_pass, metrics.failure_message
    assert metrics.test_pass, metrics.failure_message
    assert metrics.test_count == 2
    assert metrics.coverage_source == "jacoco_xml"
    assert metrics.coverage_pct == 100.0


def test_uncompilable_test_is_reported_with_javac_errors(java_project, tmp_path, maven):
    llm = StubLLM(VALID_TEST.replace("service.total(100)", "service.missingMethod(100)"))

    metrics = _run_pipeline(java_project, tmp_path / "run", maven, llm)

    assert metrics.compile_pass is False
    assert metrics.failure_type == "compile_failed"
    assert any("missingMethod" in error for error in metrics.compile_errors), metrics.compile_errors


def test_submodule_without_a_root_build(java_project, tmp_path, maven):
    """The test must be staged in its module, not at the repository root."""
    repository = tmp_path / "repository"
    shutil.copytree(java_project, repository / "java")

    metrics = _run_pipeline(
        repository, tmp_path / "run", maven, StubLLM(VALID_TEST), target=Path("java") / TARGET
    )

    assert metrics.test_pass, metrics.failure_message
    assert metrics.coverage_pct == 100.0


def test_disabled_tests_do_not_count_as_a_pass(java_project, tmp_path, maven):
    disabled = VALID_TEST.replace(
        "class PriceServiceTest", "@org.junit.jupiter.api.Disabled\nclass PriceServiceTest"
    )

    metrics = _run_pipeline(java_project, tmp_path / "run", maven, StubLLM(disabled))

    assert metrics.compile_pass is True
    assert metrics.test_pass is False
    assert metrics.failure_type == "no_tests_run"


def test_baseline_detects_a_project_that_cannot_run_junit5(java_project, maven):
    assert check_baseline(java_project, TARGET.as_posix(), _config(maven)) is None

    pom = java_project / "pom.xml"
    without_junit = re.sub(r"<dependencies>.*</dependencies>", "", pom.read_text(), flags=re.DOTALL)
    pom.write_text(without_junit)

    problem = check_baseline(java_project, TARGET.as_posix(), _config(maven))
    assert problem is not None
    assert "org.junit.jupiter.api" in problem
