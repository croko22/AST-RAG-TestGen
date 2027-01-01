"""Benchmark evaluator: one evaluation path for generated Java tests.

Compiles, runs and measures one generated test in an isolated copy of its
project. The benchmark runner and the MCP server both cross this module.
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from benchmark.isolation import (
    build_dir,
    copy_without_human_tests,
    executed_test_count,
    is_maven_project,
    locate_target,
    runs_maven,
    select_only_test,
)
from benchmark.schemas import EvaluationConfig
from benchmark.types import EvalMetrics, PipelineTimings, RunResult
from postproc._runner import CommandResult, parse_test_totals, run_command, stage_test_file
from postproc.coverage import parse_coverage
from postproc.diagnostics import parse_javac_diagnostics, summarize_diagnostics
from postproc.pit_parser import parse_pit_report
from postproc.quality import QualityReport, assess_test_quality

if TYPE_CHECKING:
    from orchestration.generator import GenerationResult

_WARNING_LINE = re.compile(r"^\s*(?:\[WARNING\]|.+\.java:\d+(?::\d+)?:\s*warning:)", re.IGNORECASE)


@dataclass(slots=True)
class EvaluationCommands:
    """Commands used to evaluate one generated test; any may be omitted."""

    compile_cmd: str | None = None
    test_cmd: str | None = None
    coverage_cmd: str | None = None
    jacoco_path: str | None = "target/site/jacoco/jacoco.xml"
    pit_cmd: str | None = None
    pit_path: str | None = "target/pit-reports"
    run_pit: bool = False


@dataclass(slots=True)
class CompileOutcome:
    success: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ExecutionOutcome:
    """Result of running the generated tests."""

    success: bool
    passed: int = 0
    failed: int = 0
    errors: int = 0
    test_count: int = 0
    output: str = ""


@dataclass(slots=True)
class CoverageOutcome:
    line_pct: float | None = None
    branch_pct: float | None = None
    source: str | None = None
    reason: str | None = None


@dataclass(slots=True)
class EvaluationResult:
    """What evaluating one generated test file observed."""

    quality: QualityReport
    compile: CompileOutcome | None = None
    test_run: ExecutionOutcome | None = None
    coverage: CoverageOutcome = field(default_factory=CoverageOutcome)
    mutation_score_pct: float | None = None
    killed_mutations: int | None = None
    total_mutations: int | None = None
    failure_type: str | None = None
    failure_message: str | None = None
    failure_errors: list[str] = field(default_factory=list)
    timings: PipelineTimings = field(default_factory=PipelineTimings)
    generation_time_ms: int = 0

    def to_metrics(self) -> EvalMetrics:
        """Convert the evaluation into the record stored for a benchmark run."""
        compile_pass = bool(self.compile and self.compile.success)
        test_pass = compile_pass and bool(self.test_run and self.test_run.success)
        return EvalMetrics(
            compile_pass=compile_pass,
            test_pass=test_pass,
            coverage_pct=self.coverage.line_pct,
            branch_coverage_pct=self.coverage.branch_pct,
            coverage_source=self.coverage.source,
            coverage_reason=self.coverage.reason,
            mutation_score_pct=self.mutation_score_pct,
            killed_mutations=self.killed_mutations,
            total_mutations=self.total_mutations,
            failure_type=self.failure_type,
            failure_message=self.failure_message,
            generation_time_ms=self.generation_time_ms,
            assertion_count=self.quality.assertion_count,
            trivial_flag=self.quality.trivial_flag,
            test_count=self.quality.test_count,
            compile_errors=list(self.failure_errors),
            quality_score=self.quality.score / 100.0,
            timings=self.timings,
        )


def evaluate_test_file(
    test_file: Path | str,
    project_root: Path | str,
    commands: EvaluationCommands | EvaluationConfig,
    *,
    java_file: str | None = None,
    quality_threshold: float = 0.5,
    generation_result: GenerationResult | None = None,
) -> EvaluationResult:
    """Compile, run and measure one generated test in an isolated project copy.

    The project itself is never modified: when it is a Maven project its sources
    are copied without the human tests into a temporary directory, and every
    command runs there. Commands omitted from ``commands`` are skipped.

    Args:
        test_file: Generated test source file.
        project_root: Root directory of the Java project.
        commands: Commands to run; any of compile, test or coverage may be omitted.
        java_file: Class under test, relative to project_root. Selects the Maven
            module and limits coverage and mutation to that class.
        quality_threshold: Minimum heuristic quality score (0..1) for a test.
        generation_result: Optional generation result with per-step timings.

    Returns:
        EvaluationResult with compile, test run, coverage, mutation and quality outcomes.
    """
    test_path = Path(test_file)
    test_content = test_path.read_text(encoding="utf-8")
    result = EvaluationResult(
        quality=assess_test_quality(test_content, quality_threshold),
        timings=_extract_timings(generation_result),
        generation_time_ms=_generation_time_ms(generation_result),
    )

    has_commands = (
        commands.compile_cmd is not None
        or commands.test_cmd is not None
        or commands.coverage_cmd is not None
        or commands.pit_cmd is not None
        or commands.run_pit
    )
    if not has_commands:
        result.coverage = CoverageOutcome(reason="coverage_cmd_not_configured")
        return result

    temp_test_dir: tempfile.TemporaryDirectory | None = None
    try:
        temp_test_dir = tempfile.TemporaryDirectory(prefix="eval_tests_")
        temp_path = Path(temp_test_dir.name)

        project_root_path = Path(project_root)
        target = locate_target(java_file)
        is_maven = is_maven_project(project_root_path, target)
        if is_maven:
            copy_without_human_tests(project_root_path, temp_path)

        module_path = temp_path / target.module
        staged_test = stage_test_file(test_path, module_path)
        work_dir = build_dir(temp_path, target)
        test_sources = module_path / "src" / "test" / "java"
        test_class = ".".join(staged_test.relative_to(test_sources).with_suffix("").parts)

        if commands.compile_cmd is not None:
            compile_result = run_command(commands.compile_cmd, work_dir)
            combined_output = _combine_output(compile_result)
            warnings = _warning_lines(combined_output)
            if not compile_result.success:
                compile_errors, failure_message = _compile_failure(combined_output)
                result.compile = CompileOutcome(
                    success=False, errors=compile_errors, warnings=warnings
                )
                result.failure_type = "compile_failed"
                result.failure_message = failure_message
                result.failure_errors = compile_errors
                return result
            result.compile = CompileOutcome(success=True, warnings=warnings)

        if commands.test_cmd is not None:
            test_result = run_command(select_only_test(commands.test_cmd, test_path.stem), work_dir)
            combined_output = _combine_output(test_result)
            passed, failed, errors = parse_test_totals(combined_output)
            execution = ExecutionOutcome(
                success=test_result.success,
                passed=passed,
                failed=failed,
                errors=errors,
                test_count=passed + failed + errors,
                output=combined_output.strip(),
            )
            result.test_run = execution
            if not test_result.success:
                test_errors = _error_lines(combined_output)
                result.failure_type = "test_failed"
                result.failure_message = (
                    "\n".join(test_errors) or combined_output.strip()[:500] or "Tests failed"
                )
                result.failure_errors = test_errors
                return result
            if (
                is_maven
                and runs_maven(commands.test_cmd)
                and not executed_test_count(module_path, test_class)
            ):
                execution.success = False
                result.failure_type = "no_tests_run"
                result.failure_message = f"The test command succeeded without running {test_class}"
                return result

        if commands.coverage_cmd and commands.test_cmd is None:
            result.coverage = CoverageOutcome(reason="tests_not_configured")
        elif commands.coverage_cmd:
            coverage_result = run_command(
                select_only_test(commands.coverage_cmd, test_path.stem), work_dir
            )
            result.coverage = _extract_coverage(
                project_path=module_path,
                coverage_stdout=coverage_result.stdout,
                jacoco_path=commands.jacoco_path,
                class_name=target.class_name,
            )
        else:
            result.coverage = CoverageOutcome(reason="coverage_cmd_not_configured")

        if commands.run_pit or commands.pit_cmd:
            pit_cmd = _select_pit_target(commands.pit_cmd, target.class_name, test_class)
            if pit_cmd:
                run_command(pit_cmd, work_dir)
            pit_report_dir = module_path / (commands.pit_path or "target/pit-reports")
            pit_data = parse_pit_report(str(pit_report_dir), class_name=target.class_name)
            if pit_data is not None:
                result.mutation_score_pct = pit_data.get("mutation_score_pct")
                result.killed_mutations = pit_data.get("killed_mutations")
                result.total_mutations = pit_data.get("total_mutations")

        return result
    finally:
        if temp_test_dir is not None:
            try:
                temp_test_dir.cleanup()
            except Exception:
                pass


def evaluate_run(
    run_dir: Path | str,
    eval_config: EvaluationConfig,
    project_root: Path | str,
    generation_result: GenerationResult | None = None,
    java_file: str | None = None,
) -> EvalMetrics:
    """
    Execute evaluation commands for a generated test run.

    The project's own tests are not part of the evaluation.

    Args:
        run_dir: Directory containing the generated test file
        eval_config: Evaluation commands from manifest
        project_root: Root directory of the Java project
        generation_result: Optional generation result with per-step timings
        java_file: Class under test, relative to project_root. Selects the Maven
            module and limits coverage and mutation to that class.

    Returns:
        EvalMetrics with compile_pass, test_pass, coverage_pct, and failure info
    """
    run_path = Path(run_dir)

    test_files = list(run_path.glob("*.java"))
    if not test_files:
        return EvalMetrics(
            compile_pass=False,
            test_pass=False,
            failure_type="error",
            failure_message="No test file found in run directory",
        )

    return evaluate_test_file(
        test_files[0],
        project_root,
        eval_config,
        java_file=java_file,
        generation_result=generation_result,
    ).to_metrics()


def _select_pit_target(command: str | None, class_name: str | None, test_class: str) -> str | None:
    """Fill ``{class}`` and ``{test}``. Without a class, PIT would mutate the whole project."""
    if command is None or ("{class}" in command and class_name is None):
        return None
    return command.replace("{class}", class_name or "").replace("{test}", test_class)


def _compile_failure(combined_output: str) -> tuple[list[str], str]:
    """Return structured compile errors and the best failure summary for the prompt."""
    diagnostics = parse_javac_diagnostics(combined_output)
    compile_errors = [diagnostic.format() for diagnostic in diagnostics]
    if not compile_errors:
        compile_errors = _error_lines(combined_output)
    failure_message = (
        summarize_diagnostics(diagnostics)
        or "\n".join(_error_lines(combined_output))
        or combined_output.strip()[:500]
        or "Compilation failed"
    )
    return compile_errors, failure_message


def _extract_timings(generation_result: GenerationResult | None) -> PipelineTimings:
    if generation_result is None or not hasattr(generation_result, "timings"):
        return PipelineTimings()
    t = generation_result.timings
    return PipelineTimings(
        parse_ms=t.get("parse_ms", 0),
        retrieval_ms=t.get("retrieval_ms", 0),
        prompt_ms=t.get("prompt_ms", 0),
        llm_ms=t.get("llm_ms", 0),
        postproc_ms=t.get("postproc_ms", 0),
    )


def _generation_time_ms(generation_result: GenerationResult | None) -> int:
    if generation_result is not None and hasattr(generation_result, "timings"):
        return sum(generation_result.timings.values())
    return 0


def _extract_coverage(
    project_path: Path,
    coverage_stdout: str,
    jacoco_path: str | None = None,
    class_name: str | None = None,
) -> CoverageOutcome:
    jacoco_xml_path = _find_jacoco_xml(project_path, jacoco_path)
    if jacoco_xml_path is not None:
        cov = parse_coverage(jacoco_xml_path, class_name)
        if cov.line_pct is not None:
            return CoverageOutcome(
                line_pct=cov.line_pct, branch_pct=cov.branch_pct, source="jacoco_xml"
            )
        if class_name is not None:
            return CoverageOutcome(reason="target_class_not_in_report")

    if class_name is not None:
        # Percentages printed by a build cannot be attributed to one class.
        return CoverageOutcome(reason="coverage_unavailable")

    fallback = _extract_coverage_from_stdout(coverage_stdout)
    if fallback is not None:
        return CoverageOutcome(line_pct=fallback, source="stdout_regex")

    return CoverageOutcome(reason="coverage_unavailable")


def _find_jacoco_xml(
    project_path: Path,
    jacoco_path: str | None = None,
) -> Path | None:
    if jacoco_path is None:
        jacoco_path = "target/site/jacoco/jacoco.xml"

    candidates = [
        project_path / jacoco_path,
        project_path / "target" / "site" / "jacoco" / "jacoco.xml",
        project_path / "jacoco.xml",
        project_path / "target" / "jacoco.xml",
    ]
    for path in candidates:
        if path.exists():
            return path
    return None


def _extract_coverage_from_stdout(output: str) -> float | None:
    output_lower = output.lower()

    labeled_match = re.search(
        r"(?:instruction|line|branch|class)?\s*coverage[:\s]+(\d+(?:\.\d+)?)\s*%?",
        output_lower,
    )
    if labeled_match:
        return _bounded_percent(float(labeled_match.group(1)))

    simple_pct_match = re.search(r"(\d+(?:\.\d+)?)\s*%", output)
    if simple_pct_match:
        return _bounded_percent(float(simple_pct_match.group(1)))

    return None


def _bounded_percent(value: float) -> float | None:
    if 0.0 <= value <= 100.0:
        return value
    return None


def _combine_output(result: CommandResult) -> str:
    """Join stdout and stderr, since Maven/javac emit errors on both streams."""
    parts = [part for part in (result.stdout, result.stderr) if part]
    return "\n".join(parts)


def _error_lines(output: str, limit: int = 20) -> list[str]:
    """Extract compiler/test error lines from raw command output."""
    lines: list[str] = []
    for raw_line in output.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        lowered = stripped.lower()
        if stripped.startswith("[ERROR]") or lowered.startswith("error:") or " error:" in lowered:
            lines.append(stripped)
        if len(lines) >= limit:
            break
    return lines


def _warning_lines(output: str, limit: int = 20) -> list[str]:
    """Extract lines that javac or Maven mark as warnings."""
    lines: list[str] = []
    for raw_line in output.splitlines():
        stripped = raw_line.strip()
        if stripped and _WARNING_LINE.match(raw_line):
            lines.append(stripped)
        if len(lines) >= limit:
            break
    return lines


def merge_run_metrics(
    run_result: RunResult,
    eval_metrics: EvalMetrics,
) -> RunResult:
    run_result.metrics = eval_metrics
    return run_result
