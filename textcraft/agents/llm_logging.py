"""Usage, cost and call-log serialization helpers without mutable agent state."""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List

from textcraft.agents.llm_types import LLMAgentConfig


def error_event(
    *,
    attempt: int,
    elapsed_seconds: float,
    error_kind: str,
    error_type: str,
    error_message: str,
) -> Dict[str, Any]:
    return {
        "attempt": attempt,
        "elapsed_seconds": elapsed_seconds,
        "error_kind": error_kind,
        "error_type": error_type,
        "error_message": error_message,
    }


def build_turn_log(
    *,
    messages: List[Dict[str, Any]],
    usage: Any | None,
    response_cost: float | None,
    thinking_trace: Dict[str, Any],
    counters: Dict[str, int],
    error_events: List[Dict[str, Any]],
    retry_wait: float,
    final_error: bool,
    call_elapsed: float,
    output_limit_recovery: Dict[str, Any] | None = None,
    response_cost_known: bool = False,
) -> Dict[str, Any]:
    return {
        "messages": messages,
        "usage": usage,
        "response_cost": response_cost,
        "thinking_trace": thinking_trace,
        "provider_retry": {
            "response_cost_known": response_cost_known,
            "timeout_error_count": counters["timeout"],
            "provider_error_count": counters["provider"],
            "temperature_error_count": counters["temperature"],
            "parse_error_count": counters["parse"],
            "provider_retry_wait_seconds": retry_wait,
            "provider_call_elapsed_seconds": call_elapsed,
            "provider_final_error": bool(final_error),
            "error_events": error_events,
        },
        "output_limit_recovery": output_limit_recovery,
    }


def response_cost_usd(response: Any) -> float | None:
    """Read LiteLLM's per-call USD cost when the provider/model supports it."""
    hidden_params = getattr(response, "_hidden_params", None)
    if not isinstance(hidden_params, dict):
        return None
    response_cost = hidden_params.get("response_cost")
    if response_cost is None:
        return None
    try:
        return float(response_cost)
    except (TypeError, ValueError):
        return None


def scratchpad_event_from_log(log: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "tick": log["scratchpad_tick"],
        "enabled": log["scratchpad_enabled"],
        "char_cap": log["scratchpad_char_cap"],
        "before": log["scratchpad_before"],
        "write_attempt": log["scratchpad_model_written"],
        "after": log["scratchpad_after"],
        "truncated_content": log["scratchpad_truncated"],
        "truncated": log["scratchpad_truncated_flag"],
        "chars_written": log["scratchpad_chars_written"],
        "chars_truncated": log["scratchpad_chars_truncated"],
        "final_chars": log["scratchpad_final_chars"],
        "updated": log["scratchpad_updated"],
    }


def usage_path(value: Any | None, *path: str) -> Any | None:
    current = value
    for key in path:
        if current is None:
            return None
        if isinstance(current, dict):
            current = current.get(key)
        else:
            current = getattr(current, key, None)
    return current


def int_or_none(value: Any | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def exception_cost_usd(exc: Exception) -> float | None:
    """Best-effort USD cost from a failed LiteLLM call, when available."""
    for attr in ("response", "litellm_response"):
        response = getattr(exc, attr, None)
        cost = response_cost_usd(response)
        if cost is not None:
            return cost
    hidden = getattr(exc, "_hidden_params", None)
    if isinstance(hidden, dict) and hidden.get("response_cost") is not None:
        try:
            return float(hidden["response_cost"])
        except (TypeError, ValueError):
            return None
    return None


def thinking_trace_from_response(response: Any) -> Dict[str, Any]:
    """Return the best available thinking field from a LiteLLM response.

    Priority (first non-empty wins): reasoning_content, thinking_blocks,
    provider_thinking_blocks. Omits lower-priority duplicates for compact logs.
    """
    try:
        choice = response.choices[0]
    except (AttributeError, IndexError, TypeError):
        return {}

    message = getattr(choice, "message", None)
    if message is None:
        return {}

    reasoning = getattr(choice, "reasoning_content", None) or getattr(
        message, "reasoning_content", None
    )
    if reasoning:
        return {"reasoning_content": reasoning}

    thinking_blocks = getattr(choice, "thinking_blocks", None) or getattr(
        message, "thinking_blocks", None
    )
    if thinking_blocks:
        return {"thinking_blocks": json_safe(thinking_blocks)}

    provider_fields = getattr(message, "provider_specific_fields", None)
    if isinstance(provider_fields, dict) and provider_fields.get("thinking_blocks"):
        return {
            "provider_thinking_blocks": json_safe(
                provider_fields["thinking_blocks"]
            )
        }

    return {}


def usage_cache_metadata(usage: Any | None) -> Dict[str, Any]:
    cached_tokens = int_or_none(
        usage_path(usage, "prompt_tokens_details", "cached_tokens")
    )
    cache_creation_input_tokens = int_or_none(
        usage_path(usage, "cache_creation_input_tokens")
    )
    cache_read_input_tokens = int_or_none(
        usage_path(usage, "cache_read_input_tokens")
    )
    cache_write_input_tokens = int_or_none(
        usage_path(usage, "cache_write_input_tokens")
    )
    top_level_cached_tokens = int_or_none(
        usage_path(usage, "cached_tokens")
    )

    observed_values = [
        cached_tokens,
        cache_creation_input_tokens,
        cache_read_input_tokens,
        cache_write_input_tokens,
        top_level_cached_tokens,
    ]
    return {
        "prompt_tokens_details_cached_tokens": cached_tokens,
        "cache_creation_input_tokens": cache_creation_input_tokens,
        "cache_read_input_tokens": cache_read_input_tokens,
        "cache_write_input_tokens": cache_write_input_tokens,
        "cached_tokens": top_level_cached_tokens,
        "cache_metadata_available": any(v is not None for v in observed_values),
        "cache_hit_observed": any(
            (v or 0) > 0
            for v in [
                cached_tokens,
                cache_read_input_tokens,
                top_level_cached_tokens,
            ]
        ),
        "cache_creation_observed": (cache_creation_input_tokens or 0) > 0,
        "cache_detection_note": (
            "To verify whether caching is actually happening, inspect response "
            "usage fields such as prompt_tokens_details.cached_tokens or "
            "cache_creation_input_tokens. LiteLLM notes that cache creation may "
            "silently skip when the prompt is below the provider minimum."
        ),
    }


def message_content_chars(content: Any) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        total = 0
        for item in content:
            if isinstance(item, dict):
                total += message_content_chars(item.get("text", ""))
            else:
                total += message_content_chars(item)
        return total
    if content is None:
        return 0
    return len(str(content))


def usage_int(usage: Any | None, *path: str) -> int | None:
    return int_or_none(usage_path(usage, *path))


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v) for v in value]
    for method_name in ("model_dump", "to_dict_recursive", "dict"):
        serializer = getattr(value, method_name, None)
        if callable(serializer):
            try:
                return json_safe(serializer())
            except Exception:
                continue
    if hasattr(value, "__dict__"):
        return {
            str(k): json_safe(v)
            for k, v in vars(value).items()
            if not k.startswith("_")
        }
    return str(value)


