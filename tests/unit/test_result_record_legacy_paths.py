"""Regression tests for legacy result records and loaders."""

from __future__ import annotations

import json
from pathlib import Path

from benchmark.reporter import load_results_from_dir
from benchmark.thesis_report import load_run_from_dict
from benchmark.types import EvalMetrics, RunResult


def _legacy_result(run_id: str, **metrics) -> dict:
    base_metrics = {"compile_pass": True, "coverage_pct": 44.0}
    base_metrics.update(metrics)
    return {
        "run_id": run_id,
        "status": "ok",
        "latency_ms": 999,
        "metrics": base_metrics,
        "output_path": "p",
        "provider": "prov",
        "model": "mod",
        "dataset_id": "ds",
        "trial": 1,
        "config_snapshot": {},
    }


def test_from_dict_keeps_test_pass_unset_when_absent():
    assert EvalMetrics.from_dict({"compile_pass": True}).test_pass is None
    assert EvalMetrics.from_dict({"compile_pass": True, "test_pass": True}).test_pass is True


def test_thesis_loader_keeps_test_pass_none_for_legacy_entries():
    run = load_run_from_dict(
        {
            "run_id": "r1",
            "status": "ok",
            "latency_ms": 10,
            "metrics": {"compile_pass": True},
            "provider": "p",
            "model": "m",
            "dataset_id": "d",
            "trial": 1,
        }
    )

    assert run.compile_pass is True
    assert run.test_pass is None
    assert run.compile_errors == []


def test_load_results_from_dir_loads_legacy_result_json(tmp_path: Path):
    run_dir = tmp_path / "run_legacy"
    run_dir.mkdir()
    (run_dir / "result.json").write_text(json.dumps(_legacy_result("run_legacy")), encoding="utf-8")

    loaded = load_results_from_dir(tmp_path)

    assert len(loaded) == 1
    result = loaded[0]
    assert result.run_id == "run_legacy"
    assert result.metrics.compile_pass is True
    assert result.metrics.test_pass is None
    assert result.metrics.attempt_count == 1
    assert result.metrics.final_status == "success"
    assert result.metrics.compile_errors == []


def test_load_results_from_dir_normalises_string_compile_errors(tmp_path: Path):
    run_dir = tmp_path / "run_strerr"
    run_dir.mkdir()
    record = _legacy_result(
        "run_strerr",
        compile_pass=False,
        test_pass=False,
        compile_errors="A.java:1: error: x",
    )
    (run_dir / "result.json").write_text(json.dumps(record), encoding="utf-8")

    loaded = load_results_from_dir(tmp_path)

    assert loaded[0].metrics.compile_errors == ["A.java:1: error: x"]


def test_result_json_round_trips_newer_fields(tmp_path: Path):
    from benchmark.runner import _write_run_result

    original = RunResult(
        run_id="r1",
        status="failed",
        latency_ms=1,
        metrics=EvalMetrics(
            compile_pass=False,
            test_pass=False,
            attempt_count=3,
            compile_errors=["A.java:1: error: x"],
            final_status="failed",
        ),
        output_path="o",
        provider="p",
        model="m",
        dataset_id="d",
        trial=1,
    )
    run_dir = tmp_path / "r1"
    run_dir.mkdir()

    _write_run_result(run_dir, original)
    written = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))

    assert written["metrics"]["attempt_count"] == 3
    assert written["metrics"]["final_status"] == "failed"
    assert written["metrics"]["compile_errors"] == ["A.java:1: error: x"]
    assert load_results_from_dir(tmp_path) == [original]
