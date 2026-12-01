"""Capture team chat and reconstruct missing conversations from call logs."""

import json
import re
from pathlib import Path

from textcraft.replay.html import generate_html


def capture_conversation(
    team_chat, enabled_teams, window: int, *,
    player_windows: dict[int, int] | None = None,
    teams: list[list[int]] | None = None,
):
    """Serialize team chat for replay HTML (None when chat is disabled)."""
    if not enabled_teams:
        return None
    conversation = {
        "window": max(1, window),
        "enabled_teams": sorted(enabled_teams),
        "messages": team_chat.export_messages(),
    }
    if player_windows is not None:
        # A replay panel combines both teammates' views. If they have different
        # overrides, show their union; actual prompts still use each seat's cap.
        team_windows = {
            str(tid): max(
                (max(0, player_windows.get(pid, window)) for pid in members),
                default=max(0, window),
            )
            for tid, members in enumerate(teams or [[1, 2], [3, 4]], start=1)
            if tid in enabled_teams
        }
        conversation["player_windows"] = {
            str(pid): max(0, value) for pid, value in player_windows.items()
        }
        conversation["team_windows"] = team_windows
        # Legacy viewers still have a scalar fallback. New viewers use the map.
        conversation["window"] = max(team_windows.values(), default=max(0, window))
    return conversation


_CHAT_WINDOW_RE = re.compile(r"history window (\d+) (?:messages|ticks)", re.I)
_TICK_HEADER_RE = re.compile(r"^=== TICK (\d+)", re.MULTILINE)


def _player_id_from_log_dir(name: str) -> int | None:
    match = re.fullmatch(r"p([1-4])", name)
    return int(match.group(1)) if match else None


def _team_id_for_player(player_id: int, teams: list[list[int]]) -> int:
    for index, team in enumerate(teams):
        if player_id in team:
            return index + 1
    return player_id


def _tick_from_call_log(call_data: dict) -> int | None:
    tick = call_data.get("scratchpad_tick")
    if tick is not None:
        return int(tick)
    for msg in reversed(call_data.get("messages", [])):
        if msg.get("role") != "user":
            continue
        content = msg.get("content", "")
        if not isinstance(content, str):
            continue
        match = _TICK_HEADER_RE.search(content)
        if match:
            return int(match.group(1))
    return None


def _team_message_from_call_log(call_data: dict) -> str:
    from textcraft.agents.parsing import extract_json_array

    response = call_data.get("response", "")
    if not isinstance(response, str):
        return ""
    parsed = extract_json_array(response)
    if not parsed:
        return ""
    for item in parsed:
        if item.get("action") == "team_message":
            content = item.get("content", "")
            if isinstance(content, str):
                return content.strip()
    return ""


def _chat_window_from_call_log(call_data: dict) -> int | None:
    for msg in call_data.get("messages", []):
        if msg.get("role") != "system":
            continue
        content = msg.get("content", "")
        if isinstance(content, str):
            match = _CHAT_WINDOW_RE.search(content)
            if match:
                return int(match.group(1))
    return None


def extract_conversation_from_call_logs(
    game_dir: Path | str,
    *,
    teams: list[list[int]] | None = None,
    window: int | None = None,
) -> dict | None:
    """
    Rebuild team chat for replay export from saved p*/call_*.json logs.

    Used when a game was played with chat enabled but replay.json was written
    before conversation export existed.
    """
    game_dir = Path(game_dir)
    teams = teams or [[1, 2], [3, 4]]
    messages: list[dict] = []
    teams_with_chat: set[int] = set()
    detected_window = window

    for player_dir in sorted(game_dir.iterdir()):
        if not player_dir.is_dir():
            continue
        player_id = _player_id_from_log_dir(player_dir.name)
        if player_id is None:
            continue
        team_id = _team_id_for_player(player_id, teams)
        for call_path in sorted(player_dir.glob("call_*.json")):
            with open(call_path, encoding="utf-8") as handle:
                call_data = json.load(handle)
            if detected_window is None:
                parsed_window = _chat_window_from_call_log(call_data)
                if parsed_window is not None:
                    detected_window = parsed_window
            tick = _tick_from_call_log(call_data)
            content = _team_message_from_call_log(call_data)
            if tick is None or not content:
                continue
            messages.append(
                {
                    "tick": tick,
                    "team_id": team_id,
                    "from_player_id": player_id,
                    "content": content,
                }
            )
            teams_with_chat.add(team_id)

    if not messages:
        return None

    messages.sort(key=lambda item: (item["tick"], item["team_id"], item["from_player_id"]))
    return {
        "window": max(1, detected_window or 1),
        "enabled_teams": sorted(teams_with_chat),
        "messages": messages,
    }


def repair_replay_conversation(
    game_dir: Path | str,
    *,
    window: int | None = None,
    regenerate_html: bool = True,
) -> bool:
    """Backfill replay.json conversation from call logs and optionally rebuild HTML."""
    game_dir = Path(game_dir)
    replay_path = game_dir / "replay.json"
    if not replay_path.exists():
        return False

    with open(replay_path, encoding="utf-8") as handle:
        replay_data = json.load(handle)

    teams = replay_data.get("teams") or [[1, 2], [3, 4]]
    conversation = extract_conversation_from_call_logs(
        game_dir,
        teams=teams,
        window=window,
    )
    if conversation is None:
        return False

    replay_data["conversation"] = conversation
    with open(replay_path, "w", encoding="utf-8") as handle:
        json.dump(replay_data, handle, separators=(",", ":"))

    if regenerate_html:
        generate_html(replay_data, str(game_dir / "replay.html"))
    return True
