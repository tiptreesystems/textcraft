"""Prompt and history formatting helpers. LLMAgent owns all persistent state."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from textcraft.agents.llm_types import LLMAgentConfig
from textcraft.config.prompt import render_balance


_BUNDLED_SYSTEM_PROMPT = Path(__file__).parent / "system_prompt.md"
_BUNDLED_SYSTEM_PROMPT_SCRATCHPAD = Path(__file__).parent / "system_prompt_scratchpad.md"
_BUNDLED_SYSTEM_PROMPT_IMP_NOTES = Path(__file__).parent / "system_prompt_imp_notes.md"
_BUNDLED_SYSTEM_PROMPT_IMP_NOTES_MEMORY = (
    Path(__file__).parent / "system_prompt_imp_notes_memory.md"
)
_BUNDLED_SYSTEM_PROMPT_2V2 = Path(__file__).parent / "system_prompt_2v2.md"
_BUNDLED_SYSTEM_PROMPT_2V2_PRIVATE = (
    Path(__file__).parent / "system_prompt_2v2_private.md"
)
_BUNDLED_SYSTEM_PROMPT_2V2_TEAM_CHAT = (
    Path(__file__).parent / "system_prompt_2v2_team_chat.md"
)
SCRATCHPAD_UPDATE_ACTION = "update_scratchpad"
TEAM_MESSAGE_ACTION = "team_message"


def _compose_bundled_rules_prompt(
    *, enable_scratchpad: bool, enable_memory: bool
) -> str:
    """Assemble base rules + optional scratchpad/memory notes + important notes."""
    base = _BUNDLED_SYSTEM_PROMPT.read_text(encoding="utf-8")
    # Defense in depth: drop any leftover SCRATCHPAD_ONLY marker blocks.
    base = re.sub(
        r"<!--\s*SCRATCHPAD_ONLY_START\s*-->.*?<!--\s*SCRATCHPAD_ONLY_END\s*-->\s*",
        "",
        base,
        flags=re.DOTALL | re.IGNORECASE,
    )
    parts = [base.rstrip()]
    if enable_scratchpad:
        parts.append(
            _BUNDLED_SYSTEM_PROMPT_SCRATCHPAD.read_text(encoding="utf-8").strip()
        )
    imp_notes = _BUNDLED_SYSTEM_PROMPT_IMP_NOTES.read_text(encoding="utf-8").rstrip()
    if enable_memory:
        memory_notes = _BUNDLED_SYSTEM_PROMPT_IMP_NOTES_MEMORY.read_text(
            encoding="utf-8"
        ).strip()
        # Insert memory bullets after the Resources note (before Order persistence).
        anchor = "- **Order persistence**:"
        if anchor in imp_notes:
            imp_notes = imp_notes.replace(
                anchor, f"{memory_notes}\n{anchor}", 1
            )
        else:
            imp_notes = f"{imp_notes}\n{memory_notes}"
    parts.append(imp_notes.strip())
    return "\n\n".join(parts) + "\n"


def _ally_player_id(player_id: int, teams: List[List[int]]) -> Optional[int]:
    for team in teams:
        if player_id in team:
            others = [pid for pid in team if pid != player_id]
            return others[0] if others else None
    return None


def _has_team_roster(config: LLMAgentConfig) -> bool:
    """True when Match info should use the 2v2-style roster table (incl. 2v1 solo)."""
    return bool(config.teams) and bool(config.player_start_positions)


def _player_model_labels(config: LLMAgentConfig) -> Dict[int, str]:
    """Map player id -> model name for all players in a team match."""
    teams = config.teams or [[1, 2], [3, 4]]
    all_pids = sorted(pid for team in teams for pid in team)
    if config.anonymous:
        return {pid: "anonymous" for pid in all_pids}

    labels: Dict[int, str] = dict(config.team_player_labels)
    if config.player_id is not None:
        enemy_team = next((t for t in teams if config.player_id not in t), None)
        if enemy_team and config.opponent_labels:
            for pid, label in zip(sorted(enemy_team), config.opponent_labels):
                labels[pid] = label
    return labels


def _team_match_info_lines(
    config: LLMAgentConfig,
    *,
    defeated_player_ids: Optional[Set[int]] = None,
) -> List[str]:
    """Roster table and team-specific match notes for 2v2 / 2v1."""
    if not _has_team_roster(config):
        return []

    positions = config.player_start_positions
    teams = config.teams or [[1, 2], [3, 4]]

    defeated = defeated_player_ids or set()
    labels = _player_model_labels(config)
    lines = [
        "",
        "| Team | Player | Model |",
        "| ---- | ------ | ----- |",
    ]
    for team_idx, members in enumerate(teams, start=1):
        for pid in sorted(members):
            if pid not in positions:
                continue
            model = labels.get(pid, "—")
            player_col = f"P{pid}"
            if pid == config.player_id:
                player_col += " (you)"
            if pid in defeated:
                player_col += " (defeated)"
            lines.append(f"| {team_idx} | {player_col} | {model} |")

    if config.swap_sides:
        lines.append("")
        lines.append(
            "- SIDE_SWAP: CLI slots 1–2 control Players 3–4 on the right; "
            "slots 3–4 control Players 1–2 on the left."
        )

    if config.player_id is not None:
        ally_id = _ally_player_id(config.player_id, teams)
        if ally_id is not None:
            ally_line = f"- ALLY: P{ally_id}"
            if ally_id in defeated:
                ally_line += " (defeated)"
            lines.append(ally_line)

    return lines


def build_system_prompt(config: LLMAgentConfig, defeated_player_ids: Set[int]) -> tuple[str, str]:
    if config.system_prompt_path:
        # Custom path replaces the full assembled rules document.
        prompt = Path(config.system_prompt_path).read_text(encoding="utf-8")
    else:
        prompt = _compose_bundled_rules_prompt(
            enable_scratchpad=config.enable_scratchpad,
            enable_memory=config.enable_memory,
        )
        if config.team_mode:
            team_path = (
                _BUNDLED_SYSTEM_PROMPT_2V2
                if config.shared_ally_observations
                else _BUNDLED_SYSTEM_PROMPT_2V2_PRIVATE
            )
            team = team_path.read_text(encoding="utf-8")
            prompt = prompt.rstrip() + "\n\n---\n\n" + team

    prompt = render_balance(prompt)
    rules_document_hash = hashlib.sha256(
        prompt.encode("utf-8")
    ).hexdigest()

    match_info = []
    if _has_team_roster(config):
        match_info.extend(
            _team_match_info_lines(
                config,
                defeated_player_ids=defeated_player_ids,
            )
        )
    elif not config.team_mode:
        if config.player_id is not None:
            match_info.append(f"- YOUR_SLOT: P{config.player_id}")
            opponent_pid = 2 if config.player_id == 1 else 1
            if not config.anonymous:
                if config.opponent_labels:
                    match_info.append(
                        "- OPPONENT: "
                        f"P{opponent_pid} ({config.opponent_labels[0]})"
                    )
                else:
                    match_info.append(f"- OPPONENT: P{opponent_pid}")
            else:
                match_info.append(f"- OPPONENT: P{opponent_pid}")
                match_info.append("- PLAYER_NAMES: anonymous")
        elif not config.anonymous:
            if config.opponent_labels:
                match_info.append(
                    "- OPPONENT: " + config.opponent_labels[0]
                )
        else:
            match_info.append("- PLAYER_NAMES: anonymous")
    if config.map_name:
        match_info.append(f"- MAP: {config.map_name}")
    if config.map_width is not None and config.map_height is not None:
        match_info.append(
            f"- MAP_SIZE: {config.map_width}x{config.map_height}"
        )
    if config.win_condition:
        wc = config.win_condition
        team_wc = config.team_mode or _has_team_roster(config)
        if team_wc and wc in (
            "command_center_destruction",
            "team_command_center_destruction",
        ):
            # Same wording formerly in system_prompt_2v2.md win-condition section.
            match_info.append(
                "- WIN_CONDITION: Destroy all enemy command centers. "
                "Your team wins when the enemy team has no command centers left. "
                "Your team loses when your team has no command centers left."
            )
        else:
            if wc in (
                "command_center_destruction",
                "team_command_center_destruction",
            ):
                desc = "Destroy all enemy command centers"
            elif wc == "kill_all_enemy_units":
                desc = (
                    "Eliminate all enemy units while keeping at least one ally unit alive; "
                    "if both teams have 0 units it is a draw"
                    if team_wc
                    else "Have >=1 unit alive while the enemy has 0; if both have 0 it is a draw"
                )
            else:
                desc = wc
            match_info.append(f"- WIN_CONDITION: {desc}")
    if config.max_ticks is not None:
        draw_rule = "draw if reached"
        if config.end_when_no_win_possible:
            draw_rule += (
                "; the match also ends as a draw as soon as "
                "no side can still destroy the other side's command centers before then, counting every "
                "unit, resource and orbital strike either side could still use"
            )
        match_info.append(f"- MAX_TICKS: {config.max_ticks} ({draw_rule})")
    if config.team_mode and config.enable_team_chat:
        match_info.append(
            "- TEAM_CHAT: enabled "
            f"(history window {config.conversation_history_window} ticks)"
        )
    if config.team_mode:
        match_info.append(
            "- ALLY_VISION: "
            + (
                "shared"
                if config.shared_ally_observations
                else "private (ally visibility only in LIVE INTEL when in your vision)"
            )
        )

    if match_info:
        prompt = (
            prompt.rstrip()
            + "\n\n---\n## Match info\n"
            + "\n".join(match_info)
            + "\n"
        )

    if config.team_mode and config.enable_team_chat:
        team_chat_prompt = _BUNDLED_SYSTEM_PROMPT_2V2_TEAM_CHAT.read_text(
            encoding="utf-8"
        ).strip()
        prompt = f"{prompt.rstrip()}\n\n---\n{team_chat_prompt}\n"

    return prompt, rules_document_hash


def parse_correction_message(config: LLMAgentConfig) -> str:
    correction = (
        "Your response could not be parsed as a valid JSON array of orders. "
        "Please respond with ONLY a JSON array of order objects. "
    )
    if config.enable_scratchpad:
        correction += (
            "You may optionally include one "
            '{"action":"update_scratchpad","content":"..."} object. '
        )
    if config.enable_team_chat and config.team_mode:
        correction += (
            "You may optionally include one "
            '{"action":"team_message","content":"..."} object. '
        )
    correction += (
        "Example:\n"
        '[{"action":"produce","structure_id":"abc123de","unit_type":"soldier"}]\n'
        "Or [] if you have no orders."
    )
    return correction


def should_use_prompt_cache_control(config: LLMAgentConfig) -> bool:
    if config.prompt_cache_mode == "off":
        return False
    if config.prompt_cache_mode == "force":
        return True
    return model_supports_litellm_cache_control(config.model)


def model_supports_litellm_cache_control(model: str) -> bool:
    normalized = model.lower()
    return normalized.startswith(
        ("anthropic/", "bedrock/", "gemini/", "vertex_ai/", "vertex_ai_beta/")
    )


def cacheable_text_block(text: str) -> Dict[str, Any]:
    return {
        "type": "text",
        "text": text,
        "cache_control": {"type": "ephemeral"},
    }


def summarize_orders(orders: List[Dict[str, Any]]) -> str:
    """Produce a compact one-line summary of orders."""
    parts: List[str] = []
    for o in orders:
        action = o.get("action", "?")
        if action in ("request_detail", SCRATCHPAD_UPDATE_ACTION, TEAM_MESSAGE_ACTION):
            continue  # skip non-engine actions
        elif action == "produce":
            parts.append(f"produce({o.get('unit_type', '?')})")
        elif action == "build":
            stype = o.get("structure_type", "?")
            pos = o.get("position", "?")
            parts.append(f"build({stype}@{pos})")
        elif action == "move":
            n = len(o.get("unit_ids", []))
            tgt = o.get("target", "?")
            parts.append(f"move({n}u->{tgt})")
        elif action == "attack":
            n = len(o.get("unit_ids", []))
            tid = o.get("target_id", "?")
            parts.append(f"attack({n}u->{tid[:8]})")
        elif action == "harvest":
            parts.append("harvest")
        elif action == "set_rally":
            pos = o.get("position", "?")
            parts.append(f"rally->{pos}")
        elif action == "set_group":
            parts.append(f"group({o.get('group_name', '?')})")
        else:
            parts.append(f"{action}(...)")
    return ", ".join(parts) if parts else "(no orders)"


def extract_order_failures(state: str) -> List[str]:
    """Extract failure alert messages from rendered game state."""
    failures: List[str] = []
    current_type: str | None = None
    type_indent: int | None = None
    in_alerts = False
    for raw in state.split("\n"):
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("ALERTS:"):
            in_alerts = True
            current_type = None
            type_indent = None
            continue
        if not in_alerts:
            continue
        # Next top-level section ends ALERTS.
        if stripped and not line.startswith(" ") and stripped.endswith(":"):
            break
        if not stripped:
            continue

        indent = len(line) - len(line.lstrip(" "))
        # Optional player headers like "P1:" (ignored if present).
        if (
            indent == 2
            and stripped.startswith("P")
            and stripped.endswith(":")
            and stripped[1:-1].isdigit()
        ):
            current_type = None
            type_indent = None
            continue
        if (
            indent in (2, 4)
            and stripped.endswith(":")
            and not stripped.startswith("-")
        ):
            current_type = stripped[:-1]
            type_indent = indent
            continue
        if (
            current_type
            in (
                "ORDER_FAILED",
                "REPAIR_STALLED_NO_RESOURCES",
            )
            and type_indent is not None
            and indent > type_indent
        ):
            failures.append(stripped)
            continue

        # Legacy bullet format (older logs / synthetic test states).
        if stripped.startswith("- ORDER_FAILED:"):
            failures.append(stripped[len("- ORDER_FAILED:") :].strip())
            current_type = None
            type_indent = None
        elif stripped.startswith("- REPAIR_STALLED_NO_RESOURCES:"):
            failures.append(
                stripped[len("- REPAIR_STALLED_NO_RESOURCES:") :].strip()
            )
            current_type = None
            type_indent = None
    return failures


def build_scratchpad_message(scratchpad: str, char_cap: int) -> str:
    cap = char_cap
    content = scratchpad if scratchpad else "(empty)"
    return (
        "SCRATCHPAD (persistent text buffer shown to you each tick):\n"
        f"Current scratchpad ({len(scratchpad)}/{cap} chars):\n"
        f"{content}\n\n"
        "You may update it using this pseudo-order in your orders JSON array:\n"
        f'{{"action":"{SCRATCHPAD_UPDATE_ACTION}","content":"free-form strategic notes"}}\n'
        f"Rules: hard cap {cap} characters; content beyond the cap is "
        "truncated from the end; update_scratchpad replaces the entire "
        "scratchpad, so include everything you want to keep; updating is "
        "optional. Use it in whatever way helps you win."
    )


def build_recap_message(order_log: List[str], window: int) -> str:
    """Build a compact recap of recent orders issued so far."""
    window = max(0, window)
    if window == 0:
        return ""
    entries = order_log[-window:]
    return (
        "YOUR ORDER HISTORY (compact log of your most recent orders):\n"
        + "\n".join(entries)
    )
