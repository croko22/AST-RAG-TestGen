"""Tests for scripts/measure_context_coverage.py."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "measure_context_coverage.py"
spec = importlib.util.spec_from_file_location("measure_context_coverage", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def write(root: Path, relative: str, source: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")


def test_used_types_ignores_comments_and_unknown_names():
    source = "/* Ghost */ class A { Helper h; // Other\n String s; }"

    assert module.used_types(source, {"Ghost", "Helper", "Other"}) == {"Helper"}


def test_types_in_context_excludes_not_found_entries():
    context = "// Class Missing not found\npublic class Helper {\n}\npublic interface Port {"

    assert module.types_in_context(context) == {"Helper", "Port"}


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

    counts = module.measure_project(tmp_path, {"Service", "NotThere"})

    assert counts["classes"] == 1
    assert counts["classes_using_project_types"] == 1
    assert counts["classes_with_no_context"] == 0
    assert (counts["same_package_types"], counts["same_package_in_prompt"]) == (1, 0)
    assert (counts["other_package_types"], counts["other_package_in_prompt"]) == (1, 1)
