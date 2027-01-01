"""Read what a provider reported about one reply. A value it did not report is ``None``."""

from __future__ import annotations

from typing import Any


def describe_response(response: Any) -> dict[str, Any]:
    """Describe an OpenAI-compatible, Anthropic or Gemini response object.

    Nothing is estimated. ``usage`` is the provider's whole usage object, which
    may hold more than the token counts, such as the cost.
    """
    usage = _get(response, "usage") or _get(response, "usage_metadata")
    first = _first(_get(response, "choices")) or _first(_get(response, "candidates"))
    reason = _get(first, "finish_reason") or _get(response, "stop_reason")
    return {
        "input_tokens": _one_of(usage, "prompt_tokens", "input_tokens", "prompt_token_count"),
        "output_tokens": _one_of(
            usage, "completion_tokens", "output_tokens", "candidates_token_count"
        ),
        "finish_reason": getattr(reason, "value", reason),
        "model": _get(response, "model") or _get(response, "model_version"),
        "host": _get(response, "provider"),  # OpenRouter names the host that served it.
        "response_id": _get(response, "id") or _get(response, "response_id"),
        "usage": _as_dict(usage),
        "reply": _get(_get(first, "message"), "content")
        or _get(_first(_get(response, "content")), "text")
        or _get(response, "text"),
    }


def _get(value: Any, name: str) -> Any:
    return getattr(value, name, None)


def _first(items: Any) -> Any:
    return items[0] if items else None


def _one_of(value: Any, *names: str) -> int | None:
    return next((found for name in names if (found := _get(value, name)) is not None), None)


def _as_dict(usage: Any) -> dict[str, Any] | None:
    if usage is None:
        return None
    if hasattr(usage, "model_dump"):
        return usage.model_dump(mode="json", exclude_unset=True)
    return dict(vars(usage))
