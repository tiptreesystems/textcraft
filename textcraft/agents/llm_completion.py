"""Provider request/response helpers; retry orchestration remains in llm_agent."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set

from textcraft.agents import llm_logging
from textcraft.agents.llm_types import LLMAgentConfig


URGE_ACTION_PROMPT = (
    "Your previous response reached the output-token limit before producing a "
    "complete valid JSON array of orders. Do not perform additional analysis. "
    "Immediately return exactly one complete JSON array containing all orders "
    "you intend to issue this tick, including any order that was only partially "
    "emitted. Output JSON only. If you do not provide a complete JSON array now, "
    "this tick will be submitted as a no-op."
)


def temperature_rejected(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "temperature" in msg and (
        "deprecated" in msg
        or "invalid" in msg
        or "not support" in msg
        or "don't support" in msg
        or "unsupported" in msg
    )


def response_finish_reason(response: Any) -> str | None:
    try:
        reason = getattr(response.choices[0], "finish_reason", None)
    except (AttributeError, IndexError, TypeError):
        return None
    if reason is None:
        return None
    value = getattr(reason, "value", reason)
    text = str(value).strip()
    return text or None


def response_content_text(response: Any) -> str:
    try:
        content = response.choices[0].message.content
    except (AttributeError, IndexError, TypeError):
        raise
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                value = part.get("text") or part.get("content")
                if isinstance(value, str):
                    parts.append(value)
            else:
                value = getattr(part, "text", None) or getattr(
                    part, "content", None
                )
                if isinstance(value, str):
                    parts.append(value)
        return "".join(parts)
    return str(content)


def is_timeout_error(exc: Exception) -> bool:
    name = type(exc).__name__
    if name in {"Timeout", "TimeoutError", "APITimeoutError"}:
        return True
    if isinstance(exc, TimeoutError):
        return True
    message = str(exc).lower()
    return "timeout" in message or "timed out" in message


def is_retryable_provider_error(exc: Exception) -> bool:
    """Return whether an exception looks like a transient provider/API failure."""
    if isinstance(exc, ConnectionError):
        return True

    status_code = (
        getattr(exc, "status_code", None)
        or getattr(exc, "http_status", None)
        or getattr(exc, "code", None)
    )
    try:
        status_int = int(status_code)
    except (TypeError, ValueError):
        status_int = None
    if status_int is not None:
        return status_int in {408, 409, 425, 429} or status_int >= 500

    retryable_names = {
        "APIConnectionError",
        "APIError",
        "InternalServerError",
        "RateLimitError",
        "ServiceUnavailableError",
    }
    if type(exc).__name__ in retryable_names:
        return True

    message = str(exc).lower()
    return any(
        marker in message
        for marker in (
            "rate limit",
            "temporarily unavailable",
            "connection",
            "server error",
            "service unavailable",
        )
    )


def set_output_token_limit(
    kwargs: Dict[str, Any], limit: Optional[int], parameter: str
) -> None:
    """Apply one provider-specific output-limit field without duplicates."""

    if limit is None:
        return
    kwargs.pop("max_tokens", None)
    kwargs.pop("max_completion_tokens", None)
    kwargs[parameter] = limit


def completion_kwargs(
    config: LLMAgentConfig,
    messages: List[Dict[str, Any]],
    *,
    include_temperature: bool,
    omit_temperature: bool,
) -> Dict[str, Any]:
    """Build a request without changing config or the caller's temperature state."""
    kwargs: Dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "timeout": config.timeout,
    }
    extras = dict(config.litellm_extras or {})
    for key in ("model", "messages", "api_key", "api_base"):
        extras.pop(key, None)
    kwargs.update(extras)
    set_output_token_limit(kwargs, config.max_tokens, config.output_token_limit_param)
    if (
        include_temperature
        and not omit_temperature
        and config.temperature is not None
    ):
        kwargs["temperature"] = config.temperature
    if config.api_key:
        kwargs["api_key"] = config.api_key
    if config.api_base:
        kwargs["api_base"] = config.api_base
    return kwargs


