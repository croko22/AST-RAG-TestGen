"""
GLM (Zhipu AI) adapter for LLM client.

Zhipu AI exposes an OpenAI-compatible chat completions endpoint, so this
adapter uses the shared ``openai`` SDK instead of a vendor-specific package.
"""

from __future__ import annotations

try:
    import openai

    GLM_AVAILABLE = True
except ImportError:
    GLM_AVAILABLE = False

from llm.adapters.base import BaseLLMAdapter, LLMAdapterConfig

ZHIPU_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"


class GLMAdapter(BaseLLMAdapter):
    """GLM (Zhipu AI) adapter for LLM client."""

    def __init__(self, config: LLMAdapterConfig):
        """Initialize the GLM adapter.

        Args:
            config: Adapter configuration.
        """
        super().__init__(config)
        if not GLM_AVAILABLE:
            raise ImportError("openai package is not installed")

        base_url = config.base_url or ZHIPU_BASE_URL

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
        """
        system_prompt = self.build_system_prompt()
        user_prompt = self.build_user_prompt(code_under_test, dependency_context)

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
        )
        self.last_response = response

        content = response.choices[0].message.content
        if content is None:
            return ""
        return content
