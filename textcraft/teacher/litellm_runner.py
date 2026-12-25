"""Native LiteLLM teacher runner for TextCraft evidence-driven skill learning.

Uses the exact same anonymized LogSandbox, four-tool ToolDispatcher, and
prompts as ``codex_runner.py``, without requiring a pinned Codex CLI binary.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import litellm
from dotenv import load_dotenv

from textcraft.skills.handbook import Handbook
from textcraft.teacher.codex_config import CodexSessionResult, CodexUsage
from textcraft.teacher.codex_runner import NEUTRAL_BASE_INSTRUCTIONS, REPO_ROOT
from textcraft.teacher.config import TeacherToolConfig
from textcraft.teacher.mcp_server import _append_event, _atomic_write_json
from textcraft.teacher.sandbox import LogSandbox
from textcraft.teacher.tools import ToolDispatcher


TEACHER_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_games",
            "description": "List all training games available inside the evidence jail.",
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a bounded line range from one evidence file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path inside the evidence directory.",
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "1-based start line (default 1).",
                        "default": 1,
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "Optional inclusive 1-based end line.",
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep_logs",
            "description": "Regex-search evidence files and return bounded context windows.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Regular expression pattern to search for.",
                    },
                    "path_glob": {
                        "type": "string",
                        "description": "Glob relative to the evidence directory (default '**/*.json').",
                        "default": "**/*.json",
                    },
                    "max_matches": {
                        "type": "integer",
                        "description": "Maximum matches to return (default 20).",
                        "default": 20,
                    },
                },
                "required": ["pattern"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_handbook",
            "description": "Validate and submit the complete replacement skill handbook.",
            "parameters": {
                "type": "object",
                "properties": {
                    "skills": {
                        "type": "object",
                        "description": "Mapping of skill name to concise natural-language instruction.",
                        "additionalProperties": {"type": "string"},
                    },
                    "rationale": {
                        "type": "string",
                        "description": "Brief explanation of what evidence motivated these skills.",
                    },
                },
                "required": ["skills"],
                "additionalProperties": False,
            },
        },
    },
]


class LiteLLMTeacherSessionConfig(TeacherToolConfig):
    """Inputs needed to run one neutral LiteLLM teacher session."""

    model: str
    evidence_roots: list[Path]
    reasoning_effort: str | None = None
    temperature: float | None = None
    timeout_seconds: float | None = 1800.0
    request_timeout_seconds: float = 300.0
    max_retries: int = 3
    api_key: str | None = None
    api_base: str | None = None


def litellm_doctor(
    model: str,
    *,
    api_key: str | None = None,
    api_base: str | None = None,
) -> dict[str, Any]:
    """Perform local, non-billable credential checks for a LiteLLM teacher route."""
    load_dotenv(REPO_ROOT / ".env", override=False)
    if api_key or api_base or model.startswith(("ollama/", "ollama_chat/", "hosted_vllm/")):
        return {
            "ok": True,
            "backend": "litellm",
            "model": model,
            "keys_in_environment": True,
            "missing_keys": [],
        }

    try:
        validation = litellm.validate_environment(model=model)
    except Exception as exc:  # pragma: no cover - defensive fallback
        return {
            "ok": False,
            "backend": "litellm",
            "model": model,
            "keys_in_environment": False,
            "missing_keys": [],
            "error": str(exc),
        }

    missing = list(validation.get("missing_keys") or [])
    keys_ok = bool(validation.get("keys_in_environment")) and not missing
    if not keys_ok and os.environ.get("OPENAI_API_BASE") and model.startswith("openai/"):
        keys_ok = True
        missing = []
    return {
        "ok": keys_ok,
        "backend": "litellm",
        "model": model,
        "keys_in_environment": keys_ok,
        "missing_keys": missing,
    }


def _extract_usage(response: Any) -> CodexUsage:
    usage = getattr(response, "usage", None)
    if usage is None and isinstance(response, dict):
        usage = response.get("usage")
    if usage is None:
        return CodexUsage()

    def _get(obj: Any, key: str, default: Any = 0) -> Any:
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    prompt_tokens = int(_get(usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(_get(usage, "completion_tokens", 0) or 0)
    prompt_details = _get(usage, "prompt_tokens_details", None)
    completion_details = _get(usage, "completion_tokens_details", None)
    cached = int(_get(prompt_details, "cached_tokens", 0) or 0) if prompt_details else 0
    reasoning = (
        int(_get(completion_details, "reasoning_tokens", 0) or 0)
        if completion_details
        else 0
    )
    return CodexUsage(
        input_tokens=prompt_tokens,
        cached_input_tokens=cached,
        output_tokens=completion_tokens,
        reasoning_output_tokens=reasoning,
    )


def _extract_cost(response: Any) -> float:
    try:
        cost = litellm.completion_cost(completion_response=response)
        return float(cost) if cost is not None else 0.0
    except Exception:
        return 0.0


def _assistant_message_payload(message: Any) -> dict[str, Any]:
    if isinstance(message, dict):
        content = message.get("content")
        tool_calls = message.get("tool_calls") or []
    else:
        content = getattr(message, "content", None)
        tool_calls = getattr(message, "tool_calls", None) or []

    payload: dict[str, Any] = {"role": "assistant", "content": content or ""}
    serialized_calls: list[dict[str, Any]] = []
    for idx, tc in enumerate(tool_calls):
        if isinstance(tc, dict):
            tc_id = tc.get("id") or f"call_{idx}"
            fn = tc.get("function") or {}
            fn_name = fn.get("name", "")
            fn_args = fn.get("arguments", "{}")
        else:
            tc_id = getattr(tc, "id", None) or f"call_{idx}"
            fn = getattr(tc, "function", None)
            fn_name = getattr(fn, "name", "") if fn is not None else ""
            fn_args = getattr(fn, "arguments", "{}") if fn is not None else "{}"
        if not isinstance(fn_args, str):
            fn_args = json.dumps(fn_args)
        serialized_calls.append(
            {
                "id": tc_id,
                "type": "function",
                "function": {"name": fn_name, "arguments": fn_args},
            }
        )
    if serialized_calls:
        payload["tool_calls"] = serialized_calls
    return payload


def _call_with_retries(
    kwargs: dict[str, Any],
    *,
    max_retries: int,
) -> Any:
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            return litellm.completion(**kwargs)
        except Exception as exc:
            last_exc = exc
            if attempt >= max_retries:
                break
            time.sleep(min(2.0**attempt, 16.0))
    assert last_exc is not None
    raise last_exc


def run_litellm_teacher_session(
    *,
    config: LiteLLMTeacherSessionConfig,
    session_dir: Path,
    system_prompt: str,
    task_prompt: str,
) -> CodexSessionResult:
    """Run or resume one idempotent LiteLLM teacher session."""
    load_dotenv(REPO_ROOT / ".env", override=False)
    session_dir = session_dir.resolve()
    result_path = session_dir / "session_result.json"
    if result_path.exists():
        existing = CodexSessionResult.model_validate_json(
            result_path.read_text(encoding="utf-8")
        )
        if existing.status == "success":
            return existing

    started = time.monotonic()
    session_dir.mkdir(parents=True, exist_ok=True)
    submission_path = session_dir / "submission.json"
    events_path = session_dir / "mcp_events.jsonl"
    attempt = 1 + len(list(session_dir.glob("litellm_events_attempt_*.jsonl")))
    transcript_path = session_dir / f"litellm_events_attempt_{attempt}.jsonl"
    final_message_path = session_dir / f"final_message_attempt_{attempt}.txt"

    provider = config.model.split("/", 1)[0] if "/" in config.model else "litellm"
    sandbox = LogSandbox(config.evidence_roots)
    source_game_ids = [row["game_dir"] for row in sandbox.list_games()]
    dispatcher = ToolDispatcher(
        sandbox=sandbox,
        config=config,
        source_game_ids=source_game_ids,
    )

    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": f"{NEUTRAL_BASE_INSTRUCTIONS.strip()}\n\n{system_prompt.strip()}",
        },
        {"role": "user", "content": task_prompt.strip()},
    ]

    usage = CodexUsage()
    total_cost = 0.0
    tool_calls_used = 0
    handbook: Handbook | None = None
    rationale = ""
    final_text = ""
    nudged = False

    def finish(status: str, error: str | None = None) -> CodexSessionResult:
        if final_text:
            final_message_path.write_text(final_text, encoding="utf-8")
        result = CodexSessionResult(
            status=status,
            handbook=handbook,
            rationale=rationale,
            backend="litellm",
            codex_version="",
            model=config.model,
            provider=provider,
            tool_calls_used=tool_calls_used,
            usage=usage,
            total_tokens=usage.input_tokens + usage.output_tokens,
            estimated_cost_usd=total_cost,
            elapsed_seconds=time.monotonic() - started,
            exit_code=0 if status == "success" else 1,
            transcript_path=str(transcript_path),
            final_message_path=str(final_message_path) if final_text else "",
            error=error,
        )
        result_path.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return result

    max_turns = max(4, config.max_tool_calls + 4)
    for turn in range(1, max_turns + 1):
        if (
            config.timeout_seconds is not None
            and (time.monotonic() - started) >= config.timeout_seconds
        ):
            return finish("timeout", error="LiteLLM teacher session timed out")

        req_kwargs: dict[str, Any] = {
            "model": config.model,
            "messages": messages,
            "tools": TEACHER_TOOL_SCHEMAS,
            "tool_choice": "auto",
            "timeout": config.request_timeout_seconds,
            "drop_params": True,
        }
        if config.reasoning_effort is not None:
            req_kwargs["reasoning_effort"] = config.reasoning_effort
        if config.temperature is not None:
            req_kwargs["temperature"] = config.temperature
        if config.api_key is not None:
            req_kwargs["api_key"] = config.api_key
        if config.api_base is not None:
            req_kwargs["api_base"] = config.api_base

        try:
            response = _call_with_retries(req_kwargs, max_retries=config.max_retries)
        except Exception as exc:
            return finish("codex_failure", error=f"{type(exc).__name__}: {exc}")

        turn_usage = _extract_usage(response)
        turn_cost = _extract_cost(response)
        usage = usage.add(turn_usage)
        total_cost += turn_cost

        choices = (
            response.get("choices")
            if isinstance(response, dict)
            else getattr(response, "choices", None)
        ) or []
        if not choices:
            return finish("invalid_events", error="LiteLLM returned no choices")

        choice0 = choices[0]
        raw_msg = (
            choice0.get("message")
            if isinstance(choice0, dict)
            else getattr(choice0, "message", None)
        )
        assistant_msg = _assistant_message_payload(raw_msg)
        final_text = str(assistant_msg.get("content") or "")
        messages.append(assistant_msg)

        _append_event(
            transcript_path,
            {
                "turn": turn,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "usage": turn_usage.model_dump(),
                "cost_usd": turn_cost,
                "content": final_text,
                "tool_calls": assistant_msg.get("tool_calls", []),
            },
        )

        tool_calls = assistant_msg.get("tool_calls") or []
        if not tool_calls:
            if handbook is not None:
                return finish("success")
            if not nudged and tool_calls_used < config.max_tool_calls:
                nudged = True
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Continue inspecting evidence if needed, and finish by "
                            "calling write_handbook with the complete replacement handbook."
                        ),
                    }
                )
                continue
            return finish("no_handbook", error="Model stopped without calling write_handbook")

        for tc in tool_calls:
            fn = tc["function"]
            tool_name = fn["name"]
            tool_args = fn["arguments"]
            if tool_calls_used >= config.max_tool_calls:
                content = (
                    f"ERROR: tool-call budget exhausted "
                    f"({config.max_tool_calls} calls)."
                )
                is_error = True
                outcome = None
            else:
                tool_calls_used += 1
                outcome = dispatcher.dispatch(tool_name, tool_args)
                content = outcome.content
                is_error = outcome.is_error
                if outcome.handbook is not None:
                    handbook = outcome.handbook
                    rationale = outcome.rationale
                    _atomic_write_json(
                        submission_path,
                        {
                            "handbook": handbook.model_dump(exclude={"rendered"}),
                            "rationale": rationale,
                        },
                    )
            _append_event(
                events_path,
                {
                    "tool": tool_name,
                    "arguments": tool_args,
                    "is_error": is_error,
                    "content": content,
                },
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "name": tool_name,
                    "content": content,
                }
            )

        if handbook is not None:
            return finish("success")

    if handbook is not None:
        return finish("success")
    return finish("no_handbook", error="Tool-call budget reached without calling write_handbook")
