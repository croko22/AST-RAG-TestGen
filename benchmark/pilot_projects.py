"""Copy the benchmark projects so that one generated test can be evaluated in each.

The upstream builds differ: some have no JUnit 5 or Mockito, and none can run PIT
on a single class. Each copy gets the test libraries of the published compile rate
and a PIT configuration, and loses the human test files that the evaluator leaves in.
The main sources do not change, so the prompts stay the same.

Usage:
    python -m benchmark.pilot_projects --source /tmp/compile-rate/src --output /tmp/pilot-projects

``--source`` is the ``src`` folder that ``scripts/measure_compile_rate.py`` creates.
It is only read.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECTS = ("commons-cli", "commons-collections4", "ice4j", "jsoup", "morel", "rtree")
JUNIT_VERSION = "5.10.2"
MOCKITO_VERSION = "5.11.0"
PITEST_VERSION = "1.17.0"
PITEST_JUNIT5_VERSION = "1.2.1"

# The evaluator removes human tests from ``src/test/java`` only. jsoup has more in
# ``java11``, and ice4j registers a test listener whose class is then missing.
_HUMAN_TEST_FILES = ("src/test/java11", "src/test/resources/META-INF/services")

_NAMESPACE = "http://maven.apache.org/POM/4.0.0"
_REPLACED_GROUPS = {"org.junit.jupiter", "org.junit.platform", "org.mockito"}
_TEST_LIBRARIES = [
    ("org.junit.jupiter", "junit-jupiter", JUNIT_VERSION),
    ("org.mockito", "mockito-core", MOCKITO_VERSION),
    ("org.mockito", "mockito-junit-jupiter", MOCKITO_VERSION),
]
# The evaluator passes both names. Nested classes belong to their outer class.
_PIT_PLUGIN = f"""<plugin xmlns="{_NAMESPACE}">
  <groupId>org.pitest</groupId>
  <artifactId>pitest-maven</artifactId>
  <version>{PITEST_VERSION}</version>
  <configuration>
    <targetClasses><param>${{astrag.class}}</param><param>${{astrag.class}}$*</param></targetClasses>
    <targetTests><param>${{astrag.test}}</param><param>${{astrag.test}}$*</param></targetTests>
    <outputFormats><param>XML</param></outputFormats>
    <timestampedReports>false</timestampedReports>
    <parseSurefireArgLine>false</parseSurefireArgLine>
  </configuration>
  <dependencies>
    <dependency>
      <groupId>org.pitest</groupId>
      <artifactId>pitest-junit5-plugin</artifactId>
      <version>{PITEST_JUNIT5_VERSION}</version>
    </dependency>
  </dependencies>
</plugin>"""


def prepare_pom(pom: Path) -> None:
    """Add the test libraries and PIT to ``pom``, and let JaCoCo reach Surefire."""
    ET.register_namespace("", _NAMESPACE)
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    tree = ET.parse(pom, parser)
    project = tree.getroot()

    dependencies = _child(project, "dependencies")
    for dependency in list(dependencies):
        if dependency.findtext(_tag("groupId")) in _REPLACED_GROUPS:
            dependencies.remove(dependency)
    for group, artifact, version in _TEST_LIBRARIES:
        dependencies.append(_dependency(group, artifact, version, scope="test"))

    managed = _child(_child(project, "dependencyManagement"), "dependencies")
    # Maven uses the first BOM that manages a library.
    bom = _dependency("org.junit", "junit-bom", JUNIT_VERSION, type="pom", scope="import")
    managed.insert(0, bom)

    # A fixed argLine hides the one that JaCoCo sets, and then nothing is covered.
    for arg_line in project.iter(_tag("argLine")):
        arg_line.text = f"@{{argLine}} {arg_line.text or ''}".rstrip()
    properties = _child(project, "properties")
    if properties.find(_tag("argLine")) is None:
        ET.SubElement(properties, _tag("argLine"))

    _child(_child(project, "build"), "plugins").append(ET.fromstring(_PIT_PLUGIN))
    tree.write(pom, encoding="utf-8", xml_declaration=True)


def _tag(name: str) -> str:
    return f"{{{_NAMESPACE}}}{name}"


def _child(parent: ET.Element, name: str) -> ET.Element:
    found = parent.find(_tag(name))
    return ET.SubElement(parent, _tag(name)) if found is None else found


def _dependency(group: str, artifact: str, version: str, **extra: str) -> ET.Element:
    dependency = ET.Element(_tag("dependency"))
    values = {"groupId": group, "artifactId": artifact, "version": version, **extra}
    for name, value in values.items():
        ET.SubElement(dependency, _tag(name)).text = value
    return dependency


def prepare_project(source: Path, destination: Path) -> None:
    """Copy one project without its build output and prepare the copy."""
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("target"))
    for folder in _HUMAN_TEST_FILES:
        shutil.rmtree(destination / folder, ignore_errors=True)
    prepare_pom(destination / "pom.xml")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, required=True, help="Folder with the projects.")
    parser.add_argument("--output", type=Path, required=True, help="Folder for the copies.")
    parser.add_argument("--projects", nargs="+", default=PROJECTS)
    args = parser.parse_args(argv)

    for project in args.projects:
        destination = args.output / project
        if destination.exists():
            print(f"{destination} already exists. Choose another folder.", file=sys.stderr)
            return 1
        prepare_project(args.source / project, destination)
        print(f"{project}: {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
