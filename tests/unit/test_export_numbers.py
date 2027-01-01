"""Tests for scripts/export_numbers.py."""

from __future__ import annotations

import csv

import pytest

from scripts import export_numbers as export

NUMBERS = {"Saved": ("829", "compile-rate/summary.csv"), "CompiledPct": ("23.6", "a.csv")}


def test_rendered_file_can_be_read_back():
    text = export.render(NUMBERS, "abc1234")
    assert "\\newcommand{\\CompiledPct}{23.6}" in text
    assert "abc1234" in text
    assert export.parse(text) == {"Saved": "829", "CompiledPct": "23.6"}


def test_differences_name_the_old_and_the_new_value():
    old = {"Saved": "829", "CompiledPct": "23.5", "Gone": "1"}
    assert export.differences(old, NUMBERS) == [
        "CompiledPct: 23.5 -> 23.6 (a.csv)",
        "Gone: 1 -> removed",
    ]
    assert export.differences({"Saved": "829"}, NUMBERS) == ["CompiledPct: new, 23.6 (a.csv)"]


@pytest.mark.parametrize(
    ("value", "digits", "text"), [(3.68, 2, "3.68"), (1.5, 2, "1.50"), (70.0, 1, "70.0")]
)
def test_fixed_keeps_the_final_zeros(value, digits, text):
    assert export.fixed(value, digits) == text


@pytest.mark.parametrize(
    ("status", "error", "family"),
    [
        ("ok", "", "Ok"),
        ("syntax", "compiler.err.expected", "Syntax"),
        ("semantic", "compiler.err.cant.resolve.location", "Symbol"),
        ("semantic", "compiler.err.report.access", "Hidden"),
        ("semantic", "compiler.err.not.def.public.cant.access", "Hidden"),
        ("semantic", "compiler.err.cant.apply.symbols", "Types"),
        ("semantic", "compiler.err.cant.apply.diamond", "Other"),
        ("semantic", "compiler.err.class.public.should.be.in.file", "ClassName"),
    ],
)
def test_error_family(status, error, family):
    assert export.error_family(status, error) == family


@pytest.fixture(scope="module")
def numbers():
    return export.collect(export.REPO_ROOT)


def test_values_agree_with_the_published_summary(numbers):
    with (export.REPO_ROOT / "docs/benchmarks/compile-rate/summary.csv").open() as handle:
        total = next(r for r in csv.DictReader(handle) if r["project"] == "TOTAL")
    assert numbers["Saved"][0] == total["saved"]
    assert numbers["CompiledPct"][0] == total["compiled_pct_of_saved"]


def test_error_families_add_up_to_the_files_that_fail(numbers):
    families = ["Symbol", "Hidden", "Types", "Syntax", "ClassName", "Other"]
    for suffix, failed in (("", "Failed"), ("Package", "PackageFailed"), ("Fixed", "FixedFailed")):
        total = sum(int(numbers[f"Error{name}{suffix}"][0]) for name in families)
        assert total == int(numbers[failed][0])


def test_missing_package_counts_the_tests_whose_class_was_not_located(numbers):
    fixes = export.REPO_ROOT / "docs/benchmarks/format-fixes-and-context/format-fixes.csv"
    with fixes.open(encoding="utf-8") as handle:
        added = sum(row["package_added"] == "1" for row in csv.DictReader(handle))
    assert int(numbers["NoPackage"][0]) == added + 16


def test_names_are_valid_latex_commands(numbers):
    assert all(name.isalpha() and name.isascii() for name in numbers)


def test_check_fails_only_when_a_value_changed(numbers, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(export, "load", lambda ref: (numbers, "abc1234"))
    target = tmp_path / "numbers.tex"
    assert export.main(["--output", str(target)]) == 0
    assert export.main(["--check", str(target)]) == 0
    saved = f"{{\\Saved}}{{{numbers['Saved'][0]}}}"
    target.write_text(target.read_text("utf-8").replace(saved, "{\\Saved}{1}"), "utf-8")
    capsys.readouterr()
    assert export.main(["--check", str(target)]) == 1
    assert "Saved: 1 -> " in capsys.readouterr().out
