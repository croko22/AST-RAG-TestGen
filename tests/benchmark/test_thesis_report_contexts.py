"""The thesis report must not mix the context arms."""

from __future__ import annotations

import re

from benchmark.thesis_report import load_run_from_dict, render_report


def _run(context: str | None, dataset: str, compiled: bool) -> dict:
    return {
        "run_id": f"{context}-{dataset}",
        "status": "ok",
        "latency_ms": 10,
        "metrics": {"compile_pass": compiled, "test_pass": compiled, "quality_score": 0.5},
        "provider": "p",
        "model": "m",
        "dataset_id": dataset,
        "trial": 1,
        "config_snapshot": {"context": context} if context else {},
    }


def _render(*runs: dict) -> str:
    return render_report([load_run_from_dict(run) for run in runs])


def test_each_arm_gets_its_own_rates_and_classes():
    report = _render(
        _run("none", "app-A", False),
        _run("ast", "app-A", True),
        _run("none", "app-B", False),
        _run("ast", "app-B", True),
    )

    none, ast = re.split(r"^# Context: ast$", report, flags=re.M)
    none = none.split("# Context: none")[1]
    assert "| Compilation success | 0 / 2 (0.0%) |" in none
    assert "| Compilation success | 2 / 2 (100.0%) |" in ast
    assert "2 / 4" not in report
    for section in (none, ast):
        assert "| app | A |" in section and "| app | B |" in section


def test_the_arms_are_compared_side_by_side():
    report = _render(_run("none", "app-A", False), _run("ast", "app-A", True))

    assert "| none | 1 | 0 (0.0%) | 0 (0.0%) | 0.500 |" in report
    assert "| ast | 1 | 1 (100.0%) | 1 (100.0%) | 0.500 |" in report


def test_a_report_with_one_arm_keeps_its_layout():
    report = _render(_run(None, "app-A", True))

    assert "# Context:" not in report
    assert report.count("## 1. Executive Summary") == 1
    assert "| Compilation success | 1 / 1 (100.0%) |" in report


def test_the_arm_of_a_single_arm_report_is_named():
    assert "**Context:** none" in _render(_run("none", "app-A", True))
