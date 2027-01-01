"""Prepared project copies must run a generated test, JaCoCo and PIT."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from benchmark.pilot_projects import main, prepare_pom, prepare_project

POM = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <!-- kept -->
  <artifactId>sample</artifactId>
  <dependencies>
    <dependency>
      <groupId>org.slf4j</groupId><artifactId>slf4j-api</artifactId><version>2.0.0</version>
    </dependency>
    {dependencies}
  </dependencies>
  {rest}
</project>
"""
NS = {"m": "http://maven.apache.org/POM/4.0.0"}


def _prepared(tmp_path, dependencies="", rest=""):
    pom = tmp_path / "pom.xml"
    pom.write_text(POM.format(dependencies=dependencies, rest=rest), encoding="utf-8")
    prepare_pom(pom)
    return ET.parse(pom).getroot()


def _dependencies(root):
    return {
        d.findtext("m:artifactId", namespaces=NS): (
            d.findtext("m:version", namespaces=NS),
            d.findtext("m:scope", namespaces=NS),
        )
        for d in root.findall("m:dependencies/m:dependency", NS)
    }


def test_adds_the_test_libraries_of_the_published_compile_rate(tmp_path):
    assert _dependencies(_prepared(tmp_path)) == {
        "slf4j-api": ("2.0.0", None),
        "junit-jupiter": ("5.10.2", "test"),
        "mockito-core": ("5.11.0", "test"),
        "mockito-junit-jupiter": ("5.11.0", "test"),
    }


def test_replaces_other_versions_and_keeps_junit_4(tmp_path):
    old = "".join(
        f"<dependency><groupId>{group}</groupId><artifactId>{name}</artifactId>"
        "<version>1</version></dependency>"
        for group, name in [
            ("junit", "junit"),
            ("org.junit.jupiter", "junit-jupiter-api"),
            ("org.junit.platform", "junit-platform-launcher"),
            ("org.mockito", "mockito-core"),
        ]
    )

    found = _dependencies(_prepared(tmp_path, dependencies=old))

    assert found["junit"] == ("1", None)
    assert found["mockito-core"] == ("5.11.0", "test")
    assert "junit-jupiter-api" not in found
    assert "junit-platform-launcher" not in found


def test_imports_one_junit_version_for_transitive_libraries(tmp_path):
    root = _prepared(tmp_path)
    bom = root.find("m:dependencyManagement/m:dependencies/m:dependency", NS)
    assert [child.text for child in bom] == [
        "org.junit",
        "junit-bom",
        "5.10.2",
        "pom",
        "import",
    ]


def test_configures_pit_for_one_class_and_one_test(tmp_path):
    root = _prepared(tmp_path)
    plugin = root.find("m:build/m:plugins/m:plugin", NS)
    config = plugin.find("m:configuration", NS)

    assert plugin.findtext("m:artifactId", namespaces=NS) == "pitest-maven"
    assert [p.text for p in config.findall("m:targetClasses/m:param", NS)] == [
        "${astrag.class}",
        "${astrag.class}$*",
    ]
    assert [p.text for p in config.findall("m:targetTests/m:param", NS)] == [
        "${astrag.test}",
        "${astrag.test}$*",
    ]
    assert config.findtext("m:outputFormats/m:param", namespaces=NS) == "XML"


def test_a_fixed_surefire_arg_line_keeps_the_jacoco_agent(tmp_path):
    rest = """<build><plugins><plugin><artifactId>maven-surefire-plugin</artifactId>
    <configuration><argLine>-Xss640k</argLine></configuration></plugin></plugins></build>"""

    root = _prepared(tmp_path, rest=rest)

    assert root.findtext(".//m:configuration/m:argLine", namespaces=NS) == "@{argLine} -Xss640k"
    assert root.find("m:properties/m:argLine", NS) is not None


def test_copies_the_project_and_leaves_the_source_alone(tmp_path):
    source = tmp_path / "source" / "sample"
    (source / "src").mkdir(parents=True)
    (source / "src" / "A.java").write_text("class A {}", encoding="utf-8")
    (source / "target").mkdir()
    pom = POM.format(dependencies="", rest="")
    (source / "pom.xml").write_text(pom, encoding="utf-8")
    output = tmp_path / "output"

    args = ["--source", str(tmp_path / "source"), "--output", str(output), "--projects", "sample"]
    assert main(args) == 0

    assert (source / "pom.xml").read_text(encoding="utf-8") == pom
    assert (output / "sample" / "src" / "A.java").read_text(encoding="utf-8") == "class A {}"
    assert "pitest-maven" in (output / "sample" / "pom.xml").read_text(encoding="utf-8")
    assert not (output / "sample" / "target").exists()


def test_drops_the_human_test_files_that_the_evaluator_leaves_in(tmp_path):
    source = tmp_path / "source"
    services = source / "src" / "test" / "resources" / "META-INF" / "services"
    services.mkdir(parents=True)
    (services / "org.junit.platform.launcher.TestExecutionListener").write_text("a.Listener")
    (services.parent.parent / "data.txt").write_text("kept")
    (source / "src" / "test" / "java11").mkdir()
    (source / "src" / "test" / "java11" / "ATest.java").write_text("class ATest {}")
    (source / "pom.xml").write_text(POM.format(dependencies="", rest=""), encoding="utf-8")

    prepare_project(source, tmp_path / "copy")

    copied = {p.name for p in (tmp_path / "copy" / "src" / "test").rglob("*") if p.is_file()}
    assert copied == {"data.txt"}


def test_refuses_to_replace_an_existing_copy(tmp_path, capsys):
    (tmp_path / "output" / "sample").mkdir(parents=True)

    args = ["--source", str(tmp_path), "--output", str(tmp_path / "output")]
    assert main([*args, "--projects", "sample"]) == 1

    assert "already exists" in capsys.readouterr().err
