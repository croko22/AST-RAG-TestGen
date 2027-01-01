"""Benchmark runner: orchestrates execution of planned runs."""

from __future__ import annotations

import hashlib
import json
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from benchmark.records import (
    RecordingClient,
    archive_result,
    load_calls,
    read_result,
    write_atomic,
)
from benchmark.schemas import EvaluationConfig
from benchmark.types import EvalMetrics, RunPlan, RunResult
from postproc._runner import record_timeouts

# Timeout errors of the OpenAI and Anthropic clients, and of httpx (used by Gemini).
_CLIENT_TIMEOUTS = {"APITimeoutError", "TimeoutException"}


class ModelTimeoutError(Exception):
    """Raised when the model request exceeds its timeout."""


# A result saved with another value for one of these is not the run that is planned.
_IGNORED_IN_RESUME = {"retry_count"}  # It does not change a finished run.
# Saved calls this run already consumed. See RecordingClient.
_USED_CALLS: ContextVar[set[int] | None] = ContextVar("used_calls", default=None)


class ResumeMismatchError(Exception):
    """Raised before any call when saved results belong to another configuration."""


class RunExecutionError(Exception):
    """Raised when a run fails unexpectedly."""

    def __init__(self, run_id: str, message: str) -> None:
        self.run_id = run_id
        self.message = message
        super().__init__(f"Run {run_id} failed: {message}")


def _create_run_workspace(base_output_dir: Path, run_id: str) -> Path:
    """Create an isolated workspace directory for a run."""
    run_dir = base_output_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def _write_run_result(run_dir: Path, result: RunResult) -> None:
    result_path = run_dir / "result.json"
    write_atomic(result_path, json.dumps(result.to_dict(), indent=2))


def _execute_generation(
    plan: RunPlan,
    output_dir: Path,
    feedback_context: str | None = None,
) -> tuple[str, int, Any]:
    from pathlib import Path

    from orchestration.generator import generate_test_for_file

    java_file = plan.java_file
    project_path = plan.project_root

    full_java_path = str(Path(project_path) / java_file)

    start_time = time.monotonic()

    used = _USED_CALLS.get()
    client = RecordingClient(_model_client(plan), Path(output_dir), set() if used is None else used)
    result = generate_test_for_file(
        java_file_path=full_java_path,
        java_project_path=project_path,
        output_dir=str(output_dir),
        max_dependencies=plan.max_dependencies,
        llm_provider=plan.provider,
        llm_model=plan.model,
        feedback_context=feedback_context,
        context=plan.context,
        llm_client=client,
    )

    end_time = time.monotonic()
    latency_ms = int((end_time - start_time) * 1000)
    # A saved reply took its time in an earlier invocation.
    latency_ms += client.replayed_ms
    if client.replayed_ms:
        result.timings["llm_ms"] = client.replayed_ms

    return str(result.output_path), latency_ms, result


def _model_client(plan: RunPlan) -> Any:
    """Create the generator's usual client, with the run's request timeout and retries."""
    from llm.client_new import LLMClient, LLMConfig
    from orchestration.generator import DEFAULT_LLM_MAX_TOKENS, DEFAULT_LLM_TEMPERATURE

    client = LLMClient(
        LLMConfig(
            provider=plan.provider,
            model=plan.model,
            temperature=DEFAULT_LLM_TEMPERATURE,
            max_tokens=DEFAULT_LLM_MAX_TOKENS,
        )
    )
    adapter = getattr(client, "adapter", None)  # Fake clients have none.
    if adapter is not None:
        _limit_requests(adapter, plan)
    return client


def _limit_requests(adapter: Any, plan: RunPlan) -> None:
    """Set ``timeout_seconds`` and ``retry_count`` on the provider's own client."""
    if plan.provider.lower() in ("gemini", "google"):
        from google import genai
        from google.genai import types

        options = types.HttpOptions(
            timeout=plan.timeout_seconds * 1000,
            retry_options=types.HttpRetryOptions(attempts=plan.retry_count + 1),
        )
        adapter.client = genai.Client(api_key=adapter.config.api_key, http_options=options)
    else:
        adapter.client = adapter.client.with_options(
            timeout=plan.timeout_seconds, max_retries=plan.retry_count
        )


def _is_client_timeout(error: Exception) -> bool:
    return any(base.__name__ in _CLIENT_TIMEOUTS for base in type(error).__mro__)


