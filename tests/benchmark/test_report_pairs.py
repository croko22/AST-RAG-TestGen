"""The report counts reused runs and compares the arms on the same classes."""
# ruff: noqa: F811  (imported pytest fixtures are redefined as arguments)

from __future__ import annotations

import json

from test_resume import _manifest, _run, evaluations, project  # noqa: F401  (fixtures)
from test_timeout import provider  # noqa: F401  (pytest fixture)

from benchmark.reporter import build_report, export_thesis_metrics_csv
from benchmark.types import EvalMetrics, RunResult


def test_the_report_counts_reused_runs(provider, project, evaluations, tmp_path):
    out = tmp_path / "out"
    _run(project, out)
    results = _run(project, out)

    bundle = build_report(results, _manifest(project), out)

    summary = json.loads(bundle.summary_path.read_text(encoding="utf-8"))
    assert summary["statistics"]["total_runs"] == 2
    assert summary["statistics"]["reused_count"] == 2
    assert "**Reused Runs:** 2" in bundle.report_path.read_text(encoding="utf-8")


# --- Pairs ------------------------------------------------------------------


def _result(dataset, context, compiled, failure_type=None):
    return RunResult(
        run_id=f"run_{dataset}_{context}",
        status="ok" if failure_type is None else "error",
        latency_ms=1000,
        metrics=EvalMetrics(compile_pass=compiled, test_pass=compiled, failure_type=failure_type),
        output_path="",
        provider="openrouter",
        model="m",
        dataset_id=dataset,
        trial=1,
        config_snapshot={"context": context},
    )


def test_the_arms_are_compared_on_classes_with_both_arms(project, tmp_path):
    results = [
        _result("A", "none", False, "compile_failed"),
        _result("A", "ast", True),
        _result("B", "none", True),
        _result("B", "ast", False, "environment_failure"),
        _result("C", "none", True),  # the ast arm never ran
    ]

    bundle = build_report(results, _manifest(project), tmp_path)

    pairs = json.loads(bundle.summary_path.read_text(encoding="utf-8"))["pairs"]
    assert (pairs["classes"], pairs["complete_classes"]) == (3, 1)
    arms = {arm["context"]: arm for arm in pairs["arms"]}
    assert (arms["none"]["runs"], arms["none"]["compile_rate"]) == (1, 0.0)
    assert (arms["ast"]["runs"], arms["ast"]["compile_rate"]) == (1, 1.0)
    assert "Classes with every arm complete: 1 of 3" in bundle.report_path.read_text("utf-8")
    csv_text = export_thesis_metrics_csv(results, tmp_path).read_text(encoding="utf-8")
    none_row = next(line for line in csv_text.splitlines() if line.endswith(",none"))
    assert none_row.split(",")[1] == "0.0000"  # class B and C do not count
