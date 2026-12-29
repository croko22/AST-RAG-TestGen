"""Tests for scripts/measure_test_smells.py."""

import csv
import importlib.util
import os
import shutil
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "measure_test_smells.py"
spec = importlib.util.spec_from_file_location("measure_test_smells", SCRIPT)
smells = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smells)


JUNIT5 = """import org.junit.jupiter.api.*;

@Disabled("slow")
class FooTest {
    @BeforeEach
    void init() {}

    @Test
    void a() {}

    @ParameterizedTest
    @ValueSource(ints = {1, 2})
    void b(int x) {}

    @org.junit.jupiter.api.Test
    @Disabled
    void c() {}

    @Test
    public void d() {}

    @Test
    private void hidden() {}

    void helper() {}
}
"""


def test_adapt_makes_junit5_tests_visible_to_the_detector():
    adapted, tests = smells.adapt(JUNIT5)

    assert "@Ignore\nclass FooTest" in adapted
    assert "@Before public\n    void init()" in adapted
    assert "@Test public\n    void a()" in adapted
    assert "@Test\n    @ValueSource(ints = {1, 2}) public\n    void b(int x)" in adapted
    assert "@Test\n    @Ignore public\n    void c()" in adapted
    assert "@Test\n    public void d()" in adapted
    assert "@Test\n    private void hidden()" in adapted
    assert "    void helper()" in adapted
    # a, b and d run under JUnit; c is disabled and hidden is private.
    assert tests == 3


def test_adapt_keeps_every_line_in_place():
    source = '@ParameterizedTest(\n    name = "{0}")\nvoid a(int x) {}\n'

    adapted, _ = smells.adapt(f"class T {{\n{source}}}\n")

    assert adapted.count("\n") == source.count("\n") + 2


def test_find_production_uses_the_package_to_choose_between_two_classes(tmp_path):
    for package in ("a", "b"):
        folder = tmp_path / "src" / "main" / "java" / "x" / package
        folder.mkdir(parents=True)
        (folder / "Foo.java").write_text("class Foo {}")
    index = smells.index_sources(tmp_path)

    chosen = smells.find_production(Path("FooTest.java"), "package x.b;\nclass FooTest {}", index)

    assert chosen == tmp_path / "src" / "main" / "java" / "x" / "b" / "Foo.java"
    assert smells.find_production(Path("FooTest.java"), "class FooTest {}", index) is None
    assert smells.find_production(Path("BarTest.java"), "class BarTest {}", index) is None


def row(status="measured", compile_status="ok", project="p", **counts):
    base = {"project": project, "status": status, "compile_status": compile_status}
    return base | dict.fromkeys(smells.SMELLS.values(), 0) | counts


def test_summarize_never_counts_an_unparsed_file_as_clean():
    rows = [
        row(AR=4, EA=2),
        row(compile_status="semantic", AR=1, EA="", LT=""),
        row("unparsed", "syntax", AR="", EA="", LT=""),
        row("no_tests", "ok", AR=""),
    ]

    summary = {(r["project"], r["scope"]): r for r in smells.summarize(rows, ["p"])}

    every = summary["TOTAL", "all"]
    assert (every["saved"], every["measured"], every["unparsed"], every["no_tests"]) == (4, 2, 1, 1)
    assert every["AR"] == 2.5
    assert (every["files_EA_LT"], every["EA"]) == (1, 2.0)
    compiling = summary["p", "compiled"]
    assert (compiling["saved"], compiling["measured"], compiling["AR"]) == (2, 1, 4.0)


def test_summarize_leaves_the_average_empty_without_files():
    summary = smells.summarize([row("unparsed", "syntax")], ["p"])

    assert summary[0]["measured"] == 0
    assert summary[0]["AR"] == ""


def test_download_rejects_a_jar_with_another_checksum(monkeypatch, tmp_path):
    monkeypatch.setattr(
        smells.urllib.request,
        "urlretrieve",
        lambda url, path: Path(path).write_bytes(b"not the jar"),
    )

    with pytest.raises(RuntimeError, match="checksum"):
        smells.fetch_detector(tmp_path)

    assert not (tmp_path / "TestSmellDetector.jar").exists()


