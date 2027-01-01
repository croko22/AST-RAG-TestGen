"""Tests for context arms in the benchmark: manifest, plan, results and reports."""

from __future__ import annotations

import csv
import json
import shutil
from dataclasses import asdict
from pathlib import Path

import pytest

from benchmark import runner
from benchmark.manifest import ManifestValidationError, load_manifest
from benchmark.planner import plan_runs
from benchmark.reporter import build_report, export_thesis_metrics_csv
from benchmark.runner import execute_run
from benchmark.schemas import BenchmarkManifest
from benchmark.types import EvalMetrics, RunResult

FIXTURE = Path(__file__).parent.parent / "fixtures" / "smoke_project"
TARGET = "src/main/java/com/example/smoke/PriceService.java"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    # Copied because JavaFileScanner ignores any path containing a "tests" directory.
    return Path(shutil.copytree(FIXTURE, tmp_path / "project"))


def _data(project_root="project", contexts=None, **run) -> dict:
    data = {
        "manifest_version": 1,
        "project_root": str(project_root),
        "dataset": [{"id": "svc", "java_file": TARGET}],
        "matrix": {"providers": [{"name": "nvidia", "model": "m"}]},
        "run": run,
        "evaluation": {"compile_cmd": "mvn test-compile", "test_cmd": "mvn test"},
    }
    if contexts is not None:
        data["matrix"]["contexts"] = contexts
    return data


def _manifest(*args, **kwargs) -> BenchmarkManifest:
    return BenchmarkManifest.model_validate(_data(*args, **kwargs))


def _write_manifest(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# --- Manifest and plan ------------------------------------------------------


def test_existing_manifests_keep_the_ast_arm_and_their_run_ids():
    plans = plan_runs(_manifest(trials=2))

    assert [plan.context for plan in plans] == ["ast", "ast"]
    # Computed with the code before the arms existed.
    assert [plan.run_id for plan in plans] == ["run_c0854c41739d", "run_9389c94ca184"]


def test_arms_differ_only_in_context_and_run_id():
    none, ast = plan_runs(_manifest(contexts=["none", "ast"]))

    assert (none.context, ast.context) == ("none", "ast")
    assert none.run_id != ast.run_id
    assert asdict(none) | {"context": "", "run_id": ""} == asdict(ast) | {
        "context": "",
        "run_id": "",
    }


def test_adding_an_arm_keeps_the_ids_of_the_ast_runs():
    alone = plan_runs(_manifest())
    both = plan_runs(_manifest(contexts=["ast", "none"]))

    assert alone[0].run_id == next(plan.run_id for plan in both if plan.context == "ast")


@pytest.mark.parametrize("contexts", [[], ["hybrid"], ["none", "none"]])
def test_manifest_rejects_invalid_arms(tmp_path, contexts):
    path = _write_manifest(tmp_path, _data(contexts=contexts))

    with pytest.raises(ManifestValidationError, match=r"matrix\.contexts"):
        load_manifest(path)


def test_none_cannot_use_repair_because_compiler_errors_quote_other_files(tmp_path):
    path = _write_manifest(tmp_path, _data(contexts=["none", "ast"], repair_attempts=1))

    with pytest.raises(ManifestValidationError, match="repair_attempts"):
        load_manifest(path)


# --- End to end with a fake model -------------------------------------------


def test_both_arms_share_everything_except_the_context(project, tmp_path, monkeypatch):
    configs, prompts, evaluations = [], [], []

    class FakeClient:
        def __init__(self, config):
            configs.append(config)

        def generate_test(self, code, context):
            prompts.append((code, context))
            return "class PriceServiceTest {}"

    def fake_evaluation(run_dir, eval_config, project_root, generation_result=None, java_file=None):
        evaluations.append((eval_config, project_root, java_file, generation_result.output_fixes))
        return EvalMetrics(compile_pass=True, test_pass=True)

    monkeypatch.setattr("llm.client_new.LLMClient", FakeClient)
    monkeypatch.setattr("benchmark.evaluator.evaluate_run", fake_evaluation)
    # The real timeout needs SIGALRM, which Windows does not have.
    monkeypatch.setattr(runner, "_run_with_timeout", lambda func, timeout, *a, **k: func(*a, **k))
    manifest = _manifest(project, contexts=["none", "ast"])

    results = [
        execute_run(plan, tmp_path / "out", eval_config=manifest.evaluation)
        for plan in plan_runs(manifest)
    ]

    assert [(r.status, r.context) for r in results] == [("ok", "none"), ("ok", "ast")]
    assert configs[0] == configs[1]
    assert evaluations[0] == evaluations[1]
    assert evaluations[0][3] == ["package"]
    (none_code, none_context), (ast_code, ast_context) = prompts
    assert none_code == ast_code
    assert "taxFor" not in none_context
    assert ast_context.startswith(none_context)
    assert "public int taxFor(int amount);" in ast_context
    for result in results:
        saved = json.loads((tmp_path / "out" / result.run_id / "result.json").read_text())
        assert saved["context"] == saved["config_snapshot"]["context"] == result.context


# --- Results and reports ----------------------------------------------------


def _result(context: str | None, coverage: float) -> RunResult:
    return RunResult(
        run_id=f"run_{context}",
        status="ok",
        latency_ms=1000,
        metrics=EvalMetrics(compile_pass=True, test_pass=True, coverage_pct=coverage),
        output_path="",
        provider="nvidia",
        model="m",
        dataset_id="svc",
        trial=1,
        config_snapshot={"context": context} if context else {},
    )


def test_results_saved_before_the_arms_existed_are_ast():
    assert RunResult.from_dict({"run_id": "old"}).context == "ast"


def test_context_survives_a_round_trip():
    assert RunResult.from_dict(_result("none", 1.0).to_dict()).context == "none"


def test_reports_never_pool_the_arms(tmp_path):
    results = [_result("none", 40.0), _result("ast", 80.0)]

    bundle = build_report(results, _manifest(contexts=["none", "ast"]), tmp_path)
    rankings = json.loads(bundle.summary_path.read_text(encoding="utf-8"))["rankings"]
    with export_thesis_metrics_csv(results, tmp_path).open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    assert {r["context"]: r["avg_coverage_pct"] for r in rankings} == {"none": 40.0, "ast": 80.0}
    assert {r["context"]: r["coverage_pct"] for r in rows} == {"none": "40.00", "ast": "80.00"}
    report = bundle.report_path.read_text(encoding="utf-8")
    assert "| nvidia | m | none |" in report
    assert "| nvidia | m | ast |" in report


def test_random_cannot_use_repair_either(tmp_path):
    data = _data(contexts=["random", "ast"])
    data["run"] = {**data.get("run", {}), "repair_attempts": 1}

    with pytest.raises(ManifestValidationError, match="random"):
        load_manifest(_write_manifest(tmp_path, data))


def test_each_trial_of_the_random_arm_is_a_different_run():
    plans = plan_runs(_manifest(contexts=["none", "random", "ast"]))

    assert [plan.context for plan in plans[:3]] == ["none", "random", "ast"]
    assert len({plan.run_id for plan in plans}) == len(plans)
