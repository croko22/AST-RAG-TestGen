"""Internal benchmark runtime types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Self

from core.prompt_builder import DEFAULT_CONTEXT, ContextArm

PreflightSeverity = Literal["error", "warning"]
ProvenanceStatus = Literal["ok", "unavailable"]


@dataclass(slots=True)
class PipelineTimings:
    parse_ms: int = 0
    retrieval_ms: int = 0
    prompt_ms: int = 0
    llm_ms: int = 0
    postproc_ms: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "parse_ms": self.parse_ms,
            "retrieval_ms": self.retrieval_ms,
            "prompt_ms": self.prompt_ms,
            "llm_ms": self.llm_ms,
            "postproc_ms": self.postproc_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Self:
        data = data or {}
        return cls(
            parse_ms=data.get("parse_ms", 0),
            retrieval_ms=data.get("retrieval_ms", 0),
            prompt_ms=data.get("prompt_ms", 0),
            llm_ms=data.get("llm_ms", 0),
            postproc_ms=data.get("postproc_ms", 0),
        )


@dataclass(slots=True)
class EvalMetrics:
    """Evaluation outcomes collected after generation."""

    compile_pass: bool
    test_pass: bool | None
    coverage_pct: float | None = None
    branch_coverage_pct: float | None = None
    coverage_source: str | None = None
    coverage_reason: str | None = None
    mutation_score_pct: float | None = None
    killed_mutations: int | None = None
    total_mutations: int | None = None
    failure_type: str | None = None
    failure_message: str | None = None
    generation_time_ms: int = 0
    assertion_count: int = 0
    trivial_flag: bool = False
    test_count: int = 0
    attempt_count: int = 1
    compile_errors: list[str] = field(default_factory=list)
    final_status: str = "success"
    timings: PipelineTimings = field(default_factory=PipelineTimings)
    quality_score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "compile_pass": self.compile_pass,
            "test_pass": self.test_pass,
            "coverage_pct": self.coverage_pct,
            "branch_coverage_pct": self.branch_coverage_pct,
            "coverage_source": self.coverage_source,
            "coverage_reason": self.coverage_reason,
            "mutation_score_pct": self.mutation_score_pct,
            "killed_mutations": self.killed_mutations,
            "total_mutations": self.total_mutations,
            "failure_type": self.failure_type,
            "failure_message": self.failure_message,
            "generation_time_ms": self.generation_time_ms,
            "assertion_count": self.assertion_count,
            "trivial_flag": self.trivial_flag,
            "test_count": self.test_count,
            "attempt_count": self.attempt_count,
            "compile_errors": list(self.compile_errors),
            "final_status": self.final_status,
            "timings": self.timings.to_dict(),
            "quality_score": self.quality_score,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Self:
        data = data or {}
        return cls(
            compile_pass=data.get("compile_pass", False),
            # Older reports may omit test execution; None marks it as unrecorded.
            test_pass=data.get("test_pass"),
            coverage_pct=data.get("coverage_pct"),
            branch_coverage_pct=data.get("branch_coverage_pct"),
            coverage_source=data.get("coverage_source"),
            coverage_reason=data.get("coverage_reason"),
            mutation_score_pct=data.get("mutation_score_pct"),
            killed_mutations=data.get("killed_mutations"),
            total_mutations=data.get("total_mutations"),
            failure_type=data.get("failure_type"),
            failure_message=data.get("failure_message"),
            generation_time_ms=data.get("generation_time_ms", 0),
            assertion_count=data.get("assertion_count", 0),
            trivial_flag=data.get("trivial_flag", False),
            test_count=data.get("test_count", 0),
            attempt_count=data.get("attempt_count", 1),
            compile_errors=_compile_error_list(data.get("compile_errors")),
            final_status=data.get("final_status", "success"),
            timings=PipelineTimings.from_dict(data.get("timings")),
            quality_score=data.get("quality_score", 0.0),
        )


@dataclass(slots=True)
class PreflightFinding:
    """Structured manifest preflight finding."""

    code: str
    severity: PreflightSeverity
    manifest_path: str
    message: str
    remediation: str


@dataclass(slots=True)
class ProvenanceRecord:
    """Captured git provenance metadata for a dataset target."""

    repo_id: str
    repo_path: str
    requested_ref: str | None
    resolved_commit: str | None
    branch: str | None
    dirty: bool | None
    status: ProvenanceStatus
    reason: str | None
    captured_at: str


@dataclass(slots=True)
class RunPlan:
    """One planned benchmark run from matrix expansion."""

    run_id: str
    dataset_id: str
    java_file: str
    provider: str
    model: str
    trial: int
    seed: int
    max_dependencies: int
    timeout_seconds: int
    retry_count: int
    project_root: str
    repair_attempts: int = 0
    context: ContextArm = DEFAULT_CONTEXT


@dataclass(slots=True)
class RunResult:
    """Result envelope produced by a benchmark run."""

    run_id: str
    status: str
    latency_ms: int
    metrics: EvalMetrics
    output_path: str
    provider: str
    model: str
    dataset_id: str
    trial: int
    config_snapshot: dict[str, Any] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)  # One per model call
    reused: bool = False  # Loaded from an earlier invocation

    @property
    def context(self) -> str:
        """Context arm of the run. Runs saved before the arms existed used ``ast``."""
        snapshot = self.config_snapshot or {}
        return str(
            snapshot.get("context") or snapshot.get("retrieval_strategy") or DEFAULT_CONTEXT
        ).lower()

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "latency_ms": self.latency_ms,
            "metrics": self.metrics.to_dict(),
            "output_path": self.output_path,
            "provider": self.provider,
            "model": self.model,
            "dataset_id": self.dataset_id,
            "trial": self.trial,
            "context": self.context,
            "config_snapshot": self.config_snapshot,
            "calls": self.calls,
            "reused": self.reused,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            run_id=data["run_id"],
            status=data.get("status", "unknown"),
            latency_ms=data.get("latency_ms", 0),
            metrics=EvalMetrics.from_dict(data.get("metrics")),
            output_path=data.get("output_path", ""),
            provider=data.get("provider", "unknown"),
            model=data.get("model", "unknown"),
            dataset_id=data.get("dataset_id", "unknown"),
            trial=data.get("trial", 0),
            config_snapshot=data.get("config_snapshot") or {},
            calls=data.get("calls") or [],
            reused=data.get("reused", False),
        )


def _compile_error_list(value: Any) -> list[str]:
    """Normalize stored compiler errors, which older records saved as one string."""
    if isinstance(value, list):
        return [str(error) for error in value]
    if value:
        return [str(value)]
    return []
