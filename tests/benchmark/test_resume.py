"""Restarting a benchmark must not pay for finished calls again."""
# ruff: noqa: F811  (imported pytest fixtures are redefined as arguments)

from __future__ import annotations

import json
import shutil
from types import SimpleNamespace

import pytest
from test_timeout import FIXTURE, provider  # noqa: F401  (pytest fixture)

from benchmark import records
from benchmark.planner import plan_runs
from benchmark.runner import ResumeMismatchError, execute_runs
from benchmark.schemas import BenchmarkManifest
from benchmark.types import EvalMetrics
from llm.evidence import describe_response
from orchestration.benchmark import run_benchmark_mode

SOURCES = "src/main/java/com/example/smoke"


@pytest.fixture
def project(tmp_path):
    return shutil.copytree(FIXTURE, tmp_path / "project")


@pytest.fixture
def evaluations(monkeypatch):
    """Replace Maven with a passing evaluation and count how often it runs."""
    calls = []

    def evaluate(run_dir, *args, **kwargs):
        calls.append(run_dir)
        return EvalMetrics(compile_pass=True, test_pass=True)

    monkeypatch.setattr("benchmark.evaluator.evaluate_run", evaluate)
    monkeypatch.setattr("benchmark.isolation.check_baseline", lambda *args: None)
    return calls


def _manifest(project, **run):
    return BenchmarkManifest.model_validate(
        {
            "manifest_version": 1,
            "project_root": str(project),
            "dataset": [
                {"id": name, "java_file": f"{SOURCES}/{name}.java"}
                for name in ("PriceService", "TaxPolicy")
            ],
            "matrix": {"providers": [{"name": "openrouter", "model": "fake/model"}]},
            "run": run,
            "evaluation": {"compile_cmd": "mvn test-compile", "test_cmd": "mvn test"},
        }
    )


def _run(project, out, **run):
    manifest = _manifest(project, **run)
    return execute_runs(plan_runs(manifest), out, eval_config=manifest.evaluation)


def _saved(out, result):
    return json.loads((out / result.run_id / "result.json").read_text(encoding="utf-8"))


# --- Resume -----------------------------------------------------------------


def test_the_same_command_reuses_finished_runs(provider, project, evaluations, tmp_path):
    first = _run(project, tmp_path / "out")
    second = _run(project, tmp_path / "out")

    assert provider.requests == 2
    assert len(evaluations) == 2
    assert [r.reused for r in first] == [False, False]
    assert [r.reused for r in second] == [True, True]
    assert [r.run_id for r in second] == [r.run_id for r in first]


def test_only_environment_failures_are_repeated(provider, project, evaluations, tmp_path):
    out = tmp_path / "out"
    provider.status = 401
    first = _run(project, out)
    provider.status = 200

    second = _run(project, out)

    assert [r.status for r in second] == ["ok", "ok"]
    assert provider.requests == 4
    old = json.loads((out / first[0].run_id / "result.previous-1.json").read_text())
    assert old["metrics"]["failure_type"] == "environment_failure"
    # Both calls stay on record, because both reached the provider.
    assert [call["error"] is None for call in _saved(out, second[0])["calls"]] == [False, True]


def test_a_cut_off_result_counts_as_missing(provider, project, evaluations, tmp_path):
    out = tmp_path / "out"
    first = _run(project, out)
    (out / first[0].run_id / "result.json").write_text('{"run_id": "run_', encoding="utf-8")
    (out / first[1].run_id / "result.json").write_bytes(b"\0" * 64)
    for call_file in (out / first[1].run_id).glob("*_1.*"):
        call_file.unlink()

    second = _run(project, out)

    assert [r.status for r in second] == ["ok", "ok"]
    assert provider.requests == 3  # the first run had its reply on disk
    assert len(evaluations) == 4


