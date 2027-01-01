"""Unit tests for tool output parsing in the shared runner."""

from __future__ import annotations

import sys
from pathlib import Path

from postproc import _runner


class TestParseTestTotals:
    def test_maven_surefire_format(self):
        passed, failed, errors = _runner.parse_test_totals("Tests run: 10, Failures: 2, Errors: 1")
        assert passed == 7
        assert failed == 2
        assert errors == 1

    def test_parse_test_totals_all_pass(self):
        """All passing tests."""
        passed, failed, errors = _runner.parse_test_totals("Tests run: 5, Failures: 0, Errors: 0")
        assert passed == 5
        assert failed == 0
        assert errors == 0

    def test_parse_test_totals_no_match(self):
        """No test totals in output."""
        passed, failed, errors = _runner.parse_test_totals("Build success")
        assert passed == 0
        assert failed == 0
        assert errors == 0


def test_substring_classifier_is_gone():
    """Compilation diagnostics come from postproc.diagnostics, not substring matching."""
    assert not hasattr(_runner, "classify_output")


def test_run_command_resolves_plain_commands_without_shell_operators(tmp_path):
    """Plain commands (and Windows .cmd wrappers such as mvn) must resolve."""
    result = _runner.run_command("echo hello", tmp_path)

    assert result.success
    assert "hello" in result.stdout.lower()


def test_output_with_an_undecodable_byte_is_not_lost(tmp_path: Path) -> None:
    """Maven prints bytes such as a cp1252 ``»``; one must not drop the whole output."""
    script = tmp_path / "emit.py"
    script.write_text(
        "import sys\nsys.stdout.buffer.write(b'[ERROR] Test.run:85 \\xbb \\x81 boom\\n')\n",
        encoding="utf-8",
    )

    result = _runner.run_process_tree([sys.executable, str(script)], cwd=tmp_path, timeout=60)

    assert result.returncode == 0
    assert "[ERROR] Test.run:85" in result.stdout
    assert "boom" in result.stdout
