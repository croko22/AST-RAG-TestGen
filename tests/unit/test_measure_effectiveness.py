"""Tests for scripts/measure_effectiveness.py."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from scripts import measure_effectiveness as effectiveness

ALL_PASS = "[         9 tests found           ]\n[         9 tests successful      ]\n"
SOME_FAIL = (
    "    => org.opentest4j.AssertionFailedError: expected: <1> but was: <2>\n"
    "    => java.lang.NullPointerException\n"
    "[         6 tests found           ]\n[         4 tests successful      ]\n"
)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_parse_summary_reads_found_and_successful():
    assert effectiveness.parse_summary(ALL_PASS) == (9, 9)
    assert effectiveness.parse_summary(SOME_FAIL) == (6, 4)


def test_parse_summary_rejects_output_without_summary():
    with pytest.raises(ValueError, match="no JUnit summary"):
        effectiveness.parse_summary("Exception in thread main")


def test_first_failure_is_the_exception_type():
    assert effectiveness.first_failure(SOME_FAIL) == "org.opentest4j.AssertionFailedError"
    assert effectiveness.first_failure(ALL_PASS) == ""


def test_class_under_test_ignores_test_sources(tmp_path):
    write(tmp_path / "src/main/java/a/Foo.java", "package a;\nclass Foo {}")
    write(tmp_path / "src/test/java/b/Foo.java", "package b;\nclass Foo {}")
    assert effectiveness.class_under_test("FooTest", "", tmp_path) == "a.Foo"


def test_class_under_test_uses_the_import_when_the_name_repeats(tmp_path):
    write(tmp_path / "src/main/java/a/Foo.java", "package a;\nclass Foo {}")
    write(tmp_path / "src/main/java/b/Foo.java", "package b;\nclass Foo {}")
    assert effectiveness.class_under_test("FooTest", "import b.Foo;", tmp_path) == "b.Foo"
    assert effectiveness.class_under_test("FooTest", "", tmp_path) is None


def test_mutation_score_counts_detected_mutants(tmp_path):
    states = ["KILLED", "TIMED_OUT", "SURVIVED", "NO_COVERAGE"]
    body = "".join(f'<mutation status="{state}"/>' for state in states)
    report = write(tmp_path / "mutations.xml", f"<mutations>{body}</mutations>")
    assert effectiveness.mutation_score(report) == (4, 2)


def test_junit_launcher_matches_the_first_engine(tmp_path):
    # The project comes first in the classpath, so its version is the one that runs.
    classpath = os.pathsep.join(
        ["x/junit-platform-engine-1.14.3.jar", "y/junit-platform-engine-1.10.2.jar"]
    )
    expected = write(tmp_path / "junit-platform-launcher-1.14.3.jar", "")
    assert effectiveness.junit_launcher(classpath, tmp_path) == expected


def test_summarize_reports_missing_values_apart_and_counts_uncompiled_tests_as_zero():
    base = {
        "project": "p",
        "tests": 4,
        "passed": 4,
        "line_pct": 80.0,
        "branch_pct": "",
        "method_pct": 60.0,
        "mutants": 10,
        "killed": 5,
    }
    no_lines = base | {"passed": 2, "line_pct": "", "method_pct": "", "mutants": "", "killed": ""}
    timed_out = dict.fromkeys(base, "") | {"project": "p"}
    result = effectiveness.summarize([base, no_lines, timed_out], saved=10)
    assert result["compiled"] == 3
    assert result["ran"] == 2
    assert result["all_methods_pass"] == 1
    assert (result["methods"], result["methods_passed"]) == (8, 6)
    assert (result["line_pct_compiled"], result["line_n"]) == (80.0, 1)
    assert (result["branch_pct_compiled"], result["branch_n"]) == (None, 0)
    assert (result["method_pct_compiled"], result["method_n"]) == (60.0, 1)
    assert (result["mutation_pct_measured"], result["mutation_n"]) == (50.0, 1)
    assert result["line_pct_all_saved"] == 8.0


def test_summarize_counts_files_where_nothing_passes_as_zero_mutation():
    passing = {
        "tests": 2,
        "passed": 2,
        "line_pct": 90.0,
        "branch_pct": "",
        "method_pct": 90.0,
        "mutants": 4,
        "killed": 4,
    }
    failing = passing | {"passed": 0, "mutants": "", "killed": ""}
    result = effectiveness.summarize([passing, failing], saved=2)
    assert result["mutation_pct_measured"] == 100.0
    assert result["mutation_pct_with_failing"] == 50.0


def test_human_test_is_in_the_same_package_with_a_usual_name(tmp_path):
    folder = "src/test/java/a/b"
    write(tmp_path / folder / "TestFoo.java", "")
    assert effectiveness.human_test("a.b.Foo", tmp_path).name == "TestFoo.java"
    write(tmp_path / folder / "FooTest.java", "")
    assert effectiveness.human_test("a.b.Foo", tmp_path).name == "FooTest.java"
    assert effectiveness.human_test("a.Foo", tmp_path) is None


def test_human_tests_lists_each_class_once(tmp_path):
    write(tmp_path / "src/p/src/test/java/a/FooTest.java", "")
    sizes = [{"project": "p", "test": f"run_{n}/FooTest.java", "class": "a.Foo"} for n in (1, 2)]
    sizes += [{"project": "p", "test": "x", "class": name} for name in ("a.Bar", "")]
    found = effectiveness.human_tests(sizes, tmp_path)
    assert [row["test"] for row in found] == ["src/test/java/a/FooTest.java"]


def test_count_mutants_adds_nested_classes_to_their_outer_class(tmp_path):
    names = ["a.Foo", "a.Foo$Inner", "a.FooBar"]
    body = "".join(f"<mutation><mutatedClass>{n}</mutatedClass></mutation>" for n in names)
    report = write(tmp_path / "mutations.xml", f"<mutations>{body}</mutations>")
    assert effectiveness.count_mutants(report) == {"a.Foo": 2, "a.FooBar": 1}


def test_run_all_repeats_a_timeout_alone_and_keeps_the_order():
    calls = []

    def measure_one(test):
        calls.append(test["class"])
        late = test["class"] == "B" and calls.count("B") == 1
        return test | {"problem": "run_timeout" if late else ""}

    rows = effectiveness.run_all(measure_one, [{"class": name} for name in "ABC"], jobs=1)
    assert calls == ["A", "B", "C", "B"]
    assert [(row["class"], row["problem"]) for row in rows] == [("A", ""), ("B", ""), ("C", "")]


def test_package_globs_go_down_to_the_first_package_with_classes(tmp_path):
    write(tmp_path / "org/jsoup/Jsoup.class", "")
    write(tmp_path / "org/jsoup/nodes/Node.class", "")
    write(tmp_path / "META-INF/versions/11/org/jsoup/Jsoup.class", "")
    assert effectiveness.package_globs(tmp_path) == ["org.jsoup.*"]


def test_service_sources_are_the_listed_classes_of_the_project(tmp_path):
    listener = write(tmp_path / "java/a/Listener.java", "")
    write(tmp_path / "resources/META-INF/services/x.Listener", "# ours\na.Listener\nlib.Other\n")
    assert effectiveness.service_sources(tmp_path) == [listener]
    assert effectiveness.service_sources(tmp_path / "java") == []
