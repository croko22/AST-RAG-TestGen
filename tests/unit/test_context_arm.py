"""Tests for the ``none`` and ``ast`` context arms, from the prompt to the generator."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from core.parsing.parser import JavaParser
from core.prompt_builder import build_prompt
from orchestration.generator import GenerationPipeline, generate_test_for_file
from rag.pipeline import RAGConfig

FIXTURE = Path(__file__).parent.parent / "fixtures" / "smoke_project"
SOURCES = Path("src/main/java/com/example/smoke")

OWN_METHODS = """// MÉTODOS PÚBLICOS DE PriceService (usa SOLO estos en los tests):

    public int total(int amount);
"""
# Written by the code before the arms existed. Existing manifests must keep it.
AST_CONTEXT = (
    OWN_METHODS
    + """
// TaxPolicy
package com.example.smoke;

public class TaxPolicy {
    public int taxFor(int amount);
}
"""
)


class RecordingLLM:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def generate_test(self, code_under_test: str, dependency_context: str) -> str:
        self.calls.append((code_under_test, dependency_context))
        return "class PriceServiceTest {}"


class ForbiddenResolver:
    def resolve_class_dependencies(self, *args, **kwargs):
        raise AssertionError("the none arm must not read other project files")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    # Copied because JavaFileScanner ignores any path containing a "tests" directory.
    return Path(shutil.copytree(FIXTURE, tmp_path / "project"))


def _generate(project: Path, tmp_path: Path, **kwargs):
    llm = RecordingLLM()
    result = generate_test_for_file(
        java_file_path=str(project / SOURCES / "PriceService.java"),
        java_project_path=str(project),
        output_dir=str(tmp_path / "out"),
        llm_client=llm,
        **kwargs,
    )
    return result, llm.calls[0]


def test_default_prompt_is_the_one_sent_before_the_arms_existed(project, tmp_path):
    source = (project / SOURCES / "PriceService.java").read_text(encoding="utf-8")

    result, (code, context) = _generate(project, tmp_path)

    assert code == source
    assert context == AST_CONTEXT
    assert result.retrieval_strategy == "ast"


def test_ast_is_the_default_arm(project, tmp_path):
    _, default = _generate(project, tmp_path)
    _, ast = _generate(project, tmp_path, context="ast")

    assert ast == default


def test_none_sends_only_the_class_and_its_own_methods(project, tmp_path):
    source = (project / SOURCES / "PriceService.java").read_text(encoding="utf-8")

    result, (code, context) = _generate(project, tmp_path, context="none")

    assert code == source
    assert context == OWN_METHODS + "\n"
    assert result.retrieval_strategy == "none"
    assert result.omitted_dependencies == []


def test_none_does_not_change_when_other_project_files_change(project, tmp_path):
    _, before = _generate(project, tmp_path, context="none")
    (project / SOURCES / "TaxPolicy.java").write_text(
        "package com.example.smoke;\n\npublic class TaxPolicy { public long leaked(); }\n",
        encoding="utf-8",
    )
    _, after = _generate(project, tmp_path, context="none")

    assert after == before


def test_none_never_resolves_dependencies(project, tmp_path):
    pipeline = GenerationPipeline(resolver=ForbiddenResolver(), llm_client=RecordingLLM())

    pipeline.generate(
        str(project / SOURCES / "PriceService.java"),
        str(project),
        str(tmp_path / "out"),
        context="none",
    )


def test_none_rejects_retrieval(project, tmp_path):
    with pytest.raises(ValueError, match="none"):
        _generate(project, tmp_path, context="none", rag_config=RAGConfig())


@pytest.mark.parametrize("extra", ["dependencies", "rag_context", "feedback_context"])
def test_prompt_builder_rejects_project_text_in_the_none_arm(extra):
    parsed = JavaParser().parse_file(str(FIXTURE / SOURCES / "PriceService.java"))
    value = [parsed] if extra == "dependencies" else "text from another file"

    with pytest.raises(ValueError, match=extra):
        build_prompt(parsed, context="none", **{extra: value})


def test_unknown_arm_is_rejected():
    parsed = JavaParser().parse_file(str(FIXTURE / SOURCES / "PriceService.java"))

    with pytest.raises(ValueError, match="hybrid"):
        build_prompt(parsed, context="hybrid")