def response_hit_output_limit(response: Any, *, requested_max_tokens: int | None) -> bool:
    reason = (response_finish_reason(response) or "").lower()
    normalized = reason.replace("-", "_").replace(" ", "_")
    if normalized:
        return (
            normalized
            in {
                "length",
                "max_tokens",
                "max_output_tokens",
                "max_completion_tokens",
                "token_limit",
            }
            or "max_token" in normalized
        )

    if requested_max_tokens is None or requested_max_tokens <= 0:
        return False
    usage = getattr(response, "usage", None)
    completion_tokens = llm_logging.usage_int(usage, "completion_tokens")
    return (
        completion_tokens is not None
        and completion_tokens >= requested_max_tokens
    )


def readable_reasoning_text(value: Any, _seen: Set[int] | None=None) -> str:
    """Extract readable text while ignoring signatures/encrypted state."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    seen = _seen if _seen is not None else set()
    identity = id(value)
    if identity in seen:
        return ""
    seen.add(identity)
    if isinstance(value, list):
        parts = [
            readable_reasoning_text(item, seen) for item in value
        ]
        return "\n".join(part for part in parts if part)
    if isinstance(value, dict):
        for key in ("text", "reasoning", "summary", "content", "thinking"):
            if key in value:
                text = readable_reasoning_text(value[key], seen)
                if text:
                    return text
        return ""
    for key in ("text", "reasoning", "summary", "content", "thinking"):
        candidate = getattr(value, key, None)
        text = readable_reasoning_text(candidate, seen)
        if text:
            return text
    return ""


def reasoning_display_text(response: Any) -> tuple[str, bool]:
    """Return one readable reasoning representation and whether it is in content."""
    try:
        choice = response.choices[0]
    except (AttributeError, IndexError, TypeError):
        return "", False
    message = getattr(choice, "message", None)
    if message is None:
        return "", False

    for obj, key in (
        (choice, "reasoning_content"),
        (message, "reasoning_content"),
        (choice, "reasoning"),
        (message, "reasoning"),
        (choice, "reasoning_details"),
        (message, "reasoning_details"),
        (choice, "thinking_blocks"),
        (message, "thinking_blocks"),
    ):
        text = readable_reasoning_text(getattr(obj, key, None))
        if text:
            return text, False

    provider_fields = getattr(message, "provider_specific_fields", None)
    if isinstance(provider_fields, dict):
        for key in (
            "reasoning_content",
            "reasoning",
            "reasoning_details",
            "thinking_blocks",
        ):
            text = readable_reasoning_text(provider_fields.get(key))
            if text:
                return text, False

    content = getattr(message, "content", None)
    if isinstance(content, list):
        reasoning_parts = []
        for part in content:
            part_type = (
                part.get("type") if isinstance(part, dict)
                else getattr(part, "type", None)
            )
            if str(part_type).lower() in {"thinking", "thought", "reasoning"}:
                text = readable_reasoning_text(part)
                if text:
                    reasoning_parts.append(text)
        if reasoning_parts:
            return "\n".join(reasoning_parts), True
    elif isinstance(content, str):
        blocks = re.findall(
            r"<think>([\s\S]*?)(?:</think>|$)",
            content,
            flags=re.IGNORECASE,
        )
        text = "\n".join(block.strip() for block in blocks if block.strip())
        if text:
            return text, True
    return "", False


def build_urge_action_messages(
    original_messages: List[Dict[str, Any]],
    response: Any,
    partial_response: str,
) -> List[Dict[str, Any]]:
    display_text, reasoning_is_in_content = reasoning_display_text(response)
    sections = []
    if display_text and not reasoning_is_in_content:
        sections.append(f"RETURNED REASONING:\n{display_text}")
    sections.append(f"PARTIAL ACTION OUTPUT:\n{partial_response}")
    return [
        *original_messages,
        {"role": "assistant", "content": "\n\n".join(sections)},
        {"role": "user", "content": URGE_ACTION_PROMPT},
    ]


def classify_retry_error(exc: Exception) -> str:
    """Classify a failed provider call: temperature | timeout | provider | fatal."""
    if temperature_rejected(exc):
        return "temperature"
    if is_timeout_error(exc):
        return "timeout"
    if is_retryable_provider_error(exc):
        return "provider"
    return "fatal"
