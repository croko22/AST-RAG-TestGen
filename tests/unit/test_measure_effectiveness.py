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
    assert effectiveness.mutation_score(report) == (4, 2, 1)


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


def case(name: str) -> dict:
    return {"project": "p", "test": name, "class": name}


@pytest.mark.parametrize("problem", ["run_timeout", "broken_mutation_report"])
def test_run_all_repeats_an_inconclusive_test_alone_and_keeps_the_order(tmp_path, problem):
    calls = []

    def measure_one(test, patient=False):
        calls.append(test["test"])
        return test | {"problem": problem if calls.count("B") == 1 and calls[-1] == "B" else ""}

    tests = [case(name) for name in "ABC"]
    rows = effectiveness.run_all(measure_one, tests, 1, tmp_path / "p.jsonl")
    assert calls == ["A", "B", "C", "B"]
    assert [(row["test"], row["problem"]) for row in rows] == [("A", ""), ("B", ""), ("C", "")]


def test_run_all_continues_a_stopped_run(tmp_path):
    calls = []

    def measure_one(test, patient=False):
        if test["test"] == "B" and "B" not in calls:
            calls.append("B")
            raise RuntimeError("stopped")
        calls.append(test["test"])
        return test | {"problem": ""}

    partial, tests = tmp_path / "p.jsonl", [case(name) for name in "AB"]
    with pytest.raises(RuntimeError, match="stopped"):
        effectiveness.run_all(measure_one, tests, 1, partial)
    with partial.open("a", encoding="utf-8") as handle:
        handle.write('{"project": "p", "te')
    rows = effectiveness.run_all(measure_one, tests, 1, partial)
    assert calls == ["A", "B", "B"]
    assert [row["test"] for row in rows] == ["A", "B"]
    assert effectiveness.run_all(measure_one, tests, 1, partial) == rows
    assert calls == ["A", "B", "B"]


def test_no_mutants_is_not_reported_as_a_failure(tmp_path, monkeypatch):
    for output, problem in [
        ("PitHelpError: No mutations found. This probably means", "no_mutants"),
        ("OutOfMemoryError", "no_mutation_report"),
    ]:
        monkeypatch.setattr(effectiveness, "_run", lambda *args, text=output: text)
        monkeypatch.setattr(effectiveness, "_pit", lambda *args: [])
        record = {"problem": ""}
        effectiveness._mutate(record, "a.Foo", "a.FooTest", tmp_path, tmp_path, "", {}, 1)
        assert record == {"problem": problem}


def test_an_empty_mutation_report_is_a_problem_and_not_a_crash(tmp_path, monkeypatch):
    write(tmp_path / "pit" / "mutations.xml", "")
    monkeypatch.setattr(effectiveness, "_run", lambda *args: "")
    monkeypatch.setattr(effectiveness, "_pit", lambda *args: [])
    record = {"problem": ""}
    effectiveness._mutate(record, "a.Foo", "a.FooTest", tmp_path, tmp_path, "", {}, 1)
    assert record == {"problem": "broken_mutation_report"}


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


def test_settle_repeats_only_the_rows_that_differ_and_records_every_value(tmp_path):
    published = write(tmp_path / "old.csv", "project,test,killed,problem\np,A,6,\np,B,3,\n")
    rows = [case("A") | {"killed": 7, "problem": "x"}, case("B") | {"killed": 3, "problem": ""}]
    results = iter([6, 6, 7, 6, 6])
    calls = []

    def measure_one(test, patient=False):
        calls.append(test["test"])
        return test | {"killed": next(results), "problem": ""}

    settled, log = effectiveness.settle(measure_one, [case("A"), case("B")], rows, published)

    assert calls == ["A"] * 5
    assert [row["killed"] for row in settled] == [6, 3]
    assert log == [
        {
            "project": "p",
            "test": "A",
            "column": "killed",
            "published_before": "6",
            "this_run": "7",
            "repeats_alone": "6 6 7 6 6",
            "kept": "6",
        }
    ]


def test_settle_has_nothing_to_compare_without_a_published_file(tmp_path):
    rows = [case("A") | {"problem": ""}]
    assert effectiveness.settle(None, [case("A")], rows, tmp_path / "none.csv") == (rows, [])


def test_stability_groups_are_fixed_by_the_seed_and_need_mutants():
    rows = [case(str(n)) | {"mutants": "4", "timed_out": "0"} for n in range(9)]
    rows[8]["timed_out"] = "1"
    rows.append(case("none") | {"mutants": "", "timed_out": ""})
    groups = effectiveness.stability_groups(rows, 3, 1, {"2", "none"})
    assert groups == effectiveness.stability_groups(rows, 3, 1, {"2", "none"})
    assert len(groups["random"]) == 3
    assert (groups["busy"], groups["timed_out"]) == ([rows[2]], [rows[8]])
    assert rows[9] not in effectiveness.stability_groups(rows, 99, 1, set())["random"]


def test_compare_runs_puts_both_scores_side_by_side():
    first = case("A") | {"line_pct": "50.0", "mutants": "4", "killed": "2"}
    again = case("A") | {"line_pct": 50.0, "mutants": 4, "killed": 1, "timed_out": 1, "problem": ""}
    row = effectiveness.compare_runs(first, again)
    assert (row["killed_first"], row["killed_again"]) == ("2", "1")
    assert (row["score_change"], row["changed"]) == (-25.0, "killed")


def test_run_all_repeats_a_test_with_timed_out_mutants_alone(tmp_path):
    # On a busy computer a slow start looks like a time-out, which counts as a kill.
    timed_out = iter([22, 0])
    killed = iter([22, 19])
    patience = []

    def measure_one(test, patient=False):
        patience.append(patient)
        return test | {"killed": next(killed), "timed_out": next(timed_out), "problem": ""}

    (row,) = effectiveness.run_all(measure_one, [case("A")], 1, tmp_path / "p.jsonl")
    assert (row["killed"], row["timed_out"]) == (19, 0)
    assert patience == [False, True]


def test_pit_waits_longer_for_a_mutant_only_in_a_patient_run(tmp_path, monkeypatch):
    monkeypatch.setattr(effectiveness, "junit_launcher", lambda *args: tmp_path / "launcher.jar")
    tools = {"pitest": tmp_path / "pitest.jar"}
    normal = effectiveness._pit("a.Foo", "a.FooTest", tmp_path, "", tools)
    patient = effectiveness._pit("a.Foo", "a.FooTest", tmp_path, "", tools, True)
    assert "--timeoutConst" not in normal
    assert patient[: len(normal) + 2] == [*normal, "--timeoutConst", "30000"]
    assert patient[-2] == "--jvmArgs"
    assert all(option.endswith(".disable=true") for option in patient[-1].split(","))
