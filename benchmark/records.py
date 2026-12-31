"""Files of a run that must survive a crash: its result and every model call.

Each call is saved as soon as it returns, as ``reply_<n>.txt`` and ``call_<n>.json``.
A restarted run reads a saved reply instead of asking the model again.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from benchmark.types import RunResult
from llm.evidence import describe_response


def write_atomic(path: Path, text: str) -> None:
    """Write a whole file or leave the old one, even if the power is cut."""
    temporary = path.with_name(f"{path.name}.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def read_result(run_dir: Path) -> RunResult | None:
    """Return the saved result of a run, or ``None`` if it is missing or cut off."""
    try:
        data = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
        return RunResult.from_dict(data)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def archive_result(run_dir: Path) -> None:
    """Keep a result that is about to be replaced, as ``result.previous-<n>.json``."""
    result = run_dir / "result.json"
    if result.exists():
        number = len(list(run_dir.glob("result.previous-*.json"))) + 1
        result.rename(run_dir / f"result.previous-{number}.json")


def load_calls(run_dir: Path) -> list[dict[str, Any]]:
    """Return every saved model call of a run, oldest first."""
    calls = []
    for path in run_dir.glob("call_*.json"):
        try:
            calls.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return sorted(calls, key=lambda call: call["number"])


def _next_number(run_dir: Path) -> int:
    """A number no file uses, so a reply left alone by a crash is not overwritten."""
    used = [path.stem.split("_")[-1] for path in run_dir.glob("*_*.*")]
    return 1 + max((int(number) for number in used if number.isdigit()), default=0)


class RecordingClient:
    """Wrap an ``LLMClient``: save each call, and reuse a saved reply to the same request.

    ``used`` holds the numbers of the calls this run already consumed, so a second
    attempt with the same prompt asks the model again.
    """

    def __init__(self, client: Any, run_dir: Path, used: set[int]) -> None:
        self.client = client
        self.run_dir = run_dir
        self.used = used
        self.replayed_ms = 0

    def generate_test(self, code_under_test: str, dependency_context: str) -> str:
        adapter = getattr(self.client, "adapter", None)  # Fake clients have none.
        request = self._request_hash(adapter, code_under_test, dependency_context)
        for call in load_calls(self.run_dir):
            if (
                call["request_sha256"] == request
                and call["error"] is None
                and call["number"] not in self.used
            ):
                self.used.add(call["number"])
                self.replayed_ms += call["latency_ms"]
                return (self.run_dir / call["reply_file"]).read_bytes().decode("utf-8")

        if adapter is not None:
            adapter.last_response = None
        start = time.monotonic()
        try:
            reply = self.client.generate_test(code_under_test, dependency_context)
        except Exception as error:
            self._save(adapter, request, start, None, f"{type(error).__name__}: {error}")
            raise
        self._save(adapter, request, start, reply, None)
        return reply

    def _request_hash(self, adapter: Any, code: str, context: str) -> str:
        if adapter is None:
            parts: list[Any] = [code, context]
        else:
            config = adapter.config
            parts = [
                type(adapter).__name__,
                config.model,
                config.temperature,
                config.max_tokens,
                config.provider_order,
                adapter.build_system_prompt(),
                adapter.build_user_prompt(code, context),
            ]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    def _save(
        self,
        adapter: Any,
        request: str,
        start: float,
        reply: str | None,
        error: str | None,
    ) -> None:
        latency_ms = int((time.monotonic() - start) * 1000)
        described = describe_response(getattr(adapter, "last_response", None))
        text = described.pop("reply") if reply is None else reply
        described.pop("reply", None)
        number = _next_number(self.run_dir)
        reply_file = None
        if isinstance(text, str):
            reply_file = f"reply_{number}.txt"
            write_atomic(self.run_dir / reply_file, text)
        call = {
            "number": number,
            "request_sha256": request,
            "reply_file": reply_file,
            "latency_ms": latency_ms,
            "error": error,
            **described,
        }
        # Written last: a reply counts only once its call is on disk.
        write_atomic(self.run_dir / f"call_{number}.json", json.dumps(call, indent=2))
        self.used.add(number)
