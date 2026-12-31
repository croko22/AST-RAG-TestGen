"""
Gemini (Google) adapter for LLM client.

This module provides the Gemini adapter implementation using the Google Gen AI
SDK (``google-genai``), the current official SDK that replaces the deprecated
``google-generativeai`` package.
"""

from __future__ import annotations

try:
    from google import genai
    from google.genai import types

    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False

from llm.adapters.base import BaseLLMAdapter, LLMAdapterConfig


class GeminiAdapter(BaseLLMAdapter):
    """Gemini (Google) adapter for LLM client."""

    def __init__(self, config: LLMAdapterConfig):
        """Initialize the Gemini adapter.

        Args:
            config: Adapter configuration.
        """
        super().__init__(config)
        if not GEMINI_AVAILABLE:
            raise ImportError("google-genai package is not installed")

        self.client = genai.Client(api_key=config.api_key)

    def _model_id(self) -> str:
        """Return the Gemini model id without any provider prefix.

        Accepts both ``gemini-2.5-flash`` and ``gemini/gemini-2.5-flash``.
        """
        model = self.config.model
        if "/" in model:
            model = model.split("/", 1)[1]
        return model

    def generate_test(self, code_under_test: str, dependency_context: str) -> str:
        """Generate a unit test for the given code.

        Args:
            code_under_test: The Java code to generate tests for.
            dependency_context: Context about dependencies.

        Returns:
            Generated test code.
        """
        system_prompt = self.build_system_prompt()
        user_prompt = self.build_user_prompt(code_under_test, dependency_context)

        response = self.client.models.generate_content(
            model=self._model_id(),
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                max_output_tokens=self.config.max_tokens,
                temperature=self.config.temperature,
                top_p=self.config.top_p,
            ),
        )
        self.last_response = response

        return response.text or ""