def _failure_type(error: Exception) -> str:
    """A reply without Java is the model's failure. Anything else is infrastructure."""
    from core.java_output import GenerationError

    return "error" if isinstance(error, GenerationError) else "environment_failure"


def _evaluate(
    plan: RunPlan, run_dir: Path, eval_config: EvaluationConfig, generation_result: Any
) -> EvalMetrics:
    """Evaluate one attempt and record a command timeout as what it is."""
    from benchmark.evaluator import evaluate_run

    with record_timeouts() as timeouts:
        metrics = evaluate_run(
            run_dir,
            eval_config,
            plan.project_root,
            generation_result=generation_result,
            java_file=plan.java_file,
        )
    if not timeouts:
        return metrics

    if metrics.failure_type == "compile_failed":
        # The build stalled before the test ran, so this says nothing about the model.
        metrics.failure_type = "environment_failure"
        metrics.compile_errors = []
        metrics.failure_message = timeouts[0]
    elif metrics.failure_type == "test_failed":
        # The same build just worked, so the generated test is what did not finish.
        metrics.failure_type = "timeout"
        metrics.failure_message = timeouts[0]
    return metrics


def _attempt_rank(metrics: EvalMetrics) -> tuple[int, int, int, int]:
    """Rank attempts so the most useful one survives (higher is better)."""
    return (
        1 if metrics.compile_pass else 0,
        1 if metrics.test_pass else 0,
        -len(metrics.compile_errors),
        metrics.assertion_count,
    )


def _error_signature(metrics: EvalMetrics) -> tuple[str, ...] | None:
    """Stable signature of compile errors, used to detect stalled repair loops."""
    if not metrics.compile_errors:
        return None
    return tuple(sorted(metrics.compile_errors))


def _build_repair_feedback(metrics: EvalMetrics, limit: int = 10) -> str:
    """Build feedback text from structured compiler errors for the next attempt."""
    errors = metrics.compile_errors[:limit]
    if errors:
        return "\n".join(f"- {error}" for error in errors)
    return metrics.failure_message or "Compilation failed without captured diagnostics."


def _restore_best_attempt(attempt: tuple[int, int, Any, EvalMetrics]) -> None:
    """Rewrite the best attempt's code to disk so artifacts match the result."""
    _, _, generation_result, _ = attempt
    code = getattr(generation_result, "test_code", None)
    output_path = getattr(generation_result, "output_path", None)
    if not code or not output_path:
        return
    try:
        Path(output_path).write_text(code, encoding="utf-8")
    except OSError:
        pass


def _execute_with_repair(
    plan: RunPlan,
    run_dir: Path,
    eval_config: EvaluationConfig | None,
    max_attempts: int,
) -> tuple[EvalMetrics, str, int]:
    """Generate, compile, and repair up to ``max_attempts`` times.

    On a compile failure the structured diagnostics are fed back into the next
    generation attempt. The loop stops early when an attempt compiles or when
    the diagnostics stop changing (no progress).

    Returns:
        Tuple of (best metrics, best output path, total latency across attempts).
    """
    from core.java_output import GenerationError

    attempts: list[tuple[int, int, Any, EvalMetrics]] = []
    feedback_context: str | None = None
    previous_signature: tuple[str, ...] | None = None

    for attempt in range(1, max_attempts + 1):
        try:
            _, latency_ms, generation_result = _execute_generation(plan, run_dir, feedback_context)
        except GenerationError:
            # A reply without Java uses up this attempt, not the whole run.
            if attempts or attempt < max_attempts:
                continue
            raise
        except Exception as error:
            if not _is_client_timeout(error):
                raise
            if attempts:
                break
            raise ModelTimeoutError from error

        if eval_config is None:
            metrics = EvalMetrics(compile_pass=True, test_pass=True, failure_type=None)
        else:
            metrics = _evaluate(plan, run_dir, eval_config, generation_result)

        metrics.attempt_count = attempt
        metrics.final_status = "success" if metrics.compile_pass else "failed"
        attempts.append((attempt, latency_ms, generation_result, metrics))

        # A command timeout would reach the model as repair feedback, so stop here.
        if metrics.compile_pass or metrics.failure_type == "environment_failure":
            break

        signature = _error_signature(metrics)
        if signature is not None and signature == previous_signature:
            break
        previous_signature = signature
        feedback_context = _build_repair_feedback(metrics)

    best = max(attempts, key=lambda entry: _attempt_rank(entry[3]))
    if best is not attempts[-1]:
        _restore_best_attempt(best)

    total_latency_ms = sum(entry[1] for entry in attempts)
    _, _, best_generation, best_metrics = best
    return best_metrics, best_generation.output_path, total_latency_ms


