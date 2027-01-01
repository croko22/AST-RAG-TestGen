"""JaCoCo XML coverage parsing."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class CoverageResult:
    line_pct: float | None = None
    branch_pct: float | None = None
    missed_lines: int = 0
    missed_branches: int = 0
    covered_lines: int = 0
    covered_branches: int = 0
    method_pct: float | None = None
    missed_methods: int = 0
    covered_methods: int = 0


def parse_coverage(jacoco_xml: Path, class_name: str | None = None) -> CoverageResult:
    """Read JaCoCo totals for the project, or for one class and its nested classes."""
    if not jacoco_xml.exists():
        return CoverageResult()

    try:
        root = ET.fromstring(jacoco_xml.read_text(encoding="utf-8"))
    except (ET.ParseError, OSError, UnicodeDecodeError):
        return CoverageResult()

    scopes = [root] if class_name is None else _class_elements(root, class_name)
    line_pct, missed_lines, covered_lines = _extract_counter(scopes, "LINE")
    branch_pct, missed_branches, covered_branches = _extract_counter(scopes, "BRANCH")
    method_pct, missed_methods, covered_methods = _extract_counter(scopes, "METHOD")

    return CoverageResult(
        line_pct=line_pct,
        branch_pct=branch_pct,
        missed_lines=missed_lines,
        missed_branches=missed_branches,
        covered_lines=covered_lines,
        covered_branches=covered_branches,
        method_pct=method_pct,
        missed_methods=missed_methods,
        covered_methods=covered_methods,
    )


def _class_elements(root: ET.Element, class_name: str) -> list[ET.Element]:
    path = class_name.replace(".", "/")
    return [
        element
        for element in root.iter("class")
        if element.get("name") == path or element.get("name", "").startswith(f"{path}$")
    ]


def _extract_counter(scopes: list[ET.Element], counter_type: str) -> tuple[float | None, int, int]:
    """Sum the counters that belong directly to each scope, not to its children."""
    missed = covered = 0
    for scope in scopes:
        for counter in scope.findall("counter"):
            if counter.get("type") != counter_type:
                continue
            try:
                missed += int(counter.get("missed", "0"))
                covered += int(counter.get("covered", "0"))
            except ValueError:
                return None, 0, 0

    total = missed + covered
    if total <= 0:
        return None, missed, covered
    return (covered / total) * 100.0, missed, covered
