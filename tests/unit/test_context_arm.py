"""Tests for the ``none`` and ``ast`` context arms, from the prompt to the generator."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from core.parsing.parser import JavaParser
from core.prompt_builder import build_prompt
from llm.client_new import LLMClient
from orchestration.generator import GenerationPipeline, generate_test_for_file
from rag.pipeline import RAGConfig

FIXTURE = Path(__file__).parent.parent / "fixtures" / "smoke_project"
SOURCES = Path("src/main/java/com/example/smoke")

OWN_METHODS = """// MÉTODOS PÚBLICOS DE PriceService (usa SOLO estos en los tests):

    public int total(int amount);
"""
DECLARATIONS = """// TaxPolicy
package com.example.smoke;

public class TaxPolicy {
    public int taxFor(int amount);
}
"""
# The list and the declarations are byte for byte those of the June 2026 prompt.
# Only the headings around them are new.
NONE_CONTEXT = f"## Public Methods of the Class Under Test\n{OWN_METHODS}\n"
AST_CONTEXT = f"{NONE_CONTEXT}## Dependency Context\n{DECLARATIONS}"
ADAPTERS = sorted(LLMClient._ADAPTER_MAP)


def _user_prompt(provider: str, code: str, context: str) -> str:
    adapter_class = LLMClient._ADAPTER_MAP[provider]
    # Skips __init__, which needs the client library of the provider.
    return adapter_class.__new__(adapter_class).build_user_prompt(code, context)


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


def test_default_context_keeps_the_class_and_declarations_of_the_june_prompt(project, tmp_path):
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
    assert context == NONE_CONTEXT
    assert result.retrieval_strategy == "none"
    assert result.omitted_dependencies == []


@pytest.mark.parametrize("provider", ADAPTERS)
def test_every_adapter_announces_dependencies_only_when_there_are_some(provider):
    none = _user_prompt(provider, "<code>", NONE_CONTEXT)
    ast = _user_prompt(provider, "<code>", AST_CONTEXT)

    task = "Generate comprehensive unit tests for the following Java class:"
    code = f"{task}\n\n## Code Under Test\n```java\n<code>\n```\n\n"
    end = "\n\nGenerate a complete test class with proper imports, setup, and test methods."
    assert none == code + NONE_CONTEXT + end
    assert ast == code + AST_CONTEXT + end
    assert "Dependency Context" not in none


@pytest.mark.parametrize("provider", ADAPTERS)
def test_an_empty_context_leaves_no_heading(provider):
    prompt = _user_prompt(provider, "<code>", "")

    assert "Context" not in prompt
    assert "```\n\nGenerate a complete" in prompt


@pytest.mark.parametrize("provider", ADAPTERS)
def test_a_context_without_headings_keeps_the_old_one(provider):
    """scripts/context_experiment.py sends contexts built by the June 2026 code."""
    prompt = _user_prompt(provider, "<code>", "// TaxPolicy")

    assert "\n\n## Dependency Context\n// TaxPolicy\n\n" in prompt


def test_a_class_without_dependencies_has_no_dependency_heading(project, tmp_path):
    parsed = JavaParser().parse_file(str(project / SOURCES / "TaxPolicy.java"))

    assert build_prompt(parsed) == build_prompt(parsed, context="none")
    assert "Dependency Context" not in build_prompt(parsed)[1]


def test_retrieved_text_goes_under_the_dependency_heading():
    parsed = JavaParser().parse_file(str(FIXTURE / SOURCES / "TaxPolicy.java"))

    _, context = build_prompt(parsed, rag_context="// retrieved")

    assert context.index("## Dependency Context") < context.index("// retrieved")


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
