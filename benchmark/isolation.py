"""Isolate a generated test from the project's own tests.

A run must measure only the generated test. Human test sources are left out of
the evaluation copy, including their helper classes: the model never sees them.
Everything else under ``src/test``, such as resources, is kept.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from benchmark.schemas import EvaluationConfig
from postproc._runner import run_command, stage_test_file

_MAIN_SOURCES = "src/main/java/"
_TEST_LANGUAGES = {"java", "kotlin", "groovy", "scala"}
_SOURCE_SUFFIXES = {".java", ".kt", ".groovy", ".scala"}
_TEST_SELECTOR = re.compile(r"-Dtest=\S+")

_CANARY_CLASS = "astrag.canary.BaselineCanaryTest"
_CANARY_SOURCE = """package astrag.canary;

import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

public class BaselineCanaryTest {
    @Test
    public void environmentRunsJUnit5() {
        assertTrue(true);
    }
}
"""


@dataclass(frozen=True, slots=True)
class Target:
    """Where the class under test lives inside the project."""

    module: str = "."
    class_name: str | None = None


def locate_target(java_file: str | None) -> Target:
    """Derive the Maven module and qualified class name from a source path."""
    path = (java_file or "").replace("\\", "/")
    prefix, separator, source = path.rpartition(_MAIN_SOURCES)
    if not separator or (prefix and not prefix.endswith("/")):
        return Target()
    return Target(
        module=prefix.rstrip("/") or ".",
        class_name=source.removesuffix(".java").replace("/", "."),
    )


def copy_without_human_tests(project_root: Path, destination: Path) -> None:
    """Copy a project without its test sources or previous build output."""

    def ignore(directory: str, names: list[str]) -> set[str]:
        ignored = {"target"} if "pom.xml" in names else set()
        if _is_test_source_dir(Path(directory).relative_to(project_root)):
            ignored |= {name for name in names if Path(name).suffix in _SOURCE_SUFFIXES}
        return ignored

    shutil.copytree(project_root, destination, dirs_exist_ok=True, ignore=ignore)


def _is_test_source_dir(relative: Path) -> bool:
    parts = relative.parts
    return any(
        parts[i : i + 2] == ("src", "test") and parts[i + 2] in _TEST_LANGUAGES
        for i in range(len(parts) - 2)
    )


def is_maven_project(project_root: Path, target: Target) -> bool:
    return any((root / "pom.xml").exists() for root in (project_root, project_root / target.module))


def build_dir(project_copy: Path, target: Target) -> Path:
    """Directory to run commands in: the root build, or the module if there is none."""
    if not (project_copy / "pom.xml").exists() and is_maven_project(project_copy, target):
        return project_copy / target.module
    return project_copy


def select_only_test(command: str, test_class: str) -> str:
    """Point an existing ``-Dtest=...`` selector at the generated test only.

    Sibling modules have no matching test, so that must not fail the build.
    """
    selector = f"-Dtest={test_class} -Dsurefire.failIfNoSpecifiedTests=false -DfailIfNoTests=false"
    return _TEST_SELECTOR.sub(lambda _: selector, command)


def executed_test_count(module_dir: Path, test_class: str) -> int:
    """Count tests of ``test_class`` that Surefire ran, excluding skipped ones."""
    executed = 0
    for report in (module_dir / "target" / "surefire-reports").glob("TEST-*.xml"):
        name = report.stem.removeprefix("TEST-")
        if name != test_class and not name.startswith(f"{test_class}$"):
            continue
        try:
            suite = ET.parse(report).getroot()
            executed += int(suite.get("tests", 0)) - int(suite.get("skipped", 0))
        except (ET.ParseError, OSError, ValueError):
            continue
    return executed


def check_baseline(
    project_root: Path | str, java_file: str | None, eval_config: EvaluationConfig
) -> str | None:
    """Check that the project can run a trivial JUnit 5 test before blaming the model.

    Returns:
        None if the environment works or is not a Maven project, else the reason.
    """
    root = Path(project_root)
    target = locate_target(java_file)
    if not is_maven_project(root, target):
        return None

    with tempfile.TemporaryDirectory(prefix="baseline_", ignore_cleanup_errors=True) as temp:
        copy = Path(temp) / "project"
        copy_without_human_tests(root, copy)
        canary = Path(temp) / "BaselineCanaryTest.java"
        canary.write_text(_CANARY_SOURCE, encoding="utf-8")
        stage_test_file(canary, copy / target.module)

        for command in (eval_config.compile_cmd, eval_config.test_cmd):
            result = run_command(select_only_test(command, canary.stem), build_dir(copy, target))
            if not result.success:
                output = f"{result.stdout}\n{result.stderr}".strip()
                return f"Baseline failed: {command[:200]}\n{output[:1000]}"

        if runs_maven(eval_config.test_cmd) and not executed_test_count(
            copy / target.module, _CANARY_CLASS
        ):
            return "Baseline failed: the test command did not run a JUnit 5 test"
    return None


def runs_maven(command: str) -> bool:
    return "mvn" in command
