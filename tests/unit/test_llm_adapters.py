"""Tests for LLM provider adapters.

Covers the dependency-migration invariants:
- GLM uses the shared ``openai`` SDK against Zhipu's OpenAI-compatible endpoint.
- Gemini uses ``google-genai`` and normalizes provider-prefixed model ids.
- Every adapter constructs with its current SDK without network access.
- Anthropic only receives sampling kwargs when the installed SDK accepts them.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from llm.adapters import (
    AnthropicAdapter,
    GeminiAdapter,
    GLMAdapter,
    LLMAdapterConfig,
    NVIDIAAdapter,
    OpenAIAdapter,
    OpenRouterAdapter,
)
from llm.adapters.glm import ZHIPU_BASE_URL


class _FakeV1Messages:
    """Stub mirroring the anthropic SDK v1 signature: no temperature/top_p."""

    def __init__(self):
        self.calls = []

    def create(self, *, model, max_tokens, system, messages, extra_body=None):
        self.calls.append(
            {
                "model": model,
                "max_tokens": max_tokens,
                "system": system,
                "messages": messages,
                "extra_body": extra_body,
            }
        )
        return SimpleNamespace(content=[SimpleNamespace(text="class GeneratedTest {}")])


class _FakeV0Messages:
    """Stub mirroring older anthropic SDK signatures that accept sampling args."""

    def __init__(self):
        self.calls = []

    def create(self, *, model, max_tokens, temperature, top_p, system, messages):
        self.calls.append(
            {
                "model": model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "top_p": top_p,
                "system": system,
                "messages": messages,
            }
        )
        return SimpleNamespace(content=[SimpleNamespace(text="class GeneratedTest {}")])


def _adapter_with(messages_stub) -> AnthropicAdapter:
    adapter = AnthropicAdapter(
        LLMAdapterConfig(api_key="test-key", model="claude-3-5-sonnet-20241022")
    )
    adapter.client = SimpleNamespace(messages=messages_stub)
    return adapter


class TestAnthropicAdapter:
    def test_generate_test_with_sdk_v1_signature(self):
        """The adapter must not pass sampling kwargs the installed SDK rejects."""
        stub = _FakeV1Messages()
        adapter = _adapter_with(stub)

        result = adapter.generate_test("class A {}", "deps")

        assert result == "class GeneratedTest {}"
        assert len(stub.calls) == 1
        assert "temperature" not in stub.calls[0]
        assert "top_p" not in stub.calls[0]

    def test_generate_test_keeps_sampling_for_sdk_v0_signature(self):
        """Older SDKs still accept temperature/top_p, so they must still be sent."""
        stub = _FakeV0Messages()
        adapter = _adapter_with(stub)

        adapter.generate_test("class A {}", "deps")

        assert len(stub.calls) == 1
        assert stub.calls[0]["temperature"] == 0.3
        assert stub.calls[0]["top_p"] == 1.0


def _cfg(model: str = "test-model", base_url: str | None = None) -> LLMAdapterConfig:
    return LLMAdapterConfig(api_key="test-key", model=model, base_url=base_url)


@pytest.mark.parametrize(
    "adapter_cls",
    [AnthropicAdapter, GeminiAdapter, GLMAdapter, NVIDIAAdapter, OpenAIAdapter, OpenRouterAdapter],
)
def test_all_adapters_construct_with_current_sdk(adapter_cls):
    adapter = adapter_cls(_cfg())
    assert adapter.config.api_key == "test-key"


def test_glm_adapter_defaults_to_zhipu_openai_compatible_endpoint():
    adapter = GLMAdapter(_cfg(model="glm-5-turbo"))
    assert str(adapter.client.base_url).rstrip("/") == ZHIPU_BASE_URL


def test_glm_adapter_honours_base_url_override():
    adapter = GLMAdapter(_cfg(model="glm-5-turbo", base_url="https://example.test/v1"))
    assert str(adapter.client.base_url).rstrip("/") == "https://example.test/v1"


def test_glm_adapter_generate_test_calls_chat_completions():
    adapter = GLMAdapter(_cfg(model="glm-5-turbo"))
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="class GeneratedTest {}"))]
        )

    adapter.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    )

    result = adapter.generate_test("class A {}", "deps")

    assert result == "class GeneratedTest {}"
    assert captured["model"] == "glm-5-turbo"
    assert [m["role"] for m in captured["messages"]] == ["system", "user"]


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("gemini-2.5-flash", "gemini-2.5-flash"),
        ("gemini/gemini-2.5-flash", "gemini-2.5-flash"),
    ],
)
def test_gemini_adapter_normalises_model_id(model, expected):
    adapter = GeminiAdapter(_cfg(model=model))
    assert adapter._model_id() == expected


def test_gemini_adapter_generate_test_uses_generate_content():
    adapter = GeminiAdapter(_cfg(model="gemini/gemini-2.5-flash"))
    captured: dict = {}

    def fake_generate_content(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(text="class GeneratedTest {}")

    adapter.client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate_content))

    result = adapter.generate_test("class A {}", "deps")

    assert result == "class GeneratedTest {}"
    assert captured["model"] == "gemini-2.5-flash"
    assert captured["contents"]
    assert captured["config"].system_instruction
    assert captured["config"].max_output_tokens == adapter.config.max_tokens