def _config_snapshot(
    plan: RunPlan, eval_config: EvaluationConfig | None, pipelines: dict[str, Any]
) -> dict[str, Any]:
    """Everything that decides the outcome of a run, saved with it and compared on resume."""
    from benchmark.dry_run import prompt_messages
    from benchmark.planner import get_run_config_snapshot
    from llm.client_new import LLMConfig
    from orchestration.generator import DEFAULT_LLM_MAX_TOKENS, DEFAULT_LLM_TEMPERATURE

    try:
        source = (Path(plan.project_root) / plan.java_file).read_bytes()
        source_sha256 = hashlib.sha256(source).hexdigest()
        messages = "\0".join(prompt_messages(plan, pipelines))
        prompt_sha256 = hashlib.sha256(messages.encode()).hexdigest()
    except Exception:  # The run itself reports why it cannot be built.
        source_sha256 = prompt_sha256 = None
    hosts = None
    if plan.provider == "openrouter":
        hosts = LLMConfig(provider=plan.provider, model=plan.model).provider_order
    return get_run_config_snapshot(plan) | {
        "temperature": DEFAULT_LLM_TEMPERATURE,
        "max_tokens": DEFAULT_LLM_MAX_TOKENS,
        "provider_order": hosts,
        "source_sha256": source_sha256,
        "prompt_sha256": prompt_sha256,
        "evaluation": eval_config.model_dump(mode="json") if eval_config else None,
    }


def execute_run(
    plan: RunPlan,
    base_output_dir: Path | str,
    dry_run: bool = False,
    eval_config: EvaluationConfig | None = None,
) -> RunResult:
    """
    Execute a single benchmark run.

    This function:
    1. Creates an isolated run workspace
    2. Attempts generation and evaluation, each with a timeout
    3. Writes incremental result for crash resilience
    4. Returns a RunResult envelope

    Args:
        plan: The run plan to execute
        base_output_dir: Base directory for all run outputs
        dry_run: If True, skip actual generation (for scaffold testing)

    Returns:
        RunResult with execution outcomes
    """
    from benchmark.planner import get_run_config_snapshot

    base_dir = Path(base_output_dir)
    run_dir = _create_run_workspace(base_dir, plan.run_id)

    if dry_run:
        config_snapshot = get_run_config_snapshot(plan)
    else:
        config_snapshot = _config_snapshot(plan, eval_config, {})

    if dry_run:
        return RunResult(
            run_id=plan.run_id,
            status="dry_run",
            latency_ms=0,
            metrics=EvalMetrics(compile_pass=False, test_pass=False),
            output_path=str(run_dir),
            provider=plan.provider,
            model=plan.model,
            dataset_id=plan.dataset_id,
            trial=plan.trial,
            config_snapshot=config_snapshot,
        )

    max_attempts = 1 + max(0, getattr(plan, "repair_attempts", 0))
    _USED_CALLS.set(set())

    try:
        metrics, output_path, latency_ms = _execute_with_repair(
            plan,
            run_dir,
            eval_config,
            max_attempts,
        )
        status = {None: "ok", "timeout": "timeout", "environment_failure": "error"}.get(
            metrics.failure_type, "failed"
        )

    except ModelTimeoutError:
        # The provider did not answer, so this is not a failed generation.
        latency_ms = plan.timeout_seconds * 1000
        metrics = EvalMetrics(
            compile_pass=False,
            test_pass=False,
            failure_type="environment_failure",
            failure_message=f"Model request exceeded the {plan.timeout_seconds}s timeout",
        )
        status = "timeout"
        output_path = str(run_dir)

    except Exception as e:
        latency_ms = 0
        metrics = EvalMetrics(
            compile_pass=False,
            test_pass=False,
            failure_type=_failure_type(e),
            failure_message=str(e),
        )
        status = "error"
        output_path = str(run_dir)

    result = RunResult(
        run_id=plan.run_id,
        status=status,
        latency_ms=latency_ms,
        metrics=metrics,
        output_path=output_path,
        provider=plan.provider,
        model=plan.model,
        dataset_id=plan.dataset_id,
        trial=plan.trial,
        config_snapshot=config_snapshot,
        calls=load_calls(run_dir),
    )

    _write_run_result(run_dir, result)

    return result


