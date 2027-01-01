"""Tests for the script that looks for the missing fact behind each compile error."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2] / "docs/benchmarks/format-fixes-and-context/error_causes.py"
)
spec = importlib.util.spec_from_file_location("error_causes", SCRIPT)
error_causes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(error_causes)

PROMPT = {"Sent"}


def group(error: str, message: str) -> str:
    project = error_causes.Project()
    for name in ("Target", "Target.Builder", "Sent", "Absent", "Node", "Predicate"):
        project.add("org.app", name)
    row = {"test": "results/x/TargetTest.java", "error": error, "message": message}
    return error_causes.classify(row, project, PROMPT)[0]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("error", "message", "expected"),
    [
        (
            "cant.resolve.location.args",
            "cannot find symbol symbol: method go() location: variable a of type org.app.Absent",
            error_causes.NOT_SENT,
        ),
        (
            "cant.resolve.location.args",
            "cannot find symbol symbol: method go() location: class org.app.Sent",
            error_causes.DELIVERED,
        ),
        (
            "cant.apply.symbols",
            "no suitable constructor found for Sent(no arguments) "
            "constructor org.app.Sent.Sent(int) is not applicable",
            error_causes.PARTIAL,
        ),
        (
            "report.access",
            "count has private access in org.app.Sent",
            error_causes.PARTIAL,
        ),
        (
            "cant.resolve.location.args",
            "cannot find symbol symbol: method go() location: class org.app.Target.Builder",
            error_causes.UNDER_TEST,
        ),
        # A class nested in the test is not the project type with the same name.
        (
            "report.access",
            "value has private access in org.app.TargetTest.Node",
            error_causes.TEST,
        ),
        # Neither is a JDK type.
        (
            "cant.resolve.location",
            "cannot find symbol symbol: class Predicate location: package java.util",
            error_causes.OUTSIDE,
        ),
        (
            "cant.resolve.location",
            "cannot find symbol symbol: class Absent location: class org.app.TargetTest",
            error_causes.NAME_NOT_SENT,
        ),
        (
            "prob.found.req",
            "incompatible types: org.app.Absent cannot be converted to org.app.Sent",
            error_causes.MISMATCH,
        ),
        ("expected", "';' expected", error_causes.TEST),
    ],
)
def test_classify(error: str, message: str, expected: str) -> None:
    assert group(error, message) == expected
