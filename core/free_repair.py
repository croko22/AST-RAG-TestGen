"""Repair generated tests with fixed rules and compiler errors, without a model.

Two rules, both driven by the errors of ``javac``:

* ``add_missing_imports`` imports names that exist in the project, JUnit, Mockito or the JDK.
* ``remove_broken_tests`` deletes only the test methods that contain an error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import tree_sitter_java
from tree_sitter import Language, Node, Parser

_JUNIT, _MOCKITO = "org.junit.jupiter.", "org.mockito."
LIBRARY_TYPES = {
    name: f"{_JUNIT}api.{name}"
    for name in (
        "Test BeforeEach AfterEach BeforeAll AfterAll DisplayName Nested Disabled "
        "Assertions TestInstance RepeatedTest"
    ).split()
}
LIBRARY_TYPES |= {
    name: _MOCKITO + name
    for name in (
        "Mock InjectMocks Mockito Spy Captor ArgumentCaptor MockedStatic MockedConstruction "
        "MockitoAnnotations ArgumentMatchers InOrder"
    ).split()
}
LIBRARY_TYPES |= {
    "ExtendWith": _JUNIT + "api.extension.ExtendWith",
    "ParameterizedTest": _JUNIT + "params.ParameterizedTest",
    "ValueSource": _JUNIT + "params.provider.ValueSource",
    "CsvSource": _JUNIT + "params.provider.CsvSource",
    "MockitoExtension": _MOCKITO + "junit.jupiter.MockitoExtension",
    "Answer": _MOCKITO + "stubbing.Answer",
    "InvocationOnMock": _MOCKITO + "invocation.InvocationOnMock",
}
MOCKITO_STATICS = frozenset(
    (
        "when mock spy verify times never atLeast atLeastOnce atMost doReturn doThrow doNothing "
        "doAnswer doCallRealMethod verifyNoMoreInteractions verifyNoInteractions reset inOrder "
        "mockStatic lenient any anyInt anyString anyLong anyBoolean anyDouble anyFloat anyByte "
        "anyList anyMap anySet anyCollection eq same argThat isNull isA notNull nullable "
        "mockConstruction clearInvocations"
    ).split()
)
# A simple name such as List or Date exists in several packages: the first of these wins.
JDK_PACKAGES = (
    "java.util java.util.function java.util.stream java.io java.nio.file java.nio.charset java.net "
    "java.util.concurrent java.util.concurrent.atomic java.lang.reflect java.math java.time "
    "java.nio java.text java.util.regex java.util.logging java.sql"
).split()
TEST_ANNOTATIONS = {"Test", "ParameterizedTest", "RepeatedTest"}

_LANGUAGE = Language(tree_sitter_java.language())


@dataclass(frozen=True)
class CompileError:
    """One ``javac`` error: 1-based line, key such as ``compiler.err.expected``, and message."""

    line: int
    code: str
    message: str


@dataclass(frozen=True)
class TypeIndex:
    """Full names of the known types, by simple name."""

    project: dict[str, set[str]] = field(default_factory=dict)
    jdk: dict[str, list[str]] = field(default_factory=dict)

    def find(self, name: str) -> str | None:
        """Return the only reasonable full name, or None. The project wins over libraries."""
        own = self.project.get(name, set())
        if own:
            return next(iter(own)) if len(own) == 1 else None
        if name in LIBRARY_TYPES:
            return LIBRARY_TYPES[name]
        known = {full.rpartition(".")[0]: full for full in self.jdk.get(name, [])}
        return next((known[package] for package in JDK_PACKAGES if package in known), None)


def add_missing_imports(code: str, errors: list[CompileError], types: TypeIndex) -> str:
    """Import the unresolved names that have one reasonable candidate and drop wrong imports."""
    lines = code.split("\n")
    new: set[str] = set()
    wrong: set[int] = set()
    for error in errors:
        text = lines[error.line - 1].strip() if 0 < error.line <= len(lines) else ""
        if text.startswith("import "):
            wrong.add(error.line - 1)
            new.add(_import_of(text.rstrip(";").rpartition(".")[2].strip(), types))
            continue
        symbol = re.search(r"symbol:\s+(class|variable|method) (\w+)", error.message)
        if symbol and symbol[1] in ("class", "variable"):
            new.add(_import_of(symbol[2], types))
        elif symbol and re.search(r"location:\s+class [\w.$]*Test\b", error.message):
            new.add(_static_import_of(symbol[2]))
        elif package := re.search(r"package (\w+) does not exist", error.message):
            new.add(_import_of(package[1], types))  # ``Foo.bar()`` with an unknown Foo
    kept = [line for index, line in enumerate(lines) if index not in wrong]
    missing = sorted(line for line in new if line and line not in kept)
    at = next((i + 1 for i, line in enumerate(kept) if re.match(r"\s*package [\w.]+\s*;", line)), 0)
    return "\n".join(kept[:at] + missing + kept[at:])


def _import_of(name: str, types: TypeIndex) -> str:
    full = types.find(name) if name[:1].isupper() else None
    return f"import {full};" if full else ""


def _static_import_of(method: str) -> str:
    if method in MOCKITO_STATICS:
        return f"import static org.mockito.Mockito.{method};"
    if method == "fail" or method.startswith("assert"):
        return f"import static org.junit.jupiter.api.Assertions.{method};"
    return ""


def _test_methods(source: bytes) -> list[Node]:
    found, pending = [], [Parser(_LANGUAGE).parse(source).root_node]
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        if node.type != "method_declaration":
            continue
        names = {
            annotation.child_by_field_name("name").text.decode().rpartition(".")[2]
            for modifiers in node.children
            if modifiers.type == "modifiers"
            for annotation in modifiers.children
            if annotation.type in ("marker_annotation", "annotation")
        }
        if names & TEST_ANNOTATIONS:
            found.append(node)
    return found


def count_tests(code: str) -> int:
    """Count the methods annotated as JUnit 5 tests."""
    return len(_test_methods(code.encode("utf-8")))


def remove_broken_tests(code: str, error_lines: list[int]) -> str | None:
    """Delete the test methods that contain an error.

    Returns None when an error is outside every test method, because deleting tests
    cannot fix it, or when no test would remain.
    """
    source = code.encode("utf-8")
    tests = _test_methods(source)
    broken = {}
    for line in error_lines:
        # Errors use 1-based lines and tree-sitter uses 0-based rows.
        owners = [t for t in tests if t.start_point[0] < line <= t.end_point[0] + 1]
        if not owners:
            return None
        broken |= {owner.start_byte: owner.end_byte for owner in owners}
    if len(broken) >= len(tests):
        return None
    for start, end in sorted(broken.items(), reverse=True):
        source = source[:start] + source[end:]
    return source.decode("utf-8")
