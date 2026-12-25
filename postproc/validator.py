"""Test validator: compile, run, and coverage extraction for generated Java tests."""

from __future__ import annotations

import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from postproc._runner import classify_output, parse_test_totals, run_command, stage_test_file

_DEFAULT_TIMEOUT = 600


@dataclass(slots=True)
class CompileResult:
    success: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    returncode: int = -1


@dataclass(slots=True)
class TestRunResult:
    __test__ = False
    success: bool
    passed: int = 0
    failed: int = 0
    errors: int = 0
    test_count: int = 0
    output: str = ""
    returncode: int = -1


@dataclass(slots=True)
class CoverageResult:
    line_pct: float | None = None
    branch_pct: float | None = None
    missed_lines: int = 0
    missed_branches: int = 0
    covered_lines: int = 0
    covered_branches: int = 0


def validate_compilation(
    test_file: Path,
    project_path: Path,
    compile_cmd: str | None = None,
    timeout: int = _DEFAULT_TIMEOUT,
) -> CompileResult:
    if not test_file.exists():
        return CompileResult(success=False, errors=[f"Test file not found: {test_file}"])

    if compile_cmd is None:
        return CompileResult(success=False, errors=["No compile command configured"])

    temp_dir: tempfile.TemporaryDirectory | None = None
    try:
        temp_dir = tempfile.TemporaryDirectory(prefix="compile_")
        temp_path = Path(temp_dir.name)
        stage_test_file(test_file, temp_path)

        result = run_command(compile_cmd, temp_path, timeout)

        errors, warnings = classify_output(result.stderr)
        return CompileResult(
            success=result.success,
            errors=errors,
            warnings=warnings,
            returncode=result.returncode,
        )
    except Exception as e:
        return CompileResult(success=False, errors=[str(e)])
    finally:
        if temp_dir is not None:
            try:
                temp_dir.cleanup()
            except Exception:
                pass


def run_tests(
    test_file: Path,
    project_path: Path,
    test_cmd: str | None = None,
    timeout: int = _DEFAULT_TIMEOUT,
) -> TestRunResult:
    if not test_file.exists():
        return TestRunResult(success=False, output=f"Test file not found: {test_file}")

    if test_cmd is None:
        return TestRunResult(success=False, output="No test command configured")

    temp_dir: tempfile.TemporaryDirectory | None = None
    try:
        temp_dir = tempfile.TemporaryDirectory(prefix="runtest_")
        temp_path = Path(temp_dir.name)
        stage_test_file(test_file, temp_path)

        result = run_command(test_cmd, temp_path, timeout)
        combined_output = (result.stdout or "") + "\n" + (result.stderr or "")
        passed, failed, errors = parse_test_totals(combined_output)
        test_count = passed + failed + errors

        return TestRunResult(
            success=result.success,
            passed=passed,
            failed=failed,
            errors=errors,
            test_count=test_count,
            output=combined_output.strip(),
            returncode=result.returncode,
        )
    except Exception as e:
        return TestRunResult(success=False, output=str(e))
    finally:
        if temp_dir is not None:
            try:
                temp_dir.cleanup()
            except Exception:
                pass


def parse_coverage(jacoco_xml: Path, class_name: str | None = None) -> CoverageResult:
    """Read JaCoCo totals for the project, or for one class and its nested classes."""
    if not jacoco_xml.exists():
        return CoverageResult()

    try:
        root = ET.fromstring(jacoco_xml.read_text(encoding="utf-8"))
    except (ET.ParseError, OSError, UnicodeDecodeError):
        return CoverageResult()

    scopes = [root] if class_name is None else _class_elements(root, class_name)
    line_pct, missed_lines, covered_lines = _extract_counter(scopes, "LINE")
    branch_pct, missed_branches, covered_branches = _extract_counter(scopes, "BRANCH")

    return CoverageResult(
        line_pct=line_pct,
        branch_pct=branch_pct,
        missed_lines=missed_lines,
        missed_branches=missed_branches,
        covered_lines=covered_lines,
        covered_branches=covered_branches,
    )


def _class_elements(root: ET.Element, class_name: str) -> list[ET.Element]:
    path = class_name.replace(".", "/")
    return [
        element
        for element in root.iter("class")
        if element.get("name") == path or element.get("name", "").startswith(f"{path}$")
    ]


def _extract_counter(scopes: list[ET.Element], counter_type: str) -> tuple[float | None, int, int]:
    """Sum the counters that belong directly to each scope, not to its children."""
    missed = covered = 0
    for scope in scopes:
        for counter in scope.findall("counter"):
            if counter.get("type") != counter_type:
                continue
            try:
                missed += int(counter.get("missed", "0"))
                covered += int(counter.get("covered", "0"))
            except ValueError:
                return None, 0, 0

    total = missed + covered
    if total <= 0:
        return None, missed, covered
    return (covered / total) * 100.0, missed, covered
