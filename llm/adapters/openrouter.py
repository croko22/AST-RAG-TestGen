"""
OpenRouter adapter for LLM client.

This module provides the OpenRouter adapter implementation.
"""

from __future__ import annotations

try:
    import openai

    OPENROUTER_AVAILABLE = True
except ImportError:
    OPENROUTER_AVAILABLE = False

from llm.adapters.base import BaseLLMAdapter, LLMAdapterConfig


class OpenRouterAdapter(BaseLLMAdapter):
    """OpenRouter adapter for LLM client."""

    def __init__(self, config: LLMAdapterConfig):
        """Initialize the OpenRouter adapter.

        Args:
            config: Adapter configuration.
        """
        super().__init__(config)
        if not OPENROUTER_AVAILABLE:
            raise ImportError("openai package is not installed")

        # Set default base URL if not provided
        base_url = config.base_url or "https://openrouter.ai/api/v1"

        self.client = openai.OpenAI(
            api_key=config.api_key,
            base_url=base_url,
        )

    def generate_test(self, code_under_test: str, dependency_context: str) -> str:
        """Generate a unit test for the given code.

        Args:
            code_under_test: The Java code to generate tests for.
            dependency_context: Context about dependencies.

        Returns:
            Generated test code.

        Raises:
            RuntimeError: If the host failed before finishing the reply.
        """
        system_prompt = self.build_system_prompt()
        user_prompt = self.build_user_prompt(code_under_test, dependency_context)

        # Hosts run the same model at different precision, so a chosen host has no fallback.
        hosts = self.config.provider_order
        routing = {"provider": {"order": hosts, "allow_fallbacks": False}} if hosts else None

        response = self.client.chat.completions.create(
            model=self.config.model,
            messages=[
                {
                    "role": "system",
                    "content": system_prompt,
                },
                {
                    "role": "user",
                    "content": user_prompt,
                },
            ],
            max_tokens=self.config.max_tokens,
            temperature=self.config.temperature,
            top_p=self.config.top_p,
            extra_body=routing,
        )
        self.last_response = response

        # A call that breaks midway still arrives as HTTP 200, sometimes with part of the text.
        error = getattr(response, "error", None)
        if error or not response.choices or response.choices[0].finish_reason == "error":
            raise RuntimeError(f"OpenRouter could not finish the reply: {error}")

        content = response.choices[0].message.content
        if content is None:
            return ""
        return content
