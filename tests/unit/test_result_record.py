"""Round-trip tests for the benchmark result record."""

from __future__ import annotations

import json

from benchmark.types import EvalMetrics, PipelineTimings, RunResult


def _full_metrics() -> EvalMetrics:
    return EvalMetrics(
        compile_pass=True,
        test_pass=False,
        coverage_pct=81.5,
        branch_coverage_pct=62.5,
        coverage_source="jacoco_xml",
        coverage_reason=None,
        mutation_score_pct=55.0,
        killed_mutations=11,
        total_mutations=20,
        failure_type="test_failed",
        failure_message="boom",
        generation_time_ms=1234,
        assertion_count=7,
        trivial_flag=True,
        test_count=4,
        attempt_count=3,
        compile_errors=["A.java:1: error: x"],
        final_status="failed",
        timings=PipelineTimings(parse_ms=1, retrieval_ms=2, prompt_ms=3, llm_ms=4, postproc_ms=5),
        quality_score=0.75,
    )


def _full_result() -> RunResult:
    return RunResult(
        run_id="run_abc",
        status="failed",
        latency_ms=4200,
        metrics=_full_metrics(),
        output_path="/tmp/out/ServiceTest.java",
        provider="nvidia",
        model="meta/llama-3.3-70b-instruct",
        dataset_id="svc",
        trial=2,
        config_snapshot={"seed": 0, "retrieval_strategy": "ast"},
    )


def test_metrics_round_trip_keeps_every_field():
    metrics = _full_metrics()

    restored = EvalMetrics.from_dict(metrics.to_dict())

    assert restored == metrics


def test_run_result_round_trip_keeps_every_field():
    result = _full_result()

    restored = RunResult.from_dict(result.to_dict())

    assert restored == result


def test_from_dict_reads_legacy_metrics_without_newer_fields():
    legacy = {
        "compile_pass": True,
        "test_pass": True,
        "coverage_pct": 75.0,
    }

    metrics = EvalMetrics.from_dict(legacy)

    assert metrics.compile_pass is True
    assert metrics.coverage_pct == 75.0
    assert metrics.attempt_count == 1
    assert metrics.final_status == "success"
    assert metrics.compile_errors == []
    assert metrics.timings == PipelineTimings()


def test_from_dict_normalizes_compile_errors_stored_as_text():
    metrics = EvalMetrics.from_dict(
        {"compile_pass": False, "test_pass": False, "compile_errors": "A.java:1: error: x"}
    )

    assert metrics.compile_errors == ["A.java:1: error: x"]


def test_from_dict_reads_legacy_run_result_without_newer_fields():
    legacy = {
        "run_id": "r1",
        "status": "ok",
        "latency_ms": 1000,
        "metrics": {"compile_pass": True, "test_pass": True},
        "output_path": "/tmp/r1",
        "provider": "test",
        "model": "m1",
        "dataset_id": "ds1",
        "trial": 1,
    }

    result = RunResult.from_dict(legacy)

    assert result.run_id == "r1"
    assert result.metrics.compile_pass is True
    assert result.metrics.timings == PipelineTimings()
    assert result.config_snapshot == {}


def test_written_run_result_reads_back_unchanged(tmp_path):
    from benchmark.reporter import load_results_from_dir
    from benchmark.runner import _write_run_result

    result = _full_result()
    run_dir = tmp_path / result.run_id
    run_dir.mkdir()

    _write_run_result(run_dir, result)
    loaded = load_results_from_dir(tmp_path)

    assert loaded == [result]


def test_report_results_json_writes_the_full_record(tmp_path):
    from benchmark.reporter import build_report
    from benchmark.schemas import BenchmarkManifest

    manifest = BenchmarkManifest(
        manifest_version=1,
        project_root="/tmp",
        dataset=[{"id": "svc", "java_file": "src/Service.java"}],
        matrix={"providers": [{"name": "nvidia", "model": "meta/llama-3.3-70b-instruct"}]},
        evaluation={"compile_cmd": "mvn compile", "test_cmd": "mvn test"},
    )

    bundle = build_report([_full_result()], manifest, tmp_path)
    written = json.loads(bundle.results_path.read_text(encoding="utf-8"))
    metrics = written["runs"][0]["metrics"]

    assert metrics["attempt_count"] == 3
    assert metrics["final_status"] == "failed"
    assert metrics["compile_errors"] == ["A.java:1: error: x"]
