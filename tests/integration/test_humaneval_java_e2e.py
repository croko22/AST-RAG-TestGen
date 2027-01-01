"""One hand-written test goes through the evaluator on a prepared HumanEval-Java subject.

Needs Maven, a JDK and the output of scripts/prepare_humaneval_java.py. No model calls.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from benchmark.evaluator import evaluate_test_file
from benchmark.isolation import check_baseline
from benchmark.manifest import load_manifest

pytestmark = [pytest.mark.integration, pytest.mark.smoke]

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "campaigns" / "humaneval-java" / "manifest.json"

# Subject classes are package-private, so the test must be in package `original`.
HAND_WRITTEN_TEST = """package original;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import org.junit.jupiter.api.Test;

class HasCloseElementsTest {
    @Test
    void findsTwoNumbersCloserThanTheThreshold() {
        assertTrue(HasCloseElements.hasCloseElements(List.of(1.0, 2.8, 3.0), 0.3));
    }

    @Test
    void returnsFalseWhenAllNumbersAreFarApart() {
        assertFalse(HasCloseElements.hasCloseElements(List.of(1.0, 2.0, 3.0), 0.5));
    }
}
"""


def test_hand_written_test_is_compiled_run_and_measured(tmp_path):
    manifest = load_manifest(MANIFEST)
    subject = next(entry for entry in manifest.dataset if entry.id == "id_0")
    project = ROOT / manifest.project_root
    if not (project / subject.java_file).is_file():
        pytest.skip("run scripts/prepare_humaneval_java.py first")
    if shutil.which("mvn") is None:
        pytest.skip("Maven is required")
    test_file = tmp_path / "HasCloseElementsTest.java"
    test_file.write_text(HAND_WRITTEN_TEST, encoding="utf-8")

    assert check_baseline(project, subject.java_file, manifest.evaluation) is None
    result = evaluate_test_file(
        test_file, project, manifest.evaluation, java_file=subject.java_file
    )

    metrics = result.to_metrics()
    assert metrics.compile_pass, metrics.failure_message
    assert metrics.test_pass, metrics.failure_message
    assert (result.test_run.passed, result.test_run.failed) == (2, 0)
    assert metrics.coverage_source == "jacoco_xml"
    assert metrics.coverage_pct > 0
    assert metrics.total_mutations > 0
    assert metrics.killed_mutations > 0
    print(
        f"line={metrics.coverage_pct} branch={metrics.branch_coverage_pct} "
        f"mutants={metrics.killed_mutations}/{metrics.total_mutations}"
    )
