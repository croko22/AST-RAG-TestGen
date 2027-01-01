"""Tests for scripts/run_evosuite.py. They start no JVM."""

import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import run_evosuite as evo

JACOCO = """<report name="r"><package name="a">
  <class name="a/Foo">
    <counter type="LINE" missed="1" covered="3"/>
    <counter type="METHOD" missed="1" covered="1"/>
  </class>
</package></report>"""


def make_subject(tmp_path: Path, name: str = "Foo") -> evo.Subject:
    source = tmp_path / f"{name}.java"
    source.write_text(f"package a; class {name} {{}}", encoding="utf-8")
    return evo.Subject(
        dataset="demo",
        project="demo",
        id=name,
        class_name=f"a.{name}",
        source=source,
        classes=tmp_path / "classes",
        libraries=(),
    )


def test_generate_command_fixes_budget_seed_and_annotation(tmp_path):
    command = evo.generate_command(Path("java"), Path("es.jar"), make_subject(tmp_path), 7, 150)

    assert command[:3] == ["java", "-jar", "es.jar"]
    assert command[command.index("-class") + 1] == "a.Foo"
    assert command[command.index("-seed") + 1] == "7"
    assert "-Dsearch_budget=150" in command
    # Without it JaCoCo reports no coverage for the class.
    assert "-Duse_separate_classloader=false" in command
    # Sending statistics to the master aborts the run on some classes.
    assert "-Dnew_statistics=false" in command
    assert not any("algorithm" in part or "criterion" in part for part in command)


@pytest.mark.parametrize(
    ("log", "reason"),
    [
        (
            "* Total number of test goals for DYNAMOSA: 0\nERROR x\n",
            "no_test_goals",
        ),
        (
            "Caused by: java.lang.UnsupportedClassVersionError: a/Foo compiled\n\tat x\n",
            "java.lang.UnsupportedClassVersionError: a/Foo compiled",
        ),
        ("nothing useful\n", "no_test_suite"),
    ],
)
def test_failure_reason_reads_the_log(log, reason):
    assert evo.failure_reason(log) == reason


def test_a_placeholder_suite_is_not_a_test(tmp_path):
    suite = tmp_path / "Foo_ESTest.java"
    suite.write_text("public void notGeneratedAnyTest() {}", encoding="utf-8")

    assert evo.suite_problem(suite) == "no_tests_generated"
    assert evo.suite_problem(tmp_path / "missing.java") == "no_test_suite"


def test_read_coverage_includes_methods(tmp_path):
    report = tmp_path / "jacoco.xml"
    report.write_text(JACOCO, encoding="utf-8")

    values = evo.read_coverage(report, "a.Foo")

    assert values == {"line_pct": 75.0, "branch_pct": "", "method_pct": 50.0}


def test_verify_refuses_another_file(tmp_path):
    jar = tmp_path / "x.jar"
    jar.write_bytes(b"changed")

    with pytest.raises(RuntimeError, match="checksum"):
        evo.verify(jar, "0" * 64)


def result(id_: str, seed: int, **values) -> dict:
    row = dict.fromkeys(evo.COLUMNS, "")
    row.update(dataset="demo", project="demo", id=id_, seed=seed, processed="yes", compiled="yes")
    row.update(
        tests=4, passed=2, line_pct=80.0, method_pct=100.0, mutants=10, killed=5, mutation_pct=50.0
    )
    row.update(values)
    return row


def failed(id_: str, seed: int) -> dict:
    blank = dict.fromkeys(
        ("compiled", "tests", "passed", "line_pct", "method_pct", "killed", "mutation_pct"), ""
    )
    return result(id_, seed, processed="no", **blank)


def test_summary_counts_failures_as_zero_in_all_classes():
    rows = [result("A", 1), failed("B", 1)]

    processed, everything = evo.summarize(rows)[:2]

    assert (processed["scope"], processed["classes"], processed["processed"]) == ("processed", 2, 1)
    assert processed["line_pct"] == 80.0
    assert processed["mutation_pct"] == 50.0
    assert processed["pass_pct"] == 50.0
    assert everything["scope"] == "all"
    assert everything["compiled_pct"] == 50.0
    assert everything["line_pct"] == 40.0
    assert everything["branch_pct"] == 0.0  # Only the failed class has a value: zero.
    assert (processed["branch_pct"], processed["branch_n"]) == ("", 0)
    assert everything["mutation_pct"] == 25.0


def test_summary_averages_seeds_per_class_before_classes():
    rows = [result("A", 1, line_pct=100.0), result("A", 2, line_pct=50.0), result("B", 1)]
    rows.append(failed("B", 2))

    summary = {(r["seed"], r["scope"]): r for r in evo.summarize(rows)}

    assert summary["mean", "all"]["line_pct"] == 57.5  # (75 + 40) / 2
    assert summary["mean", "processed"]["line_pct"] == 77.5  # (75 + 80) / 2
    assert summary["mean", "all"]["processed"] == 2
    assert summary[2, "all"]["line_pct"] == 25.0


