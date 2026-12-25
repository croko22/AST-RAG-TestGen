"""Post-processing pipeline: coverage parsing, diagnostics and quality assessment."""

from postproc.coverage import CoverageResult, parse_coverage
from postproc.diagnostics import (
    JavacDiagnostic,
    parse_javac_diagnostics,
    summarize_diagnostics,
)
from postproc.quality import QualityReport, assess_test_quality

__all__ = [
    "CoverageResult",
    "JavacDiagnostic",
    "QualityReport",
    "assess_test_quality",
    "parse_coverage",
    "parse_javac_diagnostics",
    "summarize_diagnostics",
]
