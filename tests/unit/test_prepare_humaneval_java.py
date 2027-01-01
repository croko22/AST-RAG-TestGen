"""Tests for scripts/prepare_humaneval_java.py. They use fake sources and a fake build."""

import csv
import importlib.util
from pathlib import Path

import pytest

from benchmark.manifest import load_manifest
from benchmark.planner import plan_runs
from postproc._runner import CommandResult

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "prepare_humaneval_java", ROOT / "scripts" / "prepare_humaneval_java.py"
)
humaneval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(humaneval)


def _checkout(tmp_path: Path, classes: dict[str, str], index: str = "id_0\r\nid_2") -> Path:
    checkout = tmp_path / "checkout"
    sources = checkout / humaneval.SOURCES
    sources.mkdir(parents=True)
    for stem, name in classes.items():
        (sources / f"{stem}.java").write_text(
            f"package original;\nclass {name} {{}}\n", encoding="utf-8"
        )
    (checkout / humaneval.INDEX).write_text(index, encoding="utf-8")
    return checkout


def _fake_maven(*broken: str):
    """Report one broken file per call, as javac may stop before it sees them all."""
    calls = []

    def run(command: str, cwd: Path) -> CommandResult:
        calls.append(command)
        for name in broken:
            source = cwd / "src/main/java/original" / f"{name}.java"
            if source.exists():
                log = f"[ERROR] {source.as_posix()}:[2,1] cannot find symbol"
                return CommandResult(False, log, "", 1)
        return CommandResult(True, "", "", 0)

    run.calls = calls
    return run


def test_prepare_names_files_after_classes_and_lists_every_subject(tmp_path):
    checkout = _checkout(tmp_path, {"id_0": "Alpha", "id_1": "Beta", "id_2": "Gamma"})
    output = tmp_path / "out"

    rows = humaneval.prepare(checkout, output, _fake_maven())

    assert [row["id"] for row in rows] == ["id_0", "id_1", "id_2"]
    assert rows[0] == {
        "id": "id_0",
        "class_name": "original.Alpha",
        "source_file": "src/main/java/original/Alpha.java",
        "classes_dir": "target/classes",
        "in_paper_index": "yes",
        "build": "ok",
    }
    assert [row["in_paper_index"] for row in rows] == ["yes", "no", "yes"]
    assert (output / "src/main/java/original/Alpha.java").is_file()
    with (output / "subjects.csv").open(encoding="utf-8", newline="") as handle:
        assert list(csv.DictReader(handle)) == rows
    pom = (output / "pom.xml").read_text(encoding="utf-8")
    assert "<maven.compiler.release>11</maven.compiler.release>" in pom


def test_prepare_sets_aside_every_subject_that_does_not_compile(tmp_path):
    checkout = _checkout(tmp_path, {"id_0": "Alpha", "id_1": "Beta", "id_2": "Gamma"})
    output = tmp_path / "out"
    maven = _fake_maven("Alpha", "Gamma")

    rows = humaneval.prepare(checkout, output, maven)

    assert [row["build"] for row in rows] == ["failed", "ok", "failed"]
    assert len(maven.calls) == 3
    assert not (output / "src/main/java/original/Alpha.java").exists()
    assert (output / "failed/Alpha.java").is_file()
    for name in ("manifest.json", "manifest-paper-104.json"):
        text = (output / name).read_text(encoding="utf-8")
        assert "Alpha" not in text


def test_prepare_stops_when_the_build_fails_without_naming_a_source(tmp_path):
    checkout = _checkout(tmp_path, {"id_0": "Alpha", "id_2": "Gamma"})

    with pytest.raises(RuntimeError, match="no network"):
        humaneval.prepare(
            checkout, tmp_path / "out", lambda *_: CommandResult(False, "no network", "", 1)
        )


def test_prepare_refuses_a_folder_it_did_not_create(tmp_path):
    checkout = _checkout(tmp_path, {"id_0": "Alpha", "id_2": "Gamma"})
    keep = tmp_path / "out" / "src" / "keep.txt"
    keep.parent.mkdir(parents=True)
    keep.write_text("mine", encoding="utf-8")

    with pytest.raises(RuntimeError, match="not empty"):
        humaneval.prepare(checkout, tmp_path / "out", _fake_maven())

    assert keep.read_text(encoding="utf-8") == "mine"


def test_prepare_replaces_its_own_output_on_a_second_run(tmp_path):
    checkout = _checkout(tmp_path, {"id_0": "Alpha", "id_2": "Gamma"})
    output = tmp_path / "out"
    humaneval.prepare(checkout, output, _fake_maven("Alpha"))

    rows = humaneval.prepare(checkout, output, _fake_maven())

    assert [row["build"] for row in rows] == ["ok", "ok"]
    assert not (output / "failed").exists()


def test_prepare_rejects_an_index_id_without_a_source(tmp_path):
    checkout = _checkout(tmp_path, {"id_0": "Alpha"})

    with pytest.raises(RuntimeError, match="id_2"):
        humaneval.prepare(checkout, tmp_path / "out", _fake_maven())


def test_checksum_changes_with_the_content_but_not_the_location(tmp_path):
    first = _checkout(tmp_path / "a", {"id_0": "Alpha"})
    same = _checkout(tmp_path / "b", {"id_0": "Alpha"})
    other = _checkout(tmp_path / "c", {"id_0": "Beta"})

    assert humaneval.checksum(first) == humaneval.checksum(same)
    assert humaneval.checksum(first) != humaneval.checksum(other)
    with pytest.raises(RuntimeError, match="checksum"):
        humaneval.verify(other)


def test_generated_manifest_loads_and_plans_one_run_per_subject(tmp_path):
    checkout = _checkout(tmp_path, {"id_0": "Alpha", "id_1": "Beta", "id_2": "Gamma"})
    humaneval.prepare(checkout, tmp_path / "out", _fake_maven())

    for name, count in (("manifest.json", 3), ("manifest-paper-104.json", 2)):
        assert len(plan_runs(load_manifest(tmp_path / "out" / name))) == count


def test_committed_manifest_passes_the_planner():
    manifest = load_manifest(ROOT / "campaigns/humaneval-java/manifest.json")

    plans = plan_runs(manifest)

    assert len(plans) == 159
    assert len({plan.java_file for plan in plans}) == 159
    assert manifest.project_root == "datasets/humaneval-java"
