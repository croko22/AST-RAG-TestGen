"""Unit tests for isolating a generated test from the project's own tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from benchmark.isolation import (
    copy_without_human_tests,
    executed_test_count,
    locate_target,
    select_only_test,
)


def _write(path: Path, content: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_copy_drops_human_test_sources_and_stale_builds(tmp_path):
    project = tmp_path / "project"
    for name in (
        "pom.xml",
        "src/main/java/a/Foo.java",
        "src/main/java/a/target/Kept.java",
        "src/test/java/a/FooTest.java",
        "src/test/java/a/Helper.java",
        "src/test/java/a/data.json",
        "src/test/kotlin/a/BarTest.kt",
        "src/test/resources/input.txt",
        "src/test/resources/samples/Sample.java",
        "target/test-classes/a/FooTest.class",
        "core/pom.xml",
        "core/src/test/java/a/CoreTest.java",
        "core/target/classes/a/Core.class",
    ):
        _write(project / name)

    copy_without_human_tests(project, tmp_path / "copy")

    copied = {
        p.relative_to(tmp_path / "copy").as_posix()
        for p in (tmp_path / "copy").rglob("*")
        if p.is_file()
    }
    assert copied == {
        "pom.xml",
        "core/pom.xml",
        "src/main/java/a/Foo.java",
        "src/main/java/a/target/Kept.java",
        "src/test/java/a/data.json",
        "src/test/resources/input.txt",
        "src/test/resources/samples/Sample.java",
    }
    assert (project / "src/test/java/a/FooTest.java").exists()


@pytest.mark.parametrize(
    ("java_file", "module", "class_name"),
    [
        ("src/main/java/org/a/Foo.java", ".", "org.a.Foo"),
        ("java/src/main/java/org/a/Foo.java", "java", "org.a.Foo"),
        ("clients/spot/src/main/java/Foo.java", "clients/spot", "Foo"),
        ("clients\\spot\\src\\main\\java\\a\\Foo.java", "clients/spot", "a.Foo"),
        ("src/Service.java", ".", None),
        (None, ".", None),
    ],
)
def test_locate_target(java_file, module, class_name):
    target = locate_target(java_file)

    assert (target.module, target.class_name) == (module, class_name)


def test_select_only_test_replaces_the_manifest_list():
    command = select_only_test("mvn test -q -Dtest=ATest,BTest -Drat.skip=true", "FooTest")

    assert "-Dtest=FooTest " in command
    assert "ATest" not in command
    assert command.endswith("-Drat.skip=true")


def test_select_only_test_keeps_commands_without_a_test_list():
    assert select_only_test("mvn -q test", "FooTest") == "mvn -q test"


def test_executed_test_count_ignores_other_classes_and_skipped_tests(tmp_path):
    reports = tmp_path / "target" / "surefire-reports"
    _write(reports / "TEST-a.FooTest.xml", '<testsuite tests="3" skipped="1"/>')
    _write(reports / "TEST-a.FooTest$Nested.xml", '<testsuite tests="2" skipped="0"/>')
    _write(reports / "TEST-a.FooTestExtra.xml", '<testsuite tests="9" skipped="0"/>')

    assert executed_test_count(tmp_path, "a.FooTest") == 4
    assert executed_test_count(tmp_path, "a.Missing") == 0
