"""Tests for scripts/measure_compile_rate.py."""

import importlib.util
import shutil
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
        "compiled_pct_of_attempts": 25.0,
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
