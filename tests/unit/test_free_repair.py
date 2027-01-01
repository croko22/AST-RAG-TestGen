"""Tests for core/free_repair.py."""

from __future__ import annotations

from core.free_repair import (
    CompileError,
    TypeIndex,
    add_missing_imports,
    count_tests,
    remove_broken_tests,
)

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
