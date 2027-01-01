"""Tests for scripts/build_results_table.py."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from scripts import build_results_table as table

COMPILE = """project,test,status
p,r1/FooTest.java,ok
p,r2/BarTest.java,semantic
p,r3/ApiTest.java,ok
p,r4/LateTest.java,ok
"""
EFFECTIVENESS = """project,test,class,passed,line_pct,branch_pct,method_pct,mutants,killed,problem
p,r1/FooTest.java,a.Foo,2,80.0,50.0,100.0,4,1,
p,r3/ApiTest.java,a.Api,1,,,,,,no_mutation_report
p,r4/LateTest.java,a.Late,,,,,,,run_timeout
"""
# Bar has no branches. Api is an interface.
CLASSES = """project,test,class,lines,branches,methods,mutants
p,r1/FooTest.java,a.Foo,10,2,3,4
p,r2/BarTest.java,a.Bar,10,0,3,4
p,r3/ApiTest.java,a.Api,0,0,0,0
p,r4/LateTest.java,a.Late,10,2,3,4
"""
HUMAN = """project,test,class,tests,passed,line_pct,branch_pct,method_pct,mutants,killed,problem
p,h/FooTest.java,a.Foo,9,9,100.0,100.0,100.0,4,3,
p,h/BarTest.java,a.Bar,9,9,60.0,,50.0,4,2,
p,h/LateTest.java,a.Late,0,0,0.0,0.0,0.0,,,
"""
SMELLS = """project,test,status,junit_tests,detected_tests,AR,EA,reason
p,r1/FooTest.java,measured,3,3,2,,
p,r2/BarTest.java,unparsed,1,,,,ParseProblemException
p,r3/ApiTest.java,measured,5,5,1,4,
"""


@pytest.fixture
def build(tmp_path, monkeypatch):
    """Run the script on a small dataset and return its rows by scope and model."""
    monkeypatch.setattr(table, "REPO_ROOT", tmp_path)
    contents = {"c": COMPILE, "e": EFFECTIVENESS, "k": CLASSES, "h": HUMAN, "s": SMELLS}
    for name, text in contents.items():
        (tmp_path / f"{name}.csv").write_text(text, encoding="utf-8")

    def run(smells: str = "", models: tuple[str, ...] = ("m1",)) -> dict:
        lines = [f"{model},ast,c.csv,e.csv,k.csv,{smells}\n" for model in models]
        header = "model,prompt,compile_rate,effectiveness,classes,smells\n"
        (tmp_path / "runs.csv").write_text(header + "".join(lines), encoding="utf-8")
        args = ["--runs", tmp_path / "runs.csv", "--human", tmp_path / "h.csv"]
        args += ["--human-smells", tmp_path / "none.csv", "--output", tmp_path / "out"]
        assert table.main([str(arg) for arg in args]) == 0
        with (tmp_path / "out" / "table.csv").open(encoding="utf-8") as handle:
            return {(row["scope"], row["model"]): row for row in csv.DictReader(handle)}

    return run


def value(row: dict, metric: str) -> tuple[str, str]:
    return row[f"{metric}_pct"], row[f"{metric}_n"]


def test_compiled_scope_averages_only_the_values_that_exist(build):
    row = build()["compiled", "m1"]
    assert (row["tests"], row["compiled"], row["compile_pct"]) == ("4", "3", "75.0")
    assert value(row, "line") == ("80.0", "1")
    assert value(row, "mutation") == ("25.0", "1")


def test_all_saved_scope_counts_failures_as_zero_but_skips_classes_with_nothing_to_measure(build):
    row = build()["all_saved", "m1"]
    # Foo has a value, Bar does not compile, Late times out and Api has no lines.
    assert value(row, "line") == ("26.7", "3")
    assert value(row, "branch") == ("25.0", "2")
    assert value(row, "mutation") == ("8.3", "3")


def test_strict_scope_covers_every_saved_test(build):
    row = build()["all_saved_strict", "m1"]
    assert value(row, "line") == ("20.0", "4")
    assert value(row, "branch") == ("12.5", "4")


def test_a_class_of_unknown_size_still_counts_as_a_failure(build, tmp_path):
    (tmp_path / "k.csv").write_text(CLASSES.replace("a.Bar,10,0,3,4", ",,,,"), encoding="utf-8")
    (tmp_path / "h.csv").write_text(HUMAN.split("p,h/Bar")[0], encoding="utf-8")
    assert value(build()["all_saved", "m1"], "branch") == ("16.7", "3")


def test_a_human_file_without_runnable_tests_is_not_a_human_test(build):
    # LateTest is an abstract base class: JUnit finds nothing to run in it.
    assert build()["compiled", "human"]["tests"] == "2"


def test_human_row_is_compared_on_the_same_classes(build):
    rows = build()
    assert value(rows["compiled", "human"], "line") == ("80.0", "2")
    assert value(rows["same_classes_compiled", "m1"], "line") == ("80.0", "1")
    assert value(rows["same_classes_compiled", "human"], "line") == ("100.0", "1")
    assert value(rows["same_classes_all", "m1"], "line") == ("40.0", "2")
    assert value(rows["same_classes_all", "human"], "line") == ("80.0", "2")
    assert value(rows["same_classes_all", "human"], "branch") == ("100.0", "1")


def test_smells_are_joined_by_test_and_unparsed_files_are_not_zero(build):
    rows = build(smells="s.csv")
    for scope in ("compiled", "all_saved"):
        row = rows[scope, "m1"]
        assert (row["AR"], row["tests_per_file"], row["smell_files"]) == ("1.5", "4.0", "2")
        assert (row["EA"], row["EA_n"]) == ("4.0", "1")
    assert rows["compiled", "human"]["AR"] == ""


def test_smells_are_optional(build, tmp_path):
    assert "AR" not in build()["compiled", "m1"]
    markdown = (tmp_path / "out" / "table.md").read_text(encoding="utf-8")
    assert "| m1 | ast | 4 | 75.0 | 50.0 (1) | 80.0 (1) | 100.0 (1) | 25.0 (1) | - |" in markdown


def test_the_table_is_built_without_the_human_file_and_says_so(build, tmp_path, capsys):
    (tmp_path / "h.csv").unlink()
    assert {model for _, model in build()} == {"m1"}
    assert "h.csv is missing" in capsys.readouterr().out
    assert "human row is missing" in (tmp_path / "out" / "table.md").read_text(encoding="utf-8")


def test_each_line_of_the_runs_file_adds_a_row(build):
    rows = build(models=("m1", "m2"))
    assert ("compiled", "m2") in rows
    assert ("same_classes_all", "m2") in rows


def test_published_runs_file_points_to_existing_files():
    for run in table.read_csv(table.OUTPUT_DIR / "runs.csv"):
        for name in ("compile_rate", "effectiveness", "classes", "smells"):
            assert (Path(table.REPO_ROOT) / run[name]).exists()