def test_a_finished_run_is_not_repeated(tmp_path, monkeypatch):
    subject = make_subject(tmp_path)
    folder = evo.run_folder(tmp_path, subject, 1, 150)
    folder.mkdir(parents=True)
    (folder / "result.json").write_text(json.dumps({"id": "Foo"}), encoding="utf-8")
    monkeypatch.setattr(evo, "generate", lambda *a: pytest.fail("generated again"))

    assert evo.run_one(subject, 1, 150, tmp_path, tools={}) == {"id": "Foo"}


def test_only_timeouts_are_run_again_alone(tmp_path, monkeypatch):
    jobs = [(make_subject(tmp_path, name), 1) for name in ("A", "B")]
    calls = []

    def fake(subject, seed, budget, workdir, tools):
        calls.append(subject.id)
        first = calls.count(subject.id) == 1
        return {"id": subject.id, "problem": "run_timeout" if subject.id == "B" and first else ""}

    monkeypatch.setattr(evo, "run_one", fake)

    rows = evo.run_all(jobs, 150, tmp_path, {}, jobs_at_once=2)

    assert sorted(calls) == ["A", "B", "B"]
    assert calls[-1] == "B"
    assert [row["problem"] for row in rows] == ["", ""]


def test_project_subjects_come_from_a_class_list(tmp_path):
    listing = tmp_path / "classes.csv"
    listing.write_text("project,java_file\np,src/main/java/a/b/Foo.java\n", encoding="utf-8")
    project = tmp_path / "src" / "p"
    (project / "src/main/java/a/b").mkdir(parents=True)
    (project / "compile-rate.classpath").write_text("x.jar", encoding="utf-8")

    [subject] = evo.project_subjects(listing, tmp_path / "src")

    assert (subject.class_name, subject.id, subject.project) == ("a.b.Foo", "Foo", "p")
    assert subject.classes == project / "target" / "classes"
    assert subject.libraries == ("x.jar",)


def test_humaneval_subjects_keep_the_paper_subset(tmp_path):
    (tmp_path / "subjects.csv").write_text(
        "id,class_name,source_file,classes_dir,in_paper_index,build\n"
        "id_0,original.A,A.java,target/classes,yes,ok\n"
        "id_1,original.B,B.java,target/classes,no,ok\n",
        encoding="utf-8",
    )

    [subject] = evo.humaneval_subjects(tmp_path)

    assert (subject.id, subject.class_name, subject.dataset) == ("id_0", "original.A", "humaneval")


def jar(path: Path, **entries: int) -> str:
    with zipfile.ZipFile(path, "w") as archive:
        for name, major in entries.items():
            archive.writestr(f"{name}.class", b"\xca\xfe\xba\xbe\0\0" + major.to_bytes(2, "big"))
    return str(path)


def test_classes_newer_than_java_11_are_left_out_of_a_copy(tmp_path):
    new = jar(tmp_path / "new.jar", A=52, B=65)
    old = jar(tmp_path / "old.jar", C=55)
    before = Path(new).read_bytes()

    copy, same = evo.readable_libraries((new, old), tmp_path / "copies")

    assert zipfile.ZipFile(copy).namelist() == ["A.class"]
    assert Path(copy).parent == tmp_path / "copies"
    assert same == old
    assert Path(new).read_bytes() == before


@pytest.mark.parametrize("code", [0x40010004, 0xC000013A, 0xC000026B])
def test_a_process_stopped_by_windows_leaves_no_result(tmp_path, monkeypatch, code):
    subject = make_subject(tmp_path)
    tools = {"java_home": tmp_path, "evosuite": tmp_path / "es.jar"}

    class Stopped:
        def __init__(self, *args, **kwargs):
            pass

        def wait(self, timeout=None):
            return code

    monkeypatch.setattr(evo.subprocess, "Popen", Stopped)

    with pytest.raises(RuntimeError, match="stopped"):
        evo.run_one(subject, 1, 150, tmp_path, tools)

    folder = evo.run_folder(tmp_path, subject, 1, 150)
    assert not (folder / "generation.json").exists()
    assert not (folder / "result.json").exists()


@pytest.mark.parametrize(
    ("log", "reason"),
    [
        ("Total number of test goals for DYNAMOSA: 0\n* Generated 0 tests", "no_test_goals"),
        (
            "goals for DYNAMOSA: 9\nERROR JUnitAnalyzer - Issue in scaffolding of the test suite: "
            "Could not initialize class a.B\n",
            "scaffolding_failed: Could not initialize class a.B",
        ),
        ("goals for DYNAMOSA: 9\n* Generated 0 tests", "no_tests_generated"),
    ],
)
def test_an_empty_suite_gets_its_cause_from_the_log(log, reason):
    assert evo.empty_suite_reason(log) == reason
