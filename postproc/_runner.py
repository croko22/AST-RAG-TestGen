"""
Shared subprocess runner for post-processing and benchmark modules.

Consolidates shell execution, test staging, and tool output parsing into a
single module.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import signal
import subprocess
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

_CREATE_SUSPENDED = 0x00000004
_TIMEOUTS: ContextVar[list[str] | None] = ContextVar("command_timeouts", default=None)


@dataclass
class CommandResult:
    """Result of a subprocess command execution."""

    success: bool
    stdout: str
    stderr: str
    returncode: int


@contextlib.contextmanager
def record_timeouts() -> Iterator[list[str]]:
    """Collect the ``run_command`` calls that time out inside this block.

    Callers that only see a compile or test outcome use it to tell a timeout apart.
    """
    timeouts: list[str] = []
    token = _TIMEOUTS.set(timeouts)
    try:
        yield timeouts
    finally:
        _TIMEOUTS.reset(token)


def _record_timeout(message: str) -> None:
    timeouts = _TIMEOUTS.get()
    if timeouts is not None:
        timeouts.append(message)


def run_process_tree(
    command: str | list[str],
    *,
    cwd: Path | str | None = None,
    timeout: float,
    shell: bool = False,
    stderr: int = subprocess.PIPE,
) -> subprocess.CompletedProcess[str]:
    """Run a command like ``subprocess.run``, but stop all its processes on timeout.

    ``subprocess.run`` kills only the first process. A child such as the JVM behind
    ``mvn`` keeps running and holds the output pipe open.

    Raises:
        subprocess.TimeoutExpired: After the whole process tree was stopped.
    """
    windows = os.name == "nt"
    process = subprocess.Popen(
        command,
        cwd=cwd,
        shell=shell,
        stdout=subprocess.PIPE,
        stderr=stderr,
        text=True,
        # One byte the locale cannot decode must not drop the whole output.
        errors="replace",
        start_new_session=not windows,
        # Suspended until it is in the job, so no child can start outside it.
        creationflags=_CREATE_SUSPENDED if windows else 0,
    )
    with _process_tree(process) as kill_tree:
        try:
            output, errors = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree()
            output, errors = process.communicate()
            raise subprocess.TimeoutExpired(command, timeout, output, errors) from None
        except BaseException:
            kill_tree()
            raise
    return subprocess.CompletedProcess(command, process.returncode, output, errors)


@contextlib.contextmanager
def _process_tree(process: subprocess.Popen) -> Iterator:
    """Yield a function that kills ``process`` and everything it started."""
    if os.name != "nt":

        def kill_group() -> None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)

        yield kill_group
        return

    # A job object also holds orphaned grandchildren, which ``taskkill /T`` misses.
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    handle = int(process._handle)

    job = kernel32.CreateJobObjectW(None, None)
    if not job or not kernel32.AssignProcessToJobObject(job, handle):
        error = ctypes.WinError(ctypes.get_last_error())
        process.kill()
        raise error
    try:
        ntdll.NtResumeProcess(handle)
        yield lambda: kernel32.TerminateJobObject(job, 1)
    finally:
        kernel32.CloseHandle(job)


def run_command(cmd: str, cwd: Path, timeout: int = 600) -> CommandResult:
    """Execute a shell command or binary in a working directory.

    Args:
        cmd: Command string (supports shell operators like |, &&, etc.)
        cwd: Working directory for the process.
        timeout: Maximum execution time in seconds.

    Returns:
        CommandResult with success flag, output streams, and return code.
    """
    shell_ops = ["|", ">", "<", "&&", "||", ";", "$", "`", "(", ")"]
    # On Windows, wrappers like mvn.cmd/mvn.bat are only resolvable through a
    # shell; CreateProcess does not apply PATHEXT to a bare command name.
    use_shell = os.name == "nt" or any(op in cmd for op in shell_ops)

    try:
        result = run_process_tree(
            cmd if use_shell else cmd.split(), cwd=str(cwd), timeout=timeout, shell=use_shell
        )
        return CommandResult(
            success=result.returncode == 0,
            stdout=result.stdout or "",
            stderr=result.stderr or "",
            returncode=result.returncode,
        )
    except subprocess.TimeoutExpired:
        message = f"Command timed out after {timeout} seconds"
        _record_timeout(f"{message}: {cmd}")
        return CommandResult(
            success=False,
            stdout="",
            stderr=message,
            returncode=-1,
        )
    except Exception as e:
        return CommandResult(
            success=False,
            stdout="",
            stderr=str(e),
            returncode=-1,
        )


def stage_test_file(test_file: Path, target_base: Path) -> Path:
    """Stage a Java test file into the correct package directory.

    Reads the package declaration and copies the file to the matching
    path under target_base/src/test/java/.

    Args:
        test_file: Source .java test file.
        target_base: Root directory for the staged project copy.

    Returns:
        Path to the staged test file.
    """
    content = test_file.read_text(encoding="utf-8")
    package_match = re.search(r"package\s+([\w.]+);", content)

    if package_match:
        package_path = package_match.group(1).replace(".", "/")
        target_dir = target_base / "src" / "test" / "java" / package_path
    else:
        target_dir = target_base / "src" / "test" / "java"

    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / test_file.name
    shutil.copy2(test_file, target)
    return target


def run_git(*args: str, **kwargs) -> str:
    """Run a git command, returning stripped stdout on success or '' on failure.

    Wraps subprocess.run with capture_output=True and text=True by default.
    The 'git' command is prepended to args automatically.
    """
    kwargs.setdefault("capture_output", True)
    kwargs.setdefault("text", True)
    cmd = ["git", *args]
    try:
        result = subprocess.run(cmd, **kwargs)
        if result.returncode == 0:
            return result.stdout.strip()
        return ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def get_toolchain_version(tool: str, flag: str = "-version") -> str:
    """Get the first line of a tool's version output, or 'unknown' on failure."""
    try:
        if os.name == "nt":
            result = subprocess.run(
                f"{tool} {flag}",
                shell=True,
                capture_output=True,
                text=True,
                timeout=5,
            )
        else:
            result = subprocess.run(
                [tool, flag],
                capture_output=True,
                text=True,
                timeout=5,
            )
        output = result.stderr or result.stdout
        if output:
            return output.split("\n")[0].strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return "unknown"


def parse_test_totals(output: str) -> tuple[int, int, int]:
    """Parse test run output for passed, failed, error counts.

    Supports Maven Surefire and Gradle output formats.

    Returns:
        Tuple of (passed, failed, errors).
    """
    passed = failed = errors = 0

    surefire_match = re.search(
        r"Tests run:\s*(\d+),\s*Failures:\s*(\d+),\s*Errors:\s*(\d+)",
        output,
    )
    if surefire_match:
        total = int(surefire_match.group(1))
        failed = int(surefire_match.group(2))
        errors = int(surefire_match.group(3))
        passed = total - failed - errors
        return passed, failed, errors

    gradle_match = re.search(
        r"(\d+)\s+tests\s+(?:completed|found).*?(\d+)\s+failures?",
        output,
        re.IGNORECASE,
    )
    if gradle_match:
        passed = int(gradle_match.group(1))
        failed = int(gradle_match.group(2))
        return passed, failed, errors

    return passed, failed, errors