def fake_run(monkeypatch, tmp_path, outcome):
    """Run main without network or Java, with one saved test."""
    test = tmp_path / "results" / "run_1" / "FooTest.java"
    test.parent.mkdir(parents=True)
    test.write_text("class FooTest { @Test void a() {} }")
    name = test.relative_to(tmp_path).as_posix()
    monkeypatch.setattr(smells, "PROJECTS", {"p": None})
    monkeypatch.setattr(smells, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(smells, "compile_statuses", lambda: {name: "ok"})
    monkeypatch.setattr(smells, "saved_tests", lambda project: [test])
    monkeypatch.setattr(smells, "fetch_sources", lambda project, folder: folder)
    monkeypatch.setattr(smells, "fetch_detector", lambda folder: folder / "x.jar")
    monkeypatch.setattr(smells, "run_detector", lambda jar, files, workdir: [outcome])
    return ["--workdir", str(tmp_path / "work"), "--output", str(tmp_path / "out")]


def read(path):
    with path.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_main_lists_an_unparsed_file_separately(monkeypatch, tmp_path):
    args = fake_run(monkeypatch, tmp_path, {"error": "ParseProblemException"})

    assert smells.main(args) == 0

    (measured,) = read(tmp_path / "out" / "per-test.csv")
    assert (measured["status"], measured["AR"]) == ("unparsed", "")
    (unparsed,) = read(tmp_path / "out" / "unparsed.csv")
    assert unparsed["reason"] == "ParseProblemException"


def test_main_records_the_class_under_test(monkeypatch, tmp_path):
    args = fake_run(monkeypatch, tmp_path, {"detected_tests": 1, "counts": {}})
    production = tmp_path / "work" / "src" / "p" / "src" / "main" / "java" / "Foo.java"
    production.parent.mkdir(parents=True)
    production.write_text("class Foo {}")

    assert smells.main(args) == 0

    (measured,) = read(tmp_path / "out" / "per-test.csv")
    assert measured["production"] == "p/src/main/java/Foo.java"


def test_main_writes_the_counts(monkeypatch, tmp_path):
    counts = dict.fromkeys(smells.SMELLS, "1")
    args = fake_run(monkeypatch, tmp_path, {"detected_tests": 1, "counts": counts})

    assert smells.main(args) == 0

    (measured,) = read(tmp_path / "out" / "per-test.csv")
    assert (measured["status"], measured["compile_status"], measured["AR"]) == (
        "measured",
        "ok",
        "1",
    )
    assert read(tmp_path / "out" / "summary.csv")[-1]["AR"] == "1.0"


def test_main_reads_a_list_of_project_tests(monkeypatch, tmp_path):
    args = fake_run(monkeypatch, tmp_path, {"detected_tests": 1, "counts": {}})
    human = tmp_path / "work" / "src" / "p" / "src" / "test" / "java" / "BarTest.java"
    human.parent.mkdir(parents=True)
    human.write_text("class BarTest { @Test public void a() {} }")
    listing = tmp_path / "human.csv"
    listing.write_text("project,test,problem\np,src/test/java/BarTest.java,\n")

    assert smells.main([*args, "--tests", str(listing)]) == 0

    (measured,) = read(tmp_path / "out" / "per-test.csv")
    assert (measured["test"], measured["compile_status"]) == ("src/test/java/BarTest.java", "ok")


JAR = os.environ.get("TEST_SMELL_JAR")


@pytest.mark.skipif(not JAR or shutil.which("javac") is None, reason="needs the jar and a JDK")
def test_run_detector_on_the_real_jar(tmp_path):
    good = tmp_path / "GoodTest.java"
    good.write_text(smells.adapt("class GoodTest { @Test void a() { assertTrue(x); fail(); } }")[0])
    fenced = tmp_path / "FencedTest.java"
    fenced.write_text("class FencedTest {}\n```\n")

    good_result, fenced_result = smells.run_detector(
        Path(JAR), [(good, None), (fenced, None)], tmp_path
    )

    assert good_result["detected_tests"] == 1
    assert good_result["counts"]["Assertion Roulette"] == "1"
    assert good_result["counts"]["Eager Test"] == ""
    # The release flags every method here; a method without a number has no magic number.
    assert good_result["counts"]["Magic Number Test"] == "0"
    assert "error" in fenced_result