def _environment_failure(plan: RunPlan, base_output_dir: Path, message: str) -> RunResult:
    """Record a run that was not attempted because its project cannot run tests."""
    from benchmark.planner import get_run_config_snapshot

    run_dir = _create_run_workspace(base_output_dir, plan.run_id)
    result = RunResult(
        run_id=plan.run_id,
        status="error",
        latency_ms=0,
        metrics=EvalMetrics(
            compile_pass=False,
            test_pass=False,
            failure_type="environment_failure",
            failure_message=message,
            attempt_count=0,
            final_status="failed",
        ),
        output_path=str(run_dir),
        provider=plan.provider,
        model=plan.model,
        dataset_id=plan.dataset_id,
        trial=plan.trial,
        config_snapshot=get_run_config_snapshot(plan),
        calls=load_calls(run_dir),
    )
    _write_run_result(run_dir, result)
    return result


def _finished_runs(
    plans: list[RunPlan], base_output_dir: Path, eval_config: EvaluationConfig | None
) -> dict[str, RunResult]:
    """Load the runs that need no repeating: all except missing and infrastructure ones.

    Raises:
        ResumeMismatchError: If one of them was made with another configuration.
    """
    finished: dict[str, RunResult] = {}
    mismatches: list[str] = []
    pipelines: dict[str, Any] = {}
    for plan in plans:
        saved = read_result(base_output_dir / plan.run_id)
        if saved is None or saved.metrics.failure_type == "environment_failure":
            continue
        planned = json.loads(json.dumps(_config_snapshot(plan, eval_config, pipelines)))
        different = sorted(
            key
            for key in (planned.keys() | saved.config_snapshot.keys()) - _IGNORED_IN_RESUME
            if planned.get(key) != saved.config_snapshot.get(key)
        )
        if different:
            mismatches.append(f"  {plan.run_id} ({plan.dataset_id}): {', '.join(different)}")
        saved.reused = True
        finished[plan.run_id] = saved
    if mismatches:
        raise ResumeMismatchError(
            f"{base_output_dir} has results made with another configuration:\n"
            + "\n".join(mismatches)
            + "\nUse another --output folder, or restore the configuration. Nothing was changed."
        )
    return finished


def execute_runs(
    plans: list[RunPlan],
    base_output_dir: Path | str,
    dry_run: bool = False,
    eval_config: EvaluationConfig | None = None,
) -> list[RunResult]:
    """
    Execute multiple runs sequentially.

    Failed runs do not abort the full benchmark - each failure is captured
    in the result with appropriate status.

    Running again into the same folder resumes: finished runs are loaded, and only
    missing ones and ``environment_failure`` ones run again.

    Each project module is checked once before any LLM call. If it cannot run a
    trivial test, its runs are recorded as ``environment_failure``.

    Args:
        plans: List of run plans to execute
        base_output_dir: Base directory for all run outputs
        dry_run: If True, skip actual generation

    Returns:
        List of RunResult in same order as input plans

    Raises:
        ResumeMismatchError: Before any call, if a saved result does not match the plan.
    """
    from benchmark.isolation import check_baseline, locate_target

    results: list[RunResult] = []
    baselines: dict[tuple[str, str], str | None] = {}
    finished = {} if dry_run else _finished_runs(plans, Path(base_output_dir), eval_config)

    for plan in plans:
        if plan.run_id in finished:
            results.append(finished[plan.run_id])
            continue
        try:
            if not dry_run:
                archive_result(Path(base_output_dir) / plan.run_id)
            if eval_config is not None and not dry_run:
                key = (plan.project_root, locate_target(plan.java_file).module)
                if key not in baselines:
                    baselines[key] = check_baseline(plan.project_root, plan.java_file, eval_config)
                problem = baselines[key]
                if problem is not None:
                    results.append(_environment_failure(plan, Path(base_output_dir), problem))
                    continue

            result = execute_run(
                plan,
                base_output_dir,
                dry_run=dry_run,
                eval_config=eval_config,
            )
            results.append(result)
        except Exception as e:
            from benchmark.planner import get_run_config_snapshot

            config = get_run_config_snapshot(plan)
            results.append(
                RunResult(
                    run_id=plan.run_id,
                    status="error",
                    latency_ms=0,
                    metrics=EvalMetrics(
                        compile_pass=False,
                        test_pass=False,
                        failure_type=_failure_type(e),
                        failure_message=str(e),
                    ),
                    output_path="",
                    provider=plan.provider,
                    model=plan.model,
                    dataset_id=plan.dataset_id,
                    trial=plan.trial,
                    config_snapshot=config,
                )
            )

    return results
