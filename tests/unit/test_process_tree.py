"""A timed-out command must not leave child processes behind (Windows and Linux)."""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from postproc._runner import record_timeouts, run_command, run_process_tree

# Appends to a file until it is killed, so a survivor is visible without listing processes.
HEARTBEAT = """import sys, time
for _ in range(600):
    with open(sys.argv[1], "a") as handle:
        handle.write(".")
    time.sleep(0.05)
"""
PARENT = """import subprocess, sys
child = subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])
if sys.argv[3] == "wait":
    child.wait()
"""


def _command(tmp_path, mode):
    (tmp_path / "heartbeat.py").write_text(HEARTBEAT)
    (tmp_path / "parent.py").write_text(PARENT)
    return [sys.executable, "parent.py", "heartbeat.py", "beats", mode]


def _assert_stopped(beats):
    size = beats.stat().st_size
    assert size > 0, "the child never started"
    time.sleep(0.5)
    assert beats.stat().st_size == size, "the child is still running"


# "exit" leaves the child orphaned but still holding the output pipe.
@pytest.mark.parametrize("mode", ["wait", "exit"])
def test_timeout_stops_the_whole_process_tree(tmp_path, mode):
    start = time.monotonic()

    with pytest.raises(subprocess.TimeoutExpired):
        run_process_tree(_command(tmp_path, mode), cwd=tmp_path, timeout=3)

    assert time.monotonic() - start < 15
    _assert_stopped(tmp_path / "beats")


def test_run_process_tree_returns_output_and_exit_code(tmp_path):
    result = run_process_tree(
        [sys.executable, "-c", "print('out'); raise SystemExit(3)"], cwd=tmp_path, timeout=30
    )

    assert result.returncode == 3
    assert result.stdout.strip() == "out"


def test_run_command_stops_the_tree_and_records_the_timeout(tmp_path):
    _command(tmp_path, "wait")
    command = f'"{sys.executable}" parent.py heartbeat.py beats wait && echo done'

    with record_timeouts() as timeouts:
        result = run_command(command, tmp_path, timeout=3)

    assert not result.success
    assert "timed out after 3 seconds" in result.stderr
    assert len(timeouts) == 1
    _assert_stopped(tmp_path / "beats")


def test_run_command_records_nothing_without_a_timeout(tmp_path):
    with record_timeouts() as timeouts:
        run_command("echo hello", tmp_path)

    assert timeouts == []