def test_a_crash_during_evaluation_keeps_the_paid_reply(provider, project, monkeypatch, tmp_path):
    def power_cut(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("benchmark.isolation.check_baseline", lambda *args: None)
    monkeypatch.setattr("benchmark.evaluator.evaluate_run", power_cut)
    with pytest.raises(KeyboardInterrupt):
        _run(project, tmp_path / "out")
    passing = EvalMetrics(compile_pass=True, test_pass=True)
    monkeypatch.setattr("benchmark.evaluator.evaluate_run", lambda *a, **k: passing)

    results = _run(project, tmp_path / "out")

    assert [r.status for r in results] == ["ok", "ok"]
    assert provider.requests == 2
    assert len(results[0].calls) == 1


def test_a_reply_without_java_is_not_requested_again(provider, project, evaluations, tmp_path):
    provider.reply = "I cannot do that."
    _run(project, tmp_path / "out")

    results = _run(project, tmp_path / "out")

    assert provider.requests == 2
    assert [r.reused for r in results] == [True, True]


@pytest.mark.parametrize("change", ["seed", "timeout_seconds", "temperature", "class source"])
def test_a_different_configuration_stops_before_any_call(
    provider, project, evaluations, monkeypatch, tmp_path, change
):
    out = tmp_path / "out"
    first = _run(project, out)
    before = [(out / r.run_id / "result.json").read_bytes() for r in first]
    run = {}
    if change in ("seed", "timeout_seconds"):
        run = {change: 7}
    elif change == "temperature":
        monkeypatch.setattr("orchestration.generator.DEFAULT_LLM_TEMPERATURE", 0.9)
    else:
        source = project / SOURCES / "TaxPolicy.java"
        source.write_text(source.read_text().replace("/ 10", "/ 20"))
    # A missing run must not be generated either.
    (out / first[0].run_id / "result.json").unlink()

    with pytest.raises(ResumeMismatchError) as error:
        _run(project, out, **run)

    assert first[1].run_id in str(error.value)
    assert provider.requests == 2
    assert (out / first[1].run_id / "result.json").read_bytes() == before[1]


def test_a_failed_write_leaves_the_old_file(monkeypatch, tmp_path):
    path = tmp_path / "result.json"
    records.write_atomic(path, "old")

    def fail(*args):
        raise OSError("power cut")

    monkeypatch.setattr(records.os, "replace", fail)
    with pytest.raises(OSError, match="power cut"):
        records.write_atomic(path, "new")

    assert path.read_text() == "old"


def test_the_command_line_stops_with_the_message(monkeypatch, project, tmp_path, capsys):
    def mismatch(*args, **kwargs):
        raise ResumeMismatchError("seed differs")

    monkeypatch.setattr("benchmark.runner.execute_runs", mismatch)
    monkeypatch.setattr("benchmark.manifest.validate_manifest_preflight", lambda manifest: [])
    path = tmp_path / "manifest.json"
    path.write_text(_manifest(project).model_dump_json(exclude_none=True), encoding="utf-8")

    assert run_benchmark_mode(str(path), str(tmp_path / "out")) == 1

    assert "seed differs" in capsys.readouterr().err
    assert not (tmp_path / "out" / "results.json").exists()


# --- Evidence of each call --------------------------------------------------


def test_each_call_records_what_the_provider_returned(provider, project, evaluations, tmp_path):
    provider.extra = {
        "id": "gen-1",
        "model": "fake/model-0125",
        "provider": "SomeHost",
        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18, "cost": 0.5},
    }
    out = tmp_path / "out"

    result = _run(project, out)[0]

    [call] = _saved(out, result)["calls"]
    assert (call["input_tokens"], call["output_tokens"]) == (11, 7)
    assert call["finish_reason"] == "stop"
    assert (call["model"], call["host"], call["response_id"]) == (
        "fake/model-0125",
        "SomeHost",
        "gen-1",
    )
    assert call["usage"]["cost"] == 0.5
    assert (out / result.run_id / call["reply_file"]).read_text() == provider.reply


def test_unreported_values_are_null(provider, project, evaluations, tmp_path):
    [call] = _run(project, tmp_path / "out")[0].calls

    for field in ("input_tokens", "output_tokens", "model", "host", "response_id", "usage"):
        assert call[field] is None, field


def test_a_failed_reply_keeps_its_evidence(provider, project, evaluations, tmp_path):
    provider.finish_reason = "error"
    provider.extra = {"usage": {"prompt_tokens": 11, "completion_tokens": 2, "total_tokens": 13}}
    out = tmp_path / "out"

    result = _run(project, out)[0]

    [call] = result.calls
    assert result.metrics.failure_type == "environment_failure"
    assert (call["output_tokens"], call["finish_reason"]) == (2, "error")
    assert "could not finish" in call["error"]
    assert (out / result.run_id / call["reply_file"]).read_text() == provider.reply


def test_anthropic_and_gemini_replies_are_described():
    anthropic = SimpleNamespace(
        id="msg_1",
        model="claude",
        stop_reason="max_tokens",
        content=[SimpleNamespace(text="partial")],
        usage=SimpleNamespace(input_tokens=3, output_tokens=4),
    )
    gemini = SimpleNamespace(
        response_id="r1",
        model_version="gemini-x",
        candidates=[SimpleNamespace(finish_reason=SimpleNamespace(value="MAX_TOKENS"))],
        usage_metadata=SimpleNamespace(prompt_token_count=5, candidates_token_count=None),
        text="partial",
    )

    a, g = describe_response(anthropic), describe_response(gemini)

    assert (a["input_tokens"], a["output_tokens"], a["finish_reason"]) == (3, 4, "max_tokens")
    assert (g["input_tokens"], g["output_tokens"], g["finish_reason"]) == (5, None, "MAX_TOKENS")
    assert (g["model"], g["host"], g["reply"]) == ("gemini-x", None, "partial")


# The steps in docs/benchmarks/context-arms/README.md, "Evaluate again without paying".
def test_corrected_commands_can_reuse_the_saved_replies(provider, project, evaluations, tmp_path):
    out = tmp_path / "out"
    first = _run(project, out)
    manifest = _manifest(project)
    manifest.evaluation.test_cmd = "mvn test -Pfixed"
    with pytest.raises(ResumeMismatchError, match="evaluation"):
        execute_runs(plan_runs(manifest), out, eval_config=manifest.evaluation)
    for run in first:
        (out / run.run_id / "result.json").rename(out / run.run_id / "result.before-fix.json")

    second = execute_runs(plan_runs(manifest), out, eval_config=manifest.evaluation)

    assert provider.requests == 2
    assert len(evaluations) == 4
    assert [r.calls for r in second] == [r.calls for r in first]
