"""Stateful LLM agent and unchanged shared-budget retry orchestration."""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from textcraft.agents import llm_completion, llm_context, llm_logging
from textcraft.agents.base import Agent
from textcraft.agents.llm_context import (
    SCRATCHPAD_UPDATE_ACTION,
    TEAM_MESSAGE_ACTION,
    _has_team_roster,
)
from textcraft.agents.llm_types import LLMAgentConfig, LLMAgentStats
from textcraft.agents.parsing import extract_json_array, parse_complete_order_array

logger = logging.getLogger(__name__)


class LLMAgent(Agent):
    """Own per-player state and coordinate turns through the shared retry loop.

    Stateless formatting, provider and logging helpers live in sibling modules.
    Small delegates retain existing method calls without moving mutable state
    into helpers or changing the retry method's control flow.
    """

    def __init__(self, config: LLMAgentConfig | None = None):
        self.config = config or LLMAgentConfig()
        self.stats = LLMAgentStats()
        self._rules_document_hash = ""
        self._defeated_player_ids: Set[int] = set()
        self._system_prompt = self._load_system_prompt()
        self._history: List[Dict[str, str]] = []
        self._order_log: List[str] = []
        self._order_recap_active: bool = False
        self._scratchpad = ""
        self._current_tick: int | None = None
        self._call_counter = 0
        self._pending_call_log: Dict[str, Any] | None = None
        self._last_scratchpad_event: Dict[str, Any] | None = None
        self._omit_temperature = False
        self._team_chat_context = ""
        self._last_team_message: str = ""
        self._handicap_cycle_index = 0
        if self.config.log_dir:
            Path(self.config.log_dir).mkdir(parents=True, exist_ok=True)

    def _load_system_prompt(self) -> str:
        prompt, self._rules_document_hash = llm_context.build_system_prompt(
            self.config, self._defeated_player_ids
        )
        return prompt

    def set_defeated_player_ids(self, defeated_ids: Set[int]) -> None:
        """Update Match info roster markers when teammates/enemies are eliminated."""
        new_ids = set(defeated_ids)
        if new_ids == self._defeated_player_ids:
            return
        self._defeated_player_ids = new_ids
        if _has_team_roster(self.config):
            self._system_prompt = self._load_system_prompt()

    def set_team_chat_context(self, context: str) -> None:
        self._team_chat_context = context

    @property
    def last_team_message(self) -> str:
        return self._last_team_message

    def get_orders(self, state: str) -> List[Dict[str, Any]]:
        # Extract tick number for order log
        m = re.search(r"TICK\s+(\d+)", state)
        self._current_tick = int(m.group(1)) if m else None

        # Annotate previous tick's recap entry with any ORDER_FAILED alerts
        self._annotate_last_orders(state)

        if self._consume_handicap_skip():
            return self._handicap_no_op(state)

        parts = [state]
        if self._team_chat_context:
            parts.append("\n---\n" + self._team_chat_context)

        order_prompt = "\n\nIssue your orders for this tick as a JSON array. "
        if self.config.enable_scratchpad:
            order_prompt += (
                "You may optionally include one "
                '{"action":"update_scratchpad","content":"..."} object to replace '
                "your private strategic scratchpad for future ticks. "
            )
        if self.config.enable_team_chat and self.config.team_mode:
            order_prompt += (
                'You may optionally include one {"action":"team_message","content":"..."} '
                "object to coordinate with your teammate. "
            )
        order_prompt += "If no orders are needed, respond with []."
        parts.append(order_prompt)
        prompt = "\n".join(parts)

        self._history.append({"role": "user", "content": prompt})
        scratchpad_before = self._scratchpad_before_for_log()
        response, orders, turn_log = self._complete_turn_with_retries()

        if orders is None and response:
            self.stats.parse_failures += 1

        if orders is None:
            final_orders = []
            scratchpad_log = self._build_scratchpad_log(scratchpad_before)
        else:
            final_orders, scratchpad_log = self._process_response_extras(
                orders, scratchpad_before
            )
        self._last_scratchpad_event = self._scratchpad_event_from_log(
            scratchpad_log
        )
        self._pending_call_log = {
            **turn_log,
            "response": response,
        }
        self._finalize_last_call_log(scratchpad_log)
        self._history.append(
            {
                "role": "assistant",
                "content": self._summarize_order_response(
                    final_orders, orders is None
                ),
            }
        )
        self._record_orders(state, final_orders)
        self._trim_history()
        return final_orders

    def _consume_handicap_skip(self) -> bool:
        """True when this tick is a scheduled handicap no-op (no LLM call)."""
        if not self.config.handicap:
            return False
        period = self.config.handicap_period
        pos = self._handicap_cycle_index % period
        self._handicap_cycle_index += 1
        return pos == period - 1

    def _handicap_no_op(self, state: str) -> List[Dict[str, Any]]:
        """Skip inference and submit empty orders for a handicap tick."""
        self.stats.handicap_skipped_turns += 1
        tick = self._current_tick
        if tick is None:
            m = re.search(r"TICK\s+(\d+)", state)
            tick = int(m.group(1)) if m else len(self._order_log)
        self._order_log.append(f"T{tick}: (handicap skip)")
        return []

    def _set_output_token_limit(
        self, kwargs: Dict[str, Any], limit: Optional[int]
    ) -> None:
        llm_completion.set_output_token_limit(
            kwargs, limit, self.config.output_token_limit_param
        )

    def _completion_kwargs(
        self, messages: List[Dict[str, Any]], *, include_temperature: bool
    ) -> Dict[str, Any]:
        return llm_completion.completion_kwargs(
            self.config,
            messages,
            include_temperature=include_temperature,
            omit_temperature=self._omit_temperature,
        )

    def _parse_correction_message(self) -> str:
        return llm_context.parse_correction_message(self.config)

    @staticmethod
    def _strict_complete_order_array(text: str) -> List[Dict[str, Any]] | None:
        return parse_complete_order_array(text)

    @staticmethod
    def _response_finish_reason(response: Any) -> str | None:
        return llm_completion.response_finish_reason(response)

    @classmethod
    def _response_hit_output_limit(
        cls,
        response: Any,
        *,
        requested_max_tokens: int | None,
    ) -> bool:
        return llm_completion.response_hit_output_limit(
            response, requested_max_tokens=requested_max_tokens
        )

    @staticmethod
    def _response_content_text(response: Any) -> str:
        return llm_completion.response_content_text(response)

    @classmethod
    def _build_urge_action_messages(
        cls,
        original_messages: List[Dict[str, Any]],
        response: Any,
        partial_response: str,
    ) -> List[Dict[str, Any]]:
        return llm_completion.build_urge_action_messages(
            original_messages, response, partial_response
        )

    def _complete_turn_with_retries(
        self,
    ) -> tuple[str, List[Dict[str, Any]] | None, Dict[str, Any]]:
        """Run one agent turn with a shared retry budget across all failure types.

        The first urge-action request after a capped, incomplete response is not
        charged to max_retries. Any retry of that recovery request uses the same
        retry quota as timeout/provider/temperature/parse failures.
        """
        turn_started = time.monotonic()
        try:
            import litellm
        except ImportError:
            logger.error("litellm is not installed. Run: pip install litellm")
            self.stats.errors.append("litellm not installed")
            self.stats.skipped_turns += 1
            return "", None, self._empty_turn_log(final_error=True)

        max_retries = max(0, self.config.max_retries)
        # Initial request + ordinary retries + at most one free recovery request.
        max_calls = max_retries + 2
        counters = {
            "timeout": 0,
            "provider": 0,
            "temperature": 0,
            "parse": 0,
        }
        error_events: List[Dict[str, Any]] = []
        retries_performed = 0
        retry_pending = False
        total_cost = 0.0
        saw_cost = False
        unpriced_attempts = 0
        total_wait = 0.0
        total_call_elapsed = 0.0
        last_messages: List[Dict[str, Any]] = self._build_messages(self._history)
        last_response = ""
        last_usage: Any | None = None
        last_thinking: Dict[str, Any] = {}
        recovery_mode = False
        recovery_messages: List[Dict[str, Any]] | None = None
        recovery_result_recorded = False
        recovery_log: Dict[str, Any] = {
            "enabled": self.config.urge_action_max_tokens > 0,
            "urge_action_max_tokens": self.config.urge_action_max_tokens,
            "output_limit_detected": False,
            "eligible": False,
            "attempted": False,
            "succeeded": False,
            "request_count": 0,
            "initial_finish_reason": None,
            "initial_requested_max_tokens": None,
            "initial_completion_tokens": None,
            "initial_usage": None,
            "initial_response_cost_usd": None,
            "recovery_calls": [],
        }

        def finish(
            response_text: str,
            orders: List[Dict[str, Any]] | None,
            *,
            final_error: bool,
        ) -> tuple[str, List[Dict[str, Any]] | None, Dict[str, Any]]:
            nonlocal recovery_result_recorded
            if recovery_log["attempted"] and not recovery_result_recorded:
                if recovery_log["succeeded"]:
                    self.stats.urge_action_successes += 1
                else:
                    self.stats.urge_action_failures += 1
                recovery_result_recorded = True
            self._record_retry_stats(counters, total_wait, retries_performed)
            return response_text, orders, self._build_turn_log(
                messages=last_messages,
                usage=last_usage,
                response_cost=total_cost if saw_cost else None,
                response_cost_known=saw_cost and unpriced_attempts == 0,
                thinking_trace=last_thinking,
                counters=counters,
                error_events=error_events,
                retry_wait=total_wait,
                final_error=final_error,
                call_elapsed=total_call_elapsed,
                output_limit_recovery=recovery_log,
            )

        for attempt in range(1, max_calls + 1):
            call_consumes_retry = False
            if attempt > 1:
                turn_elapsed = time.monotonic() - turn_started
                if turn_elapsed > max(0.0, self.config.max_turn_time):
                    error_events.append(
                        self._error_event(
                            attempt=attempt,
                            elapsed_seconds=turn_elapsed,
                            error_kind="turn_timeout",
                            error_type="TurnTimeoutError",
                            error_message=(
                                f"Turn elapsed time {turn_elapsed:.3f}s exceeded "
                                f"max_turn_time {self.config.max_turn_time:.3f}s; "
                                "retry abandoned"
                            ),
                        )
                    )
                    self.stats.skipped_turns += 1
                    return finish(last_response, None, final_error=True)
                if retry_pending:
                    retries_performed += 1
                    call_consumes_retry = True
                    retry_pending = False

            messages = (
                recovery_messages
                if recovery_mode and recovery_messages is not None
                else self._build_messages(self._history)
            )
            last_messages = messages
            kwargs = self._completion_kwargs(
                messages, include_temperature=not self._omit_temperature
            )
            if recovery_mode:
                self._set_output_token_limit(
                    kwargs, self.config.urge_action_max_tokens
                )
                self.stats.urge_action_requests += 1
                recovery_log["attempted"] = True
                recovery_log["request_count"] += 1
                recovery_call: Dict[str, Any] | None = {
                    "attempt": attempt,
                    "retry_quota_consumed": call_consumes_retry,
                    "requested_max_tokens": self.config.urge_action_max_tokens,
                }
                recovery_log["recovery_calls"].append(recovery_call)
            else:
                recovery_call = None

            attempt_started = time.monotonic()
            try:
                response = litellm.completion(**kwargs)
            except Exception as exc:
                total_call_elapsed += time.monotonic() - attempt_started
                cost = self._exception_cost_usd(exc)
                if cost is None:
                    unpriced_attempts += 1
                if cost is not None:
                    total_cost += cost
                    saw_cost = True
                    self.stats.total_cost_usd += cost
                self.stats.total_calls += 1
                if recovery_call is not None:
                    recovery_call.update(
                        {
                            "status": "error",
                            "error_type": type(exc).__name__,
                            "error_message": str(exc),
                            "response_cost_usd": cost,
                        }
                    )

                kind = self._classify_retry_error(exc)
                error_events.append(
                    self._error_event(
                        attempt=attempt,
                        elapsed_seconds=time.monotonic() - turn_started,
                        error_kind=kind,
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                    )
                )
                is_retryable = (
                    kind in {"timeout", "provider"}
                    or kind == "temperature" and "temperature" in kwargs
                )
                error_msg = f"{type(exc).__name__}: {exc}"
                logger.error("LLM call failed: %s", error_msg)
                self.stats.errors.append(error_msg)
                if not is_retryable:
                    self.stats.skipped_turns += 1
                    return finish(last_response, None, final_error=True)

                counters[kind] += 1
                if kind == "temperature":
                    self._omit_temperature = True
                    logger.info(
                        "Model rejected temperature; retrying without it (%s)",
                        self.config.model,
                    )

                if retries_performed >= max_retries:
                    self.stats.skipped_turns += 1
                    return finish(last_response, None, final_error=True)

                wait = self._next_retry_wait(
                    failure_index=retries_performed + 1
                )
                if wait > 0:
                    time.sleep(wait)
                    total_wait += wait
                retry_pending = True
                continue

            total_call_elapsed += time.monotonic() - attempt_started

            # Successful HTTP response from the provider.
            self.stats.total_calls += 1
            usage = getattr(response, "usage", None)
            last_usage = usage
            if usage:
                self.stats.total_prompt_tokens += (
                    self._usage_int(usage, "prompt_tokens") or 0
                )
                self.stats.total_completion_tokens += (
                    self._usage_int(usage, "completion_tokens") or 0
                )
                usage_cache = self._usage_cache_metadata(usage)
                self.stats.total_cached_prompt_tokens += (
                    usage_cache["prompt_tokens_details_cached_tokens"] or 0
                )
                self.stats.total_cache_creation_input_tokens += (
                    usage_cache["cache_creation_input_tokens"] or 0
                )
                self.stats.total_cache_read_input_tokens += (
                    usage_cache["cache_read_input_tokens"] or 0
                )

            response_cost = self._response_cost_usd(response)
            if response_cost is None:
                unpriced_attempts += 1
            if response_cost is not None:
                total_cost += response_cost
                saw_cost = True
                self.stats.total_cost_usd += response_cost

            if recovery_call is not None:
                recovery_call.update(
                    {
                        "status": "response",
                        "finish_reason": self._response_finish_reason(response),
                        "usage": self._json_safe(usage) if usage else {},
                        "response_cost_usd": response_cost,
                    }
                )

            try:
                content = self._response_content_text(response)
            except Exception as exc:
                error_msg = f"{type(exc).__name__}: {exc}"
                logger.error("LLM call failed: %s", error_msg)
                self.stats.errors.append(error_msg)
                counters["provider"] += 1
                error_events.append(
                    self._error_event(
                        attempt=attempt,
                        elapsed_seconds=time.monotonic() - turn_started,
                        error_kind="provider",
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                    )
                )
                if recovery_call is not None:
                    recovery_call.update(
                        {
                            "status": "error",
                            "error_type": type(exc).__name__,
                            "error_message": str(exc),
                        }
                    )
                if retries_performed >= max_retries:
                    self.stats.skipped_turns += 1
                    return finish(last_response, None, final_error=True)
                wait = self._next_retry_wait(
                    failure_index=retries_performed + 1
                )
                if wait > 0:
                    time.sleep(wait)
                    total_wait += wait
                retry_pending = True
                continue

            last_response = content
            last_thinking = self._thinking_trace_from_response(response)
            requested_max_tokens = kwargs.get("max_tokens")
            hit_output_limit = self._response_hit_output_limit(
                response,
                requested_max_tokens=(
                    requested_max_tokens
                    if isinstance(requested_max_tokens, int)
                    else None
                ),
            )
            strict_orders = self._strict_complete_order_array(content)
            if hit_output_limit:
                self.stats.output_limit_hits += 1
                if recovery_call is not None:
                    recovery_call["output_limit_detected"] = True

            if recovery_mode:
                if strict_orders is not None:
                    recovery_log["succeeded"] = True
                    if recovery_call is not None:
                        recovery_call["valid_complete_order_array"] = True
                    return finish(content, strict_orders, final_error=False)

                if recovery_call is not None:
                    recovery_call["valid_complete_order_array"] = False
                counters["parse"] += 1
                error_events.append(
                    self._error_event(
                        attempt=attempt,
                        elapsed_seconds=time.monotonic() - turn_started,
                        error_kind="parse",
                        error_type="UrgeActionParseError",
                        error_message=(
                            "urge-action response was not one complete JSON "
                            "array of orders"
                        ),
                    )
                )
                if retries_performed >= max_retries:
                    return finish(content, None, final_error=False)
                wait = self._next_retry_wait(
                    failure_index=retries_performed + 1
                )
                if wait > 0:
                    time.sleep(wait)
                    total_wait += wait
                retry_pending = True
                continue

            if hit_output_limit:
                completion_tokens = self._usage_int(
                    usage, "completion_tokens"
                )
                recovery_log.update(
                    {
                        "output_limit_detected": True,
                        "initial_finish_reason": self._response_finish_reason(
                            response
                        ),
                        "initial_requested_max_tokens": requested_max_tokens,
                        "initial_completion_tokens": completion_tokens,
                        "initial_usage": (
                            self._json_safe(usage) if usage else {}
                        ),
                        "initial_response_cost_usd": response_cost,
                    }
                )
                if (
                    strict_orders is None
                    and self.config.urge_action_max_tokens > 0
                ):
                    recovery_log["eligible"] = True
                    recovery_messages = self._build_urge_action_messages(
                        messages,
                        response,
                        content,
                    )
                    recovery_mode = True
                    # This immediate request is the one free recovery call.
                    retry_pending = False
                    continue

            orders = extract_json_array(content)
            if orders is not None:
                return finish(content, orders, final_error=False)

            # Preserve existing behavior for non-recovery empty responses.
            if not content:
                return finish(content, [], final_error=False)

            counters["parse"] += 1
            error_events.append(
                self._error_event(
                    attempt=attempt,
                    elapsed_seconds=time.monotonic() - turn_started,
                    error_kind="parse",
                    error_type="ParseError",
                    error_message="unparseable JSON orders",
                )
            )
            if retries_performed >= max_retries:
                return finish(content, None, final_error=False)

            self._history.append(
                {"role": "assistant", "content": "ORDERS: parse failed"}
            )
            self._history.append(
                {"role": "user", "content": self._parse_correction_message()}
            )
            wait = self._next_retry_wait(
                failure_index=retries_performed + 1
            )
            if wait > 0:
                time.sleep(wait)
                total_wait += wait
            retry_pending = True

        # Safe fallback; the loop bound includes every permitted call.
        self.stats.skipped_turns += 1
        return finish(last_response, None, final_error=True)

    def _record_retry_stats(
        self,
        counters: Dict[str, int],
        total_wait: float,
        retries_performed: int,
    ) -> None:
        self.stats.timeout_error_count += counters["timeout"]
        self.stats.provider_error_count += counters["provider"]
        self.stats.temperature_error_count += counters["temperature"]
        self.stats.parse_error_count += counters["parse"]
        self.stats.retries += retries_performed
        self.stats.retry_wait_seconds += total_wait

    @staticmethod
    def _error_event(
        *,
        attempt: int,
        elapsed_seconds: float,
        error_kind: str,
        error_type: str,
        error_message: str,
    ) -> Dict[str, Any]:
        return llm_logging.error_event(
            attempt=attempt,
            elapsed_seconds=elapsed_seconds,
            error_kind=error_kind,
            error_type=error_type,
            error_message=error_message,
        )

    def _next_retry_wait(self, *, failure_index: int) -> float:
        """Staged jitter backoff after failure ``failure_index``.

        ``retry_max_time`` caps each individual wait (per attempt), not the
        cumulative wait across the turn. With the defaults, the wait ranges
        are 4--16s, 8--32s, then 16--64s for every later retry.
        """
        import random

        initial = max(0.0, self.config.retry_initial_seconds)
        max_time = max(0.0, self.config.retry_max_time)
        stage = min(max(0, failure_index - 1), 2)
        floor = initial * (2**stage)
        ceiling = floor * 4
        if max_time > 0:
            floor = min(floor, max_time)
            ceiling = min(ceiling, max_time)
        return random.uniform(floor, ceiling) if ceiling > 0 else 0.0

    def _empty_turn_log(self, *, final_error: bool) -> Dict[str, Any]:
        return self._build_turn_log(
            messages=[],
            usage=None,
            response_cost=None,
            thinking_trace={},
            counters={
                "timeout": 0,
                "provider": 0,
                "temperature": 0,
                "parse": 0,
            },
            error_events=[],
            retry_wait=0.0,
            final_error=final_error,
            call_elapsed=0.0,
        )

    def _build_turn_log(
        self,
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
        return llm_logging.build_turn_log(
            messages=messages,
            usage=usage,
            response_cost=response_cost,
            thinking_trace=thinking_trace,
            counters=counters,
            error_events=error_events,
            retry_wait=retry_wait,
            final_error=final_error,
            call_elapsed=call_elapsed,
            output_limit_recovery=output_limit_recovery,
            response_cost_known=response_cost_known,
        )

    @staticmethod
    def _classify_retry_error(exc: Exception) -> str:
        return llm_completion.classify_retry_error(exc)

    @classmethod
    def _exception_cost_usd(cls, exc: Exception) -> float | None:
        return llm_logging.exception_cost_usd(exc)

    def _build_messages(self, history: List[Dict[str, str]]) -> List[Dict[str, Any]]:
        """Build the full message list, putting persistent memory before history.

        When prompt caching is enabled, only stable prefixes are marked ephemeral:
        system rules (including 2v2 / team-chat instructions and per-match metadata),
        and the skill handbook when present. Scratchpad, order recap, tick history,
        team chat, and current game state are never cache-marked.
        """
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": self._system_prompt_content()}
        ]
        if self.config.skill_handbook_text:
            messages.append(self._skill_handbook_message())
        if self.config.enable_scratchpad:
            messages.append({"role": "user", "content": self._build_scratchpad_message()})
        if (
            self.config.order_history_window > 0
            and self._order_recap_active
            and self._order_log
        ):
            messages.append(
                {"role": "user", "content": self._build_recap_message()}
            )
        messages.extend(history)
        return messages

    def _system_prompt_content(self) -> str | List[Dict[str, Any]]:
        if not self._should_use_prompt_cache_control():
            return self._system_prompt
        return [self._cacheable_text_block(self._system_prompt)]

    def _skill_handbook_message(self) -> Dict[str, Any]:
        content: str | List[Dict[str, Any]] = self.config.skill_handbook_text or ""
        if self._should_use_prompt_cache_control():
            content = [self._cacheable_text_block(content)]
        return {"role": "user", "content": content}

    def _should_use_prompt_cache_control(self) -> bool:
        return llm_context.should_use_prompt_cache_control(self.config)

    @staticmethod
    def _cacheable_text_block(text: str) -> Dict[str, Any]:
        return llm_context.cacheable_text_block(text)

    def _build_scratchpad_message(self) -> str:
        return llm_context.build_scratchpad_message(
            self._scratchpad, self._effective_scratchpad_char_cap()
        )

    def _effective_scratchpad_char_cap(self) -> int:
        return max(0, self.config.scratchpad_char_cap)

    @staticmethod
    def _response_cost_usd(response: Any) -> float | None:
        return llm_logging.response_cost_usd(response)

    @staticmethod
    def _thinking_trace_from_response(response: Any) -> Dict[str, Any]:
        return llm_logging.thinking_trace_from_response(response)

    @staticmethod
    def _summarize_orders(orders: List[Dict[str, Any]]) -> str:
        return llm_context.summarize_orders(orders)

    @classmethod
    def _summarize_order_response(
        cls, orders: List[Dict[str, Any]], parse_failed: bool = False
    ) -> str:
        """Produce a compact order summary for retained assistant history."""
        if parse_failed:
            return "ORDERS: parse failed; no valid orders"
        return f"ORDERS: {cls._summarize_orders(orders)}"

    def _scratchpad_before_for_log(self) -> str | None:
        if not self.config.enable_scratchpad:
            return None
        return self._scratchpad

    def _build_scratchpad_log(
        self,
        before: str | None,
        model_written: str | None = None,
        after: str | None = None,
        truncated: str = "",
    ) -> Dict[str, Any]:
        return llm_logging.build_scratchpad_log(
            before, model_written, after, truncated,
            char_cap=self._effective_scratchpad_char_cap(), tick=self._current_tick,
            enabled=self.config.enable_scratchpad,
        )

    @staticmethod
    def _scratchpad_event_from_log(log: Dict[str, Any]) -> Dict[str, Any]:
        return llm_logging.scratchpad_event_from_log(log)

    @property
    def last_scratchpad_event(self) -> Dict[str, Any] | None:
        if self._last_scratchpad_event is None:
            return None
        return dict(self._last_scratchpad_event)

    def _process_response_extras(
        self,
        orders: List[Dict[str, Any]],
        scratchpad_before: str | None,
    ) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """Strip pseudo-orders (scratchpad, team_message) and apply updates."""
        engine_orders: List[Dict[str, Any]] = []
        model_written: str | None = None
        team_message = ""

        for order in orders:
            action = order.get("action")
            if action == SCRATCHPAD_UPDATE_ACTION:
                content = order.get("content")
                if isinstance(content, str):
                    model_written = content
                continue
            if action == TEAM_MESSAGE_ACTION:
                content = order.get("content")
                if isinstance(content, str):
                    team_message = content.strip()
                continue
            engine_orders.append(order)

        self._last_team_message = team_message if self.config.enable_team_chat else ""

        if not self.config.enable_scratchpad or model_written is None:
            return engine_orders, self._build_scratchpad_log(scratchpad_before)

        cap = self._effective_scratchpad_char_cap()
        after = model_written[:cap]
        truncated = model_written[cap:]
        self._scratchpad = after
        return engine_orders, self._build_scratchpad_log(
            scratchpad_before,
            model_written=model_written,
            after=after,
            truncated=truncated,
        )

    @staticmethod
    def _extract_order_failures(state: str) -> List[str]:
        return llm_context.extract_order_failures(state)

    def _annotate_last_orders(self, state: str) -> None:
        """Annotate the previous tick's recap entry with failure info from alerts."""
        if not self._order_log:
            return
        failures = self._extract_order_failures(state)
        if not failures:
            return
        # Don't double-annotate
        if " [FAILED:" in self._order_log[-1]:
            return
        self._order_log[-1] += " [FAILED: " + "; ".join(failures) + "]"

    def _record_orders(self, state: str, orders: List[Dict[str, Any]]) -> None:
        """Append a compact summary of this tick's orders to the log."""
        # Extract tick number from state header
        tick = self._current_tick
        if tick is None:
            m = re.search(r"TICK\s+(\d+)", state)
            tick = int(m.group(1)) if m else len(self._order_log)
        summary = self._summarize_orders(orders)
        self._order_log.append(f"T{tick}: {summary}")

    def _build_recap_message(self) -> str:
        return llm_context.build_recap_message(self._order_log, self.config.order_history_window)

    def _trim_history(self) -> None:
        # Order recap lives in the fixed prefix; keep it out of sliding history.
        self._history = [
            m
            for m in self._history
            if not m.get("content", "").startswith("YOUR ORDER HISTORY")
        ]

        # Keep user/assistant pairs for (history_window - 1) past ticks. The current
        # tick's user message is appended in get_orders() before each LLM call, so at
        # call time the variable history length is 2*(history_window - 1) + 1.
        max_messages = 2 * max(0, self.config.history_window - 1)
        if len(self._history) > max_messages:
            if max_messages == 0:
                self._history = []
            else:
                self._history = self._history[-max_messages:]
            if self.config.order_history_window > 0:
                self._order_recap_active = True

    def _finalize_last_call_log(
        self, scratchpad_log: Dict[str, Any] | None = None
    ) -> None:
        if self._pending_call_log is None:
            return
        pending = self._pending_call_log
        self._pending_call_log = None
        self._log_call(
            pending["messages"],
            pending["response"],
            pending["usage"],
            pending["response_cost"],
            pending.get("provider_retry"),
            scratchpad_log,
            pending.get("thinking_trace"),
            pending.get("output_limit_recovery"),
        )

    def _log_call(
        self,
        messages: List[Dict[str, Any]],
        response: str,
        usage: Any | None,
        response_cost: float | None,
        provider_retry_log: Dict[str, Any] | None = None,
        scratchpad_log: Dict[str, Any] | None = None,
        thinking_trace: Dict[str, Any] | None = None,
        output_limit_recovery: Dict[str, Any] | None = None,
    ) -> None:
        if not self.config.log_dir:
            return
        self._call_counter += 1
        log_path = Path(self.config.log_dir) / f"call_{self._call_counter:04d}.json"
        log_data = llm_logging.build_call_log(
            self.config, messages, response, usage, response_cost,
            provider_retry_log, scratchpad_log, thinking_trace, output_limit_recovery,
            call_number=self._call_counter,
            rules_document_hash=self._rules_document_hash,
            prompt_cache_control_used=self._should_use_prompt_cache_control(),
        )
        log_path.write_text(json.dumps(log_data, indent=2), encoding="utf-8")

    @classmethod
    def _usage_cache_metadata(cls, usage: Any | None) -> Dict[str, Any]:
        return llm_logging.usage_cache_metadata(usage)

    @classmethod
    def _usage_int(cls, usage: Any | None, *path: str) -> int | None:
        return llm_logging.usage_int(usage, *path)

    @classmethod
    def _json_safe(cls, value: Any) -> Any:
        return llm_logging.json_safe(value)
