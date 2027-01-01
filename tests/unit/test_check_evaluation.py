"""The evaluation check must not call a project ready when a result is missing."""

from __future__ import annotations

import json

import pytest

from benchmark.pilot_projects import PROJECTS
from scripts.check_evaluation import CHECKS, OUTPUT_DIR, REPO_ROOT, is_complete

COMPLETE = {
    "baseline": "ok",
    "tests": 5,
    "line_pct": 90.0,
    "branch_pct": 0.0,
    "mutation_pct": 0.0,
    "problem": "",
}


def test_a_row_with_every_result_is_complete():
    assert is_complete(COMPLETE)


@pytest.mark.parametrize(
    "missing",
    [
        {"baseline": "Baseline failed"},
        {"tests": 0},
        {"line_pct": None},
        {"branch_pct": None},
        {"mutation_pct": None},
        {"problem": "2 tests failed"},
    ],
)
def test_a_missing_result_makes_the_row_incomplete(missing):
    assert not is_complete(COMPLETE | missing)


@pytest.mark.parametrize("project", PROJECTS)
def test_every_pilot_project_has_a_test_and_the_commands_for_all_measures(project):
    test, _ = CHECKS[project]
    evaluation = json.loads((OUTPUT_DIR / "manifests" / f"{project}.json").read_text("utf-8"))[
        "evaluation"
    ]

    assert (REPO_ROOT / test).is_file()
    assert "-Dtest=" in evaluation["test_cmd"]
    assert evaluation["coverage_cmd"]
    # Without the class, PIT would mutate the whole project.
    assert "{class}" in evaluation["pit_cmd"]
    assert "{test}" in evaluation["pit_cmd"]
