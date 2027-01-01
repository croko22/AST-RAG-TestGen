"""Tests for the ``random`` context arm."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.parsing.parser import JavaParser
from core.prompt_builder import DEPENDENCY_HEADING
from core.random_context import choose_unrelated
from orchestration.generator import GenerationPipeline

UNRELATED = {
    f"Extra{n}": f"public class Extra{n} {{ {' '.join(f'public int m{i}();' for i in range(n))} }}"
    for n in range(1, 9)
}
SOURCES = {
    "Cut": "public class Cut { private Small small; private Large large; public int go() { return 1; } }",
    "Small": "public class Small { public int a(); }",
    "Large": "public class Large { public Far b(); public int c(); public int d(); public int e(); }",
    "Far": "public class Far { public int f(); }",
    "UsesCut": "public class UsesCut { public Cut cut(); }",
    **UNRELATED,
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "src/main/java/org/acme"
    folder.mkdir(parents=True)
    for name, code in SOURCES.items():
        (folder / f"{name}.java").write_text(f"package org.acme;\n\n{code}\n", encoding="utf-8")
    return tmp_path


def prompt(project: Path, context: str, **kwargs) -> str:
    cut = project / "src/main/java/org/acme/Cut.java"
    return (
        GenerationPipeline()
        .prepare_prompt(str(cut), str(project), context=context, **kwargs)
        .dependency_context
    )


def names(context: str) -> list[str]:
    body = context.split(DEPENDENCY_HEADING, 1)[1]
    return [line[3:] for line in body.splitlines() if line.startswith("// ")]


def test_random_has_as_many_types_as_ast_and_none_of_them_related(project):
    ast, random = names(prompt(project, "ast")), names(prompt(project, "random"))

    assert set(ast) == {"Small", "Large", "Far"}
    assert len(random) == len(set(random)) == len(ast)
    assert set(random) <= set(UNRELATED)


def test_random_is_about_as_long_as_ast(project):
    ast, random = len(prompt(project, "ast")), len(prompt(project, "random"))

    assert abs(ast - random) < 0.1 * ast


def test_both_arms_share_everything_before_the_dependencies(project):
    ast, random = prompt(project, "ast"), prompt(project, "random")

    assert ast.split(DEPENDENCY_HEADING)[0] == random.split(DEPENDENCY_HEADING)[0]


def test_the_draw_is_repeatable_and_changes_with_the_trial(project):
    draws = {prompt(project, "random", context_seed=seed) for seed in range(6)}

    assert prompt(project, "random", context_seed=1) == prompt(project, "random", context_seed=1)
    assert len(draws) > 1


def test_the_limit_hides_the_same_number_of_types_in_both_arms(project):
    for arm in ("ast", "random"):
        assert "and 2 more dependencies (truncated)" in prompt(project, arm, max_dependencies=1)


def test_a_project_without_enough_unrelated_types_is_an_error(project):
    parser = JavaParser()
    folder = project / "src/main/java/org/acme"
    cut, small = (parser.parse_file(str(folder / f"{n}.java")) for n in ("Cut", "Small"))

    with pytest.raises(ValueError, match="unrelated"):
        choose_unrelated(cut, [small], [cut, small], limit=1, seed=0)
