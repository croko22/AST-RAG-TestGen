"""Tests for scripts/measure_context_coverage.py."""

import csv
import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "measure_context_coverage.py"
spec = importlib.util.spec_from_file_location("measure_context_coverage", SCRIPT)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module  # worker processes look the module up by name
spec.loader.exec_module(module)


def write(root: Path, relative: str, source: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")


def test_used_types_ignores_comments_and_unknown_names():
    source = "/* Ghost */ class A { Helper h; // Other\n String s; }"

    assert module.used_types(source, {"Ghost", "Helper", "Other"}) == {"Helper"}


def test_types_in_context_excludes_not_found_entries():
    context = (
        "// Class Missing not found\n// Helper\nfinal class Helper {\n}\n// Mode\nenum Mode {\n}"
    )

    assert module.types_in_context(context) == {"Helper", "Mode"}


def test_measure_project_separates_same_package_from_other_packages(tmp_path):
    write(
        tmp_path,
        "src/main/java/a/Service.java",
        "package a;\nimport b.Port;\n"
        "public class Service { public int run(Port p) { return new Local().size(); } }",
    )
    write(tmp_path, "src/main/java/a/Local.java", "package a;\npublic class Local { }")
    write(tmp_path, "src/main/java/b/Port.java", "package b;\npublic interface Port { }")
    write(tmp_path, "src/test/java/a/ServiceTest.java", "package a;\nclass ServiceTest { }")

    counts, _ = module.measure_project(tmp_path, {"Service", "NotThere"}, 5)

    assert counts["classes"] == 1
    assert counts["classes_without_source"] == 1
    assert counts["classes_using_project_types"] == 1
    assert counts["classes_with_no_context"] == 0
    assert (counts["same_package_types"], counts["same_package_in_prompt"]) == (1, 1)
    assert (counts["other_package_types"], counts["other_package_in_prompt"]) == (1, 1)


def test_measure_project_tells_dropped_types_from_unresolved_ones(tmp_path):
    write(
        tmp_path,
        "src/main/java/a/Service.java",
        'package a;\nclass Service { First f; Second s; String t = "Third"; }',
    )
    for name in ("First", "Second", "Third"):
        write(tmp_path, f"src/main/java/a/{name}.java", f"package a;\nclass {name} {{ }}")

    counts, types = module.measure_project(tmp_path, {"Service"}, 1)

    assert types == [
        ("Service", "First", "in_prompt"),
        ("Service", "Second", "over_limit"),
        ("Service", "Third", "not_resolved"),
    ]
    assert (counts["over_limit"], counts["not_resolved"]) == (1, 1)


def test_main_reads_the_given_test_list_and_reports_unmatched_classes(
    monkeypatch, tmp_path, capsys
):
    write(tmp_path, "work/src/demo/src/main/java/a/A.java", "package a;\npublic class A { }")
    write(
        tmp_path,
        "tests.csv",
        "project,test\ndemo,run_1/ATest.java\ndemo,run_2/ATest.java\ndemo,run_3/GoneTest.java\n",
    )
    output = tmp_path / "summary.csv"
    argv = ["x", "--workdir", str(tmp_path / "work"), "--output", str(output)]
    monkeypatch.setattr(sys, "argv", [*argv, "--tests", str(tmp_path / "tests.csv")])

    module.main()

    with output.open(encoding="utf-8") as handle:
        total = list(csv.DictReader(handle))[-1]
    assert (total["project"], total["classes"], total["classes_without_source"]) == (
        "TOTAL",
        "1",
        "1",
    )
    assert "3 saved tests" in capsys.readouterr().out


def test_main_applies_the_limit_and_writes_the_type_list(monkeypatch, tmp_path):
    source = "package a;\npublic class A { B b; C c; }"
    write(tmp_path, "work/src/demo/src/main/java/a/A.java", source)
    for name in "BC":
        write(
            tmp_path, f"work/src/demo/src/main/java/a/{name}.java", f"package a;\nclass {name} {{}}"
        )
    write(tmp_path, "tests.csv", "project,test\ndemo,run_1/ATest.java\n")
    types = tmp_path / "types.csv"
    argv = ["x", "--workdir", str(tmp_path / "work"), "--output", str(tmp_path / "summary.csv")]
    argv += ["--tests", str(tmp_path / "tests.csv"), "--max-dependencies", "1"]
    monkeypatch.setattr(sys, "argv", [*argv, "--types-output", str(types)])

    module.main()

    assert types.read_text(encoding="utf-8").splitlines() == [
        "project,class,type,status",
        "demo,A,B,in_prompt",
        "demo,A,C,over_limit",
    ]