def build_scratchpad_log(
    before: str | None,
    model_written: str | None = None,
    after: str | None = None,
    truncated: str = "",
    *,
    char_cap: int,
    tick: int | None,
    enabled: bool,
) -> Dict[str, Any]:
    final_after = before if after is None else after
    return {
        "scratchpad_before": before,
        "scratchpad_model_written": model_written,
        "scratchpad_after": final_after,
        "scratchpad_truncated": truncated,
        "scratchpad_char_cap": char_cap,
        "scratchpad_tick": tick,
        "scratchpad_enabled": enabled,
        "scratchpad_updated": (
            enabled and model_written is not None
        ),
        "scratchpad_truncated_flag": len(truncated) > 0,
        "scratchpad_chars_written": (
            len(model_written) if model_written is not None else 0
        ),
        "scratchpad_chars_truncated": len(truncated),
        "scratchpad_final_chars": len(final_after or ""),
    }


def build_call_log(
    config: LLMAgentConfig,
    messages: List[Dict[str, Any]],
    response: str,
    usage: Any | None,
    response_cost: float | None,
    provider_retry_log: Dict[str, Any] | None = None,
    scratchpad_log: Dict[str, Any] | None = None,
    thinking_trace: Dict[str, Any] | None = None,
    output_limit_recovery: Dict[str, Any] | None = None,
    *,
    call_number: int,
    rules_document_hash: str,
    prompt_cache_control_used: bool,
) -> Dict[str, Any]:
    """Build the existing call-file schema without mutating agent state or writing files."""
    prompt_tokens = usage_int(usage, "prompt_tokens") or 0
    completion_tokens = usage_int(usage, "completion_tokens") or 0
    usage_details = json_safe(usage) if usage else {}
    usage_cache = usage_cache_metadata(usage)
    log_data = {
        "call_number": call_number,
        "model": config.model,
        "rules_prompt_sha256": rules_document_hash,
        "skill_prompt_sha256": (
            hashlib.sha256(
                config.skill_handbook_text.encode("utf-8")
            ).hexdigest()
            if config.skill_handbook_text
            else None
        ),
        "skill_lineage_id": config.skill_lineage_id,
        "skill_handbook_generation": config.skill_handbook_generation,
        "skill_prompt_chars": len(config.skill_handbook_text or ""),
        "prompt_cache_mode": config.prompt_cache_mode,
        "prompt_cache_control_used": prompt_cache_control_used,
        "message_count": len(messages),
        "prompt_chars": sum(
            message_content_chars(m.get("content", "")) for m in messages
        ),
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
        "usage_details": usage_details,
        "usage_cache": usage_cache,
        "response_cost_usd": response_cost,
        "messages": messages,
        "response": response,
    }
    if provider_retry_log is not None:
        log_data.update(provider_retry_log)
    if scratchpad_log is not None:
        log_data.update(scratchpad_log)
    if thinking_trace:
        log_data.update(thinking_trace)
    if output_limit_recovery is not None:
        log_data["output_limit_recovery"] = output_limit_recovery
    return log_data
