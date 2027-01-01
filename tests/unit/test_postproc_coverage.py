"""Unit tests for JaCoCo coverage parsing."""

from __future__ import annotations

import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path

from postproc.coverage import CoverageResult, parse_coverage


def _write_jacoco_xml(
    path: Path,
    line_missed: int = 2,
    line_covered: int = 8,
    branch_missed: int = 1,
    branch_covered: int = 3,
) -> Path:
    report = ET.Element("report", name="Test")
    pkg = ET.SubElement(report, "package", name="com/example")
    cls = ET.SubElement(pkg, "class", name="com/example/Service")
    method = ET.SubElement(cls, "method", name="getData")
    ET.SubElement(
        method, "counter", type="LINE", missed=str(line_missed), covered=str(line_covered)
    )
    ET.SubElement(
        method, "counter", type="BRANCH", missed=str(branch_missed), covered=str(branch_covered)
    )
    ET.SubElement(cls, "counter", type="LINE", missed=str(line_missed), covered=str(line_covered))
    ET.SubElement(
        cls, "counter", type="BRANCH", missed=str(branch_missed), covered=str(branch_covered)
    )
    ET.SubElement(pkg, "counter", type="LINE", missed=str(line_missed), covered=str(line_covered))
    ET.SubElement(
        pkg, "counter", type="BRANCH", missed=str(branch_missed), covered=str(branch_covered)
    )
    ET.SubElement(
        report, "counter", type="LINE", missed=str(line_missed), covered=str(line_covered)
    )
    ET.SubElement(
        report, "counter", type="BRANCH", missed=str(branch_missed), covered=str(branch_covered)
    )
    tree = ET.ElementTree(report)
    ET.indent(tree, space="  ")
    tree.write(str(path), encoding="unicode", xml_declaration=True)
    return path


class TestCoverageResult:
    def test_defaults(self):
        r = CoverageResult()
        assert r.line_pct is None
        assert r.branch_pct is None

    def test_with_values(self):
        r = CoverageResult(line_pct=80.0, branch_pct=75.0, missed_lines=2, covered_lines=8)
        assert r.line_pct == 80.0
        assert r.branch_pct == 75.0


class TestParseCoverage:
    def test_missing_file(self, tmp_path):
        result = parse_coverage(tmp_path / "no_jacoco.xml")
        assert result.line_pct is None
        assert result.branch_pct is None

    def test_valid_xml(self, tmp_path):
        xml_path = _write_jacoco_xml(tmp_path / "jacoco.xml")
        result = parse_coverage(xml_path)
        assert result.line_pct == 80.0
        assert result.branch_pct == 75.0
        assert result.missed_lines == 2
        assert result.covered_lines == 8
        assert result.missed_branches == 1
        assert result.covered_branches == 3

    def test_malformed_xml(self, tmp_path):
        xml_path = tmp_path / "bad.xml"
        xml_path.write_text("<not valid xml<<")
        result = parse_coverage(xml_path)
        assert result.line_pct is None

    def test_no_counters(self, tmp_path):
        xml_path = tmp_path / "empty_report.xml"
        report = ET.Element("report", name="Test")
        tree = ET.ElementTree(report)
        tree.write(str(xml_path), encoding="unicode", xml_declaration=True)
        result = parse_coverage(xml_path)
        assert result.line_pct is None
        assert result.branch_pct is None

    def test_zero_coverage(self, tmp_path):
        xml_path = _write_jacoco_xml(tmp_path / "jacoco.xml", line_missed=10, line_covered=0)
        result = parse_coverage(xml_path)
        assert result.line_pct == 0.0
        assert result.missed_lines == 10
        assert result.covered_lines == 0

    def test_full_coverage(self, tmp_path):
        xml_path = _write_jacoco_xml(tmp_path / "jacoco.xml", line_missed=0, line_covered=10)
        result = parse_coverage(xml_path)
        assert result.line_pct == 100.0

    def test_branch_only(self, tmp_path):
        xml_path = tmp_path / "branch_only.xml"
        report = ET.Element("report", name="Test")
        ET.SubElement(report, "counter", type="BRANCH", missed="2", covered="8")
        tree = ET.ElementTree(report)
        tree.write(str(xml_path), encoding="unicode", xml_declaration=True)
        result = parse_coverage(xml_path)
        assert result.line_pct is None
        assert result.branch_pct == 80.0

    NESTED_REPORT = """<report name="p">
      <package name="a">
        <class name="a/Foo">
          <method name="m"><counter type="LINE" missed="0" covered="1"/></method>
          <counter type="LINE" missed="4" covered="4"/>
        </class>
        <class name="a/Foo$Inner"><counter type="LINE" missed="2" covered="0"/></class>
        <class name="a/FooBar"><counter type="LINE" missed="0" covered="50"/></class>
        <counter type="LINE" missed="6" covered="54"/>
      </package>
      <counter type="LINE" missed="6" covered="54"/>
    </report>"""

    def test_project_total_is_not_the_first_method_counter(self, tmp_path):
        xml_path = tmp_path / "jacoco.xml"
        xml_path.write_text(self.NESTED_REPORT)

        assert parse_coverage(xml_path).line_pct == 90.0

    def test_scoped_to_class_and_its_nested_classes(self, tmp_path):
        xml_path = tmp_path / "jacoco.xml"
        xml_path.write_text(self.NESTED_REPORT)

        result = parse_coverage(xml_path, class_name="a.Foo")

        assert (result.missed_lines, result.covered_lines) == (6, 4)
        assert result.line_pct == 40.0

    def test_reads_the_method_counter(self, tmp_path):
        xml_path = tmp_path / "jacoco.xml"
        xml_path.write_text(
            """<report name="p"><package name="a">
              <class name="a/Foo"><counter type="METHOD" missed="1" covered="2"/></class>
              <class name="a/Foo$Inner"><counter type="METHOD" missed="1" covered="0"/></class>
              <class name="a/Bar"><counter type="METHOD" missed="0" covered="4"/></class>
            </package><counter type="METHOD" missed="2" covered="6"/></report>"""
        )

        project, scoped = parse_coverage(xml_path), parse_coverage(xml_path, class_name="a.Foo")

        assert project.method_pct == 75.0
        assert (scoped.method_pct, scoped.missed_methods, scoped.covered_methods) == (50.0, 2, 2)

    def test_no_method_counter_gives_no_method_coverage(self, tmp_path):
        result = parse_coverage(_write_jacoco_xml(tmp_path / "jacoco.xml"))
        assert (result.line_pct, result.method_pct) == (80.0, None)

    def test_unknown_class_has_no_coverage(self, tmp_path):
        xml_path = tmp_path / "jacoco.xml"
        xml_path.write_text(self.NESTED_REPORT)

        assert parse_coverage(xml_path, class_name="a.Missing").line_pct is None


def test_validator_module_is_gone():
    """Evaluation runs through benchmark.evaluator only."""
    assert importlib.util.find_spec("postproc.validator") is None
