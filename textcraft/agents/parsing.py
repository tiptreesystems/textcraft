"""JSON extraction from LLM output text."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional


def extract_json_array(text: str) -> Optional[List[Dict[str, Any]]]:
    """Extract a JSON array of order dicts from free-form LLM output.

    Parsing pipeline (tried in order):
    1. Direct parse of the full text
    2. Extract from markdown code block (```json ... ```)
    3. Bracket extraction — first '[' to last ']'
    4. Single object — first '{' to last '}', wrapped in list
    5. Truncation recovery — extract complete objects from truncated array
    6. Fallback — return None (parse failure)

    Post-extraction: filter to keep only dicts with an "action" key.

    Returns:
        List of order dicts on successful parse (may be empty, e.g. for "[]"),
        or None if the text could not be parsed at all.
    """
    stripped = text.strip()
    if not stripped:
        return None

    # Strip <think>...</think> blocks (chain-of-thought reasoning)
    stripped = _strip_think_tags(stripped)

    # Strip markdown code fences so truncated fenced JSON falls through
    # to later recovery steps.
    stripped = _strip_code_fences(stripped)

    # 1. Direct parse
    parsed = _try_parse(stripped)
    if parsed is not None:
        return _filter_actions(parsed)

    # 2. Bracket extraction
    first_bracket = stripped.find("[")
    last_bracket = stripped.rfind("]")
    if first_bracket != -1 and last_bracket > first_bracket:
        parsed = _try_parse(stripped[first_bracket : last_bracket + 1])
        if parsed is not None:
            return _filter_actions(parsed)

    # 3. Single object
    first_brace = stripped.find("{")
    last_brace = stripped.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        parsed = _try_parse(stripped[first_brace : last_brace + 1])
        if parsed is not None:
            if isinstance(parsed, dict):
                return _filter_actions([parsed])
            return _filter_actions(parsed)

    # 4. Truncation recovery — extract complete JSON objects from a
    #    truncated array like '[{...}, {...}, {incomple'
    recovered = _recover_truncated_array(stripped)
    if recovered is not None:
        return _filter_actions(recovered)

    # 5. Fallback — parse failure
    return None


def _strip_think_tags(text: str) -> str:
    """Remove <think>...</think> blocks from LLM output.

    Handles both complete blocks and unclosed tags (where the model
    used all its tokens on thinking and never produced orders).
    """
    # Complete: <think>...</think> (possibly multiple)
    result = re.sub(r"<think>[\s\S]*?</think>", "", text)
    # Unclosed: <think>... (no closing tag — take everything after it as lost)
    result = re.sub(r"<think>[\s\S]*", "", result)
    return result.strip()


def _strip_code_fences(text: str) -> str:
    """Remove markdown code fences, handling both complete and truncated blocks."""
    # Complete fences: ```json ... ```
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if match:
        return match.group(1).strip()
    # Truncated fence: ```json ... (no closing ```)
    match = re.search(r"```(?:json)?\s*([\s\S]*)", text)
    if match:
        return match.group(1).strip()
    return text


def _recover_truncated_array(text: str) -> Optional[List[Dict[str, Any]]]:
    """Extract complete JSON objects from a truncated array.

    Handles cases like: '[{"action":"move",...}, {"action":"att'
    by finding each complete top-level object via brace matching.
    """
    first_bracket = text.find("[")
    if first_bracket == -1:
        return None

    results = []
    i = first_bracket + 1
    while i < len(text):
        # Skip whitespace and commas
        while i < len(text) and text[i] in " \t\n\r,":
            i += 1
        if i >= len(text) or text[i] == "]":
            break
        if text[i] != "{":
            break

        # Find matching closing brace (respecting nesting and strings)
        end = _find_matching_brace(text, i)
        if end == -1:
            break  # Truncated object — stop here

        obj = _try_parse(text[i : end + 1])
        if isinstance(obj, dict):
            results.append(obj)
        i = end + 1

    return results if results else None


def _find_matching_brace(text: str, start: int) -> int:
    """Find the closing '}' matching the '{' at start, respecting strings."""
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        c = text[i]
        if escape:
            escape = False
            continue
        if c == "\\":
            escape = True
            continue
        if c == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _try_parse(text: str) -> Any:
    """Try to parse JSON text, return parsed value or None."""
    try:
        result = json.loads(text)
        if isinstance(result, (list, dict)):
            return result
        return None
    except (json.JSONDecodeError, ValueError):
        return None


def _filter_actions(items: Any) -> List[Dict[str, Any]]:
    """Keep only dicts that have an 'action' key."""
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict) and "action" in item]


def parse_complete_order_array(text: str) -> List[Dict[str, Any]] | None:
    """Parse only a complete JSON order array, without truncation recovery."""
    stripped = text.strip()
    if not stripped:
        return None

    # A complete reasoning block may precede the JSON for providers that
    # expose thinking inline. An unclosed block is necessarily incomplete.
    stripped = re.sub(
        r"<think>[\s\S]*?</think>",
        "",
        stripped,
        flags=re.IGNORECASE,
    ).strip()
    if re.search(r"<think>", stripped, flags=re.IGNORECASE):
        return None

    fenced = re.fullmatch(
        r"```(?:json)?\s*([\s\S]*?)\s*```",
        stripped,
        flags=re.IGNORECASE,
    )
    if fenced:
        stripped = fenced.group(1).strip()

    try:
        parsed = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(parsed, list):
        return None
    if not all(
        isinstance(order, dict) and "action" in order for order in parsed
    ):
        return None
    return parsed
