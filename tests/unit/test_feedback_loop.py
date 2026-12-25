"""Tests for feedback plumbing in the generation pipeline.

The generator performs a single LLM call. Compile-driven retries live in the
benchmark runner; the pipeline only forwards the feedback text it receives into
the prompt.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from core.parsing.models import ParsedJavaClass
from orchestration.generator import GenerationPipeline, generate_test_for_file

REPLY = "public class ServiceTest {}"


class FakeOutput:
    def print_info(self, message: str) -> None:
        pass

    def print_success(self, message: str) -> None:
        pass


class FakeParser:
    def __init__(self, parsed: ParsedJavaClass) -> None:
        self.parsed = parsed

    def parse_file(self, path: str) -> ParsedJavaClass:
        return self.parsed


class EmptyResolver:
    def resolve_class_dependencies(self, parsed_class, max_depth=2):
        return []


class RecordingLLM:
    def __init__(self, reply: str = REPLY) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def generate_test(self, code_under_test: str, dependency_context: str) -> str:
        self.calls.append((code_under_test, dependency_context))
        return self.reply


def _parsed() -> ParsedJavaClass:
    content = "public class Service { public String getData() { return null; } }"
    return ParsedJavaClass(name="Service", content=content, file_path="/mock/Service.java")


def _run(tmp_path, **kwargs):
    llm = RecordingLLM()
    GenerationPipeline(
        parser=FakeParser(_parsed()),
        resolver=EmptyResolver(),
        llm_client=llm,
        output=FakeOutput(),
    ).generate("/mock/Service.java", str(tmp_path), str(tmp_path / "out"), **kwargs)
    return llm


class TestGeneratorSinglePass:
    def test_generates_once_without_feedback(self, tmp_path):
        llm = _run(tmp_path)

        assert len(llm.calls) == 1
        assert "FEEDBACK DE INTENTO ANTERIOR" not in llm.calls[0][1]

    def test_feedback_context_is_forwarded_to_prompt(self, tmp_path):
        feedback = "- Foo.java:12: cannot find symbol (symbol: class Bar)"

        llm = _run(tmp_path, feedback_context=feedback)

        assert "FEEDBACK DE INTENTO ANTERIOR" in llm.calls[0][1]
        assert feedback in llm.calls[0][1]

    def test_legacy_feedback_config_is_ignored(self, tmp_path, monkeypatch):
        """The old FeedbackLoopConfig must not trigger extra LLM calls."""
        legacy = MagicMock(max_retries=5, retry_on_compile_fail=True)
        llm = RecordingLLM()
        monkeypatch.setattr("orchestration.generator.get_output", lambda: FakeOutput())

        result = generate_test_for_file(
            java_file_path="/mock/Service.java",
            java_project_path=str(tmp_path),
            output_dir=str(tmp_path / "out"),
            feedback_config=legacy,
            parser=FakeParser(_parsed()),
            resolver=EmptyResolver(),
            llm_client=llm,
        )

        assert result.attempt_count == 1
        assert result.final_status == "success"
        assert len(llm.calls) == 1
