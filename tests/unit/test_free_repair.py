"""Tests for core/free_repair.py."""

from __future__ import annotations

import pytest

from core.free_repair import (
    CompileError,
    TypeIndex,
    add_missing_imports,
    count_tests,
    remove_broken_tests,
)
from scripts import measure_free_repair as free_repair_script

INDEX = TypeIndex(
    project={"Foo": {"org.acme.Foo"}, "Node": {"org.acme.a.Node", "org.acme.b.Node"}},
    jdk={"List": ["java.awt.List", "java.util.List"], "Node": ["java.util.Node"]},
)


def unresolved(symbol: str, line: int = 1, where: str = "class org.acme.FooTest") -> CompileError:
    return CompileError(
        line,
        "compiler.err.cant.resolve.location",
        f"cannot find symbol symbol: {symbol} location: {where}",
    )


def test_import_of_a_project_type_goes_after_the_package():
    code = "package org.acme.x;\n\nclass FooTest { Foo foo; }\n"
    fixed = add_missing_imports(code, [unresolved("class Foo", 3)], INDEX)
    assert fixed == "package org.acme.x;\nimport org.acme.Foo;\n\nclass FooTest { Foo foo; }\n"


def test_jdk_type_prefers_the_common_package():
    fixed = add_missing_imports("class FooTest { List l; }\n", [unresolved("class List")], INDEX)
    assert "import java.util.List;" in fixed
    assert "java.awt" not in fixed


def test_ambiguous_project_type_is_left_alone():
    code = "class FooTest { Node n; }\n"
    assert add_missing_imports(code, [unresolved("class Node")], INDEX) == code


def test_unknown_type_is_left_alone():
    code = "class FooTest { Invented n; }\n"
    assert add_missing_imports(code, [unresolved("class Invented")], INDEX) == code


def test_wrong_import_is_replaced():
    code = "import org.wrong.Foo;\nclass FooTest { Foo foo; }\n"
    error = CompileError(1, "compiler.err.doesnt.exist", "package org.wrong does not exist")
    fixed = add_missing_imports(code, [error], INDEX)
    assert "org.wrong" not in fixed
    assert "import org.acme.Foo;" in fixed


def test_static_helpers_of_junit_and_mockito():
    errors = [
        unresolved("method assertEquals(int,int)"),
        unresolved("method mock(java.lang.Class)"),
    ]
    fixed = add_missing_imports("class FooTest {}\n", errors, INDEX)
    assert "import static org.junit.jupiter.api.Assertions.assertEquals;" in fixed
    assert "import static org.mockito.Mockito.mock;" in fixed


def test_method_missing_in_another_class_is_not_imported():
    code = "class FooTest {}\n"
    error = unresolved("method mock()", where="class org.acme.Foo")
    assert add_missing_imports(code, [error], INDEX) == code


TWO_TESTS = """class FooTest {
    @BeforeEach
    void setUp() { foo = new Foo(); }

    @Test
    void good() { assertTrue(true); }

    @DisplayName("has a { brace")
    @Test
    void bad() {
        foo.hidden();
    }
}
"""


def test_only_the_broken_test_is_removed_with_its_annotations():
    fixed = remove_broken_tests(TWO_TESTS, [11])
    assert "good" in fixed and "setUp" in fixed
    assert "bad" not in fixed and "DisplayName" not in fixed
    assert count_tests(TWO_TESTS) == 2
    assert count_tests(fixed) == 1


def test_error_outside_a_test_cannot_be_removed():
    assert remove_broken_tests(TWO_TESTS, [3]) is None
    assert remove_broken_tests(TWO_TESTS, [3, 11]) is None


def test_removing_every_test_leaves_nothing_to_save():
    assert remove_broken_tests(TWO_TESTS, [6, 11]) is None


def test_non_ascii_text_keeps_the_positions():
    code = TWO_TESTS.replace("has a", "añadió 日本")
    assert "good" in remove_broken_tests(code, [11])
    assert "bad" not in remove_broken_tests(code, [11])


def test_a_stopped_run_keeps_its_results_and_measures_only_the_rest(tmp_path, monkeypatch):
    effectiveness = free_repair_script.effectiveness
    monkeypatch.setattr(effectiveness, "RUN_TIMEOUT", effectiveness.RUN_TIMEOUT)
    monkeypatch.setattr(effectiveness, "fetch_tools", lambda folder: {"pitest": folder / "p.jar"})
    monkeypatch.setattr(effectiveness, "library_classpath", lambda *args: "")
    monkeypatch.setattr(effectiveness, "junit_launcher", lambda *args: None)
    measured = []

    def measure(test, *args):
        if test["test"] == "B" and "B" not in measured:
            measured.append("B")
            raise RuntimeError("stopped")
        measured.append(test["test"])
        record = effectiveness._empty_record(test["project"], test["test"])
        return record | {"class": test["test"], "tests": 1, "passed": 1}

    monkeypatch.setattr(effectiveness, "measure", measure)
    jobs = [(i, {"project": "p", "test": name}) for i, name in enumerate("AB")]
    partial = tmp_path / "partial.jsonl"
    with pytest.raises(RuntimeError):
        free_repair_script.run_tests([{}, {}], jobs, tmp_path, 1, False, partial)
    rows = [{}, {}]
    free_repair_script.run_tests(rows, jobs, tmp_path, 1, False, partial)
    assert measured == ["A", "B", "B"]
    assert [row["passed"] for row in rows] == [1, 1]
