"""Benchmark timeouts on Windows and Linux, and what counts as a model failure."""

from __future__ import annotations

import json
import shutil
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmark.planner import plan_runs
from benchmark.reporter import _compute_statistics
from benchmark.runner import _is_client_timeout, _model_client, execute_run
from benchmark.schemas import BenchmarkManifest
from benchmark.types import EvalMetrics
from config import get_config
from postproc import _runner

FIXTURE = Path(__file__).parent.parent / "fixtures" / "smoke_project"
TARGET = "src/main/java/com/example/smoke/PriceService.java"


class FakeProvider:
    """A local OpenAI-compatible endpoint, so the real client and adapter run."""

    def __init__(self) -> None:
        self.reply = "class PriceServiceTest {}"
        self.delay = 0.0
        self.status = 200
        self.finish_reason = "stop"
        self.extra = {}
        self.requests = 0
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - name required by http.server
                self.rfile.read(int(self.headers["Content-Length"]))
                provider.requests += 1
                time.sleep(provider.delay)
                message = {"role": "assistant", "content": provider.reply}
                choice = {"index": 0, "finish_reason": provider.finish_reason, "message": message}
                body = json.dumps({"choices": [choice], **provider.extra}).encode()
                try:
                    self.send_response(provider.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # The client gave up.

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture
def provider(monkeypatch):
    fake = FakeProvider()
    thread = threading.Thread(target=fake.server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("OPENROUTER_BASE_URL", fake.url)
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key")
    monkeypatch.delenv("OPENROUTER_PROVIDER_ORDER", raising=False)
    get_config.cache_clear()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()
    get_config.cache_clear()


def _run(tmp_path, eval_config=True, **run):
    project = Path(shutil.copytree(FIXTURE, tmp_path / "project"))
    manifest = BenchmarkManifest.model_validate(
        {
            "manifest_version": 1,
            "project_root": str(project),
            "dataset": [{"id": "svc", "java_file": TARGET}],
            "matrix": {"providers": [{"name": "openrouter", "model": "fake/model"}]},
            "run": run,
            "evaluation": {"compile_cmd": "mvn test-compile", "test_cmd": "mvn test"},
        }
    )
    config = manifest.evaluation if eval_config else None
    return execute_run(plan_runs(manifest)[0], tmp_path / "out", eval_config=config)


def test_a_model_call_within_the_timeout_succeeds(provider, tmp_path):
    result = _run(tmp_path, eval_config=False, timeout_seconds=30)

    assert (result.status, result.metrics.failure_type) == ("ok", None)


def test_a_stalled_model_call_is_a_timeout_and_not_a_model_failure(provider, tmp_path):
    provider.delay = 5
    start = time.monotonic()

    result = _run(tmp_path, timeout_seconds=1)

    assert time.monotonic() - start < 4
    assert result.status == "timeout"
    assert result.metrics.failure_type == "environment_failure"
    assert "1s" in result.metrics.failure_message
    assert provider.requests == 1  # retry_count defaults to 0: no hidden resend
    assert _compute_statistics([result])["environment_failure_count"] == 1
    saved = json.loads((tmp_path / "out" / result.run_id / "result.json").read_text())
    assert saved["status"] == "timeout"


def test_retry_count_sets_the_client_retries(provider, tmp_path):
    provider.delay = 3

    _run(tmp_path, timeout_seconds=1, retry_count=1)

    assert provider.requests == 2


def test_a_provider_error_is_not_a_model_failure(provider, tmp_path):
    provider.status = 401

    result = _run(tmp_path)

    assert result.status == "error"
    assert result.metrics.failure_type == "environment_failure"
    assert "401" in result.metrics.failure_message


def test_a_reply_without_java_stays_a_model_failure(provider, tmp_path):
    provider.reply = "I cannot do that."

    result = _run(tmp_path)

    assert (result.status, result.metrics.failure_type) == ("error", "error")


@pytest.mark.parametrize(
    ("stalled", "status", "failure_type"),
    [
        # A build that stalls before the test runs says nothing about the model.
        ("mvn test-compile", "error", "environment_failure"),
        # The same build works, so a stalled test run is the generated test's fault.
        ("mvn test ", "timeout", "timeout"),
    ],
)
def test_maven_timeouts(provider, tmp_path, monkeypatch, stalled, status, failure_type):
    def fake_run_command(command, cwd, timeout=600):
        if (command + " ").startswith(stalled.strip() + " "):
            _runner._record_timeout(f"{command}: timed out")
            return _runner.CommandResult(False, "", "Command timed out", -1)
        return _runner.CommandResult(True, "", "", 0)

    monkeypatch.setattr("benchmark.evaluator.run_command", fake_run_command)

    result = _run(tmp_path, repair_attempts=2)

    assert (result.status, result.metrics.failure_type) == (status, failure_type)
    assert "timed out" in result.metrics.failure_message
    if failure_type == "environment_failure":
        assert result.metrics.compile_errors == []
        assert provider.requests == 1  # a timeout is not sent back to the model for repair


def test_an_evaluation_without_timeouts_is_unchanged(provider, tmp_path, monkeypatch):
    metrics = EvalMetrics(compile_pass=True, test_pass=False, failure_type="test_failed")
    monkeypatch.setattr("benchmark.evaluator.evaluate_run", lambda *a, **k: metrics)

    result = _run(tmp_path)

    assert (result.status, result.metrics.failure_type) == ("failed", "test_failed")


@pytest.mark.parametrize("name", ["anthropic", "openai", "openrouter", "nvidia", "glm"])
def test_every_sdk_client_gets_the_run_limits(monkeypatch, name):
    for variable in ("ANTHROPIC", "OPENAI", "OPENROUTER", "NVIDIA", "GLM"):
        monkeypatch.setenv(f"{variable}_API_KEY", "fake-key")
    get_config.cache_clear()
    plan = SimpleNamespace(provider=name, model="m", timeout_seconds=7, retry_count=2)

    client = _model_client(plan).adapter.client
    get_config.cache_clear()

    assert (client.timeout, client.max_retries) == (7, 2)


def test_the_gemini_client_stops_waiting(monkeypatch):
    pytest.importorskip("google.genai")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    with socket.socket() as silent:  # Accepts the connection and never answers.
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        url = f"http://127.0.0.1:{silent.getsockname()[1]}"
        monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", url)
        get_config.cache_clear()
        plan = SimpleNamespace(provider="gemini", model="m", timeout_seconds=1, retry_count=0)
        client = _model_client(plan)
        get_config.cache_clear()

        with pytest.raises(Exception) as error:
            client.generate_test("class A {}", "")

    assert _is_client_timeout(error.value)
