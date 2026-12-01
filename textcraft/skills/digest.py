"""Deterministic game digest generation for skill extraction."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Iterable

from textcraft.config.game_config import UNIT_STATS, UnitType

_COORD_PATTERN = re.compile(r"\((\d+),\s*(\d+)\)")


def build_game_digest(
    replay_json_path: str | Path,
    *,
    player_id: int,
    call_log_dir: str | Path | None = None,
    sample_interval: int = 10,
    max_invalid_examples: int = 5,
    player_label: str | None = None,
    opponent_label: str | None = None,
    include_seed: bool = True,
    student_view_coordinates: bool = False,
) -> str:
    """Build a compact, deterministic, perspective-specific game digest.

    With ``student_view_coordinates=True``, event coordinates from the replay
    (world frame) are rewritten into the digest player's own view frame when
    the game was played with player-relative coordinates — so the digest
    matches what the student actually saw in its call logs.
    """
    replay = json.loads(Path(replay_json_path).read_text(encoding="utf-8"))
    ticks = list(replay.get("ticks", []))
    if not ticks:
        raise ValueError(f"replay has no ticks: {replay_json_path}")

    player_id = int(player_id)
    opponent_id = 2 if player_id == 1 else 1
    meta = replay.get("meta", {})
    final_tick = ticks[-1]
    winner = final_tick.get("winner")

    transform_msg = None
    if (
        student_view_coordinates
        and player_id == 2
        and meta.get("player_relative_coordinates")
    ):
        from textcraft.engine.coordinate_frame import Rot180Frame

        map_data = replay.get("map", {})
        frame = Rot180Frame(int(map_data["width"]), int(map_data["height"]))

        def transform_msg(message: str) -> str:
            return _COORD_PATTERN.sub(
                lambda m: str(frame.to_view((int(m.group(1)), int(m.group(2))))),
                message,
            )

    header = [
        "## Header",
        f"- map: {replay.get('map', {}).get('name', '(unknown)')}",
        f"- player_side: P{player_id}",
        f"- player_model: {player_label or _player_name(replay, player_id)}",
        f"- opponent_model: {opponent_label or _player_name(replay, opponent_id)}",
        f"- result: {_result_for_player(winner, player_id)}",
        f"- winner: {winner}",
        f"- ending_tick: {final_tick.get('tick')}",
    ]
    if include_seed:
        header.append(f"- seed: {meta.get('seed', '(unknown)')}")
    if transform_msg is not None:
        header.append("- coordinates: student view frame")

    parts = [
        "# TextCraft Game Digest",
        "",
        "This digest is built from the full replay and may include ground-truth "
        "information the player could not see during the game.",
        "",
        *header,
        "",
        "## Curves",
        _render_curves(ticks, sample_interval=sample_interval),
        "",
        "## Key Events",
        _render_key_events(ticks, transform_msg=transform_msg),
        "",
        "## Scratchpad History",
        _render_scratchpad_history(call_log_dir, ticks=ticks, player_id=player_id),
        "",
        "## Final State",
        _render_final_state(final_tick),
        "",
        "## Invalid Order Summary",
        _render_invalid_orders(call_log_dir, max_examples=max_invalid_examples),
    ]
    return "\n".join(parts).rstrip() + "\n"


def _player_name(replay: dict[str, Any], player_id: int) -> str:
    names = replay.get("player_names", {})
    meta = replay.get("meta", {})
    return str(
        names.get(str(player_id))
        or names.get(player_id)
        or meta.get(f"model_player{player_id}")
        or f"P{player_id}"
    )


def _result_for_player(winner: Any, player_id: int) -> str:
    if winner is None:
        return "draw"
    return "won" if int(winner) == player_id else "lost"


def _render_curves(ticks: list[dict[str, Any]], *, sample_interval: int) -> str:
    interval = max(1, sample_interval)
    sampled = [
        tick
        for index, tick in enumerate(ticks)
        if index % interval == 0 or index == len(ticks) - 1
    ]
    lines = [
        "tick | p1_res | p1_income | p1_workers | p1_army | p2_res | p2_income | p2_workers | p2_army",
        "--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---:",
    ]
    for tick in sampled:
        p1 = _player(tick, 1)
        p2 = _player(tick, 2)
        lines.append(
            " | ".join(
                [
                    str(tick.get("tick")),
                    str(p1.get("resources", 0)),
                    str(p1.get("income", 0)),
                    str(_worker_count(p1)),
                    str(_army_value(p1)),
                    str(p2.get("resources", 0)),
                    str(p2.get("income", 0)),
                    str(_worker_count(p2)),
                    str(_army_value(p2)),
                ]
            )
        )
    return "\n".join(lines)


def _render_key_events(
    ticks: list[dict[str, Any]],
    *,
    transform_msg: Callable[[str], str] | None = None,
) -> str:
    events: list[str] = []
    seen_structs: set[str] = set()
    seen_upgrades: dict[int, set[str]] = {1: set(), 2: set()}
    first_blood: int | None = None

    for tick in ticks:
        tick_no = tick.get("tick")
        for action in tick.get("actions", []):
            if action.get("type") == "death":
                owner = action.get("owner")
                entity = action.get("entity", "unit")
                events.append(
                    f"- T{tick_no}: {entity} died owner={owner} id={action.get('entity_id')}"
                )
                if first_blood is None:
                    first_blood = int(tick_no)
        for pid in (1, 2):
            player = _player(tick, pid)
            for alert in player.get("alerts", []):
                atype = alert.get("type")
                if atype in {
                    "enemy_spotted",
                    "enemy_structure_spotted",
                    "units_under_attack",
                    "structure_under_attack",
                    "resource_depleted",
                    "orbital_strike_detected",
                    "orbital_strike_impact",
                    "orbital_strike_cancelled",
                }:
                    msg = str(alert.get("msg"))
                    if transform_msg is not None:
                        msg = transform_msg(msg)
                    events.append(f"- T{tick_no}: P{pid} alert {atype}: {msg}")
            for struct in player.get("structures", []):
                sid = struct.get("id")
                stype = struct.get("type")
                if sid and sid not in seen_structs:
                    status = (
                        "started"
                        if struct.get("build_progress") is not None
                        else "present/complete"
                    )
                    events.append(f"- T{tick_no}: P{pid} {stype} {status} id={sid}")
                    seen_structs.add(sid)
            upgrades = set(player.get("upgrades", []))
            for upgrade in sorted(upgrades - seen_upgrades[pid]):
                events.append(f"- T{tick_no}: P{pid} completed upgrade {upgrade}")
            seen_upgrades[pid] = upgrades

    if first_blood is not None:
        events.insert(0, f"- T{first_blood}: first blood")
    return "\n".join(events[:160]) if events else "(none detected)"


def _render_scratchpad_history(
    call_log_dir: str | Path | None,
    *,
    ticks: list[dict[str, Any]],
    player_id: int,
) -> str:
    rows = []
    last_after: str | None = None
    if call_log_dir is not None:
        for data in _iter_call_logs(call_log_dir):
            if not data.get("scratchpad_enabled"):
                continue
            after = data.get("scratchpad_after")
            if after is None or after == last_after:
                continue
            last_after = after
            tick = data.get("scratchpad_tick")
            updated = data.get("scratchpad_updated")
            marker = "updated" if updated else "shown"
            rows.append(f"- T{tick} {marker}: {str(after).replace(chr(10), ' ')}")
    if not rows:
        for tick in ticks:
            event = tick.get(f"p{player_id}_scratchpad")
            if not isinstance(event, dict) or not event.get("enabled"):
                continue
            after = event.get("after")
            if after is None or after == last_after:
                continue
            last_after = after
            marker = "updated" if event.get("updated") else "shown"
            rows.append(
                f"- T{event.get('tick')} {marker}: {str(after).replace(chr(10), ' ')}"
            )
    return "\n".join(rows) if rows else "(empty or unchanged)"


def _render_final_state(tick: dict[str, Any]) -> str:
    lines = []
    for pid in (1, 2):
        player = _player(tick, pid)
        units = player.get("units", [])
        structures = player.get("structures", [])
        lines.append(
            f"- P{pid}: resources={player.get('resources', 0)}, "
            f"income={player.get('income', 0)}, workers={_worker_count(player)}, "
            f"army_value={_army_value(player)}, units={len(units)}, "
            f"structures={len(structures)}, upgrades={sorted(player.get('upgrades', []))}"
        )
    return "\n".join(lines)


def _render_invalid_orders(
    call_log_dir: str | Path | None,
    *,
    max_examples: int,
) -> str:
    if call_log_dir is None:
        return "count=unknown; examples unavailable"
    examples: list[str] = []
    count = 0
    for data in _iter_call_logs(call_log_dir):
        for message in data.get("messages", []):
            content = message.get("content", "")
            for line in content.splitlines():
                stripped = line.strip()
                if not stripped.startswith("- ORDER_FAILED:"):
                    continue
                count += 1
                if len(examples) < max_examples:
                    examples.append(stripped.removeprefix("- ORDER_FAILED:").strip())
    lines = [f"count={count}"]
    lines.extend(f"- {example}" for example in examples)
    return "\n".join(lines)


def _player(tick: dict[str, Any], player_id: int) -> dict[str, Any]:
    for player in tick.get("players", []):
        if int(player.get("id", -1)) == player_id:
            return player
    return {}


def _worker_count(player: dict[str, Any]) -> int:
    return sum(1 for unit in player.get("units", []) if unit.get("type") == "worker")


def _army_value(player: dict[str, Any]) -> int:
    total = 0
    for unit in player.get("units", []):
        unit_type = unit.get("type")
        if unit_type == "worker":
            continue
        try:
            total += UNIT_STATS[UnitType(unit_type)].cost
        except Exception:
            continue
    return total


def _iter_call_logs(call_log_dir: str | Path) -> Iterable[dict[str, Any]]:
    path = Path(call_log_dir)
    if not path.exists():
        return
    for file_path in sorted(path.glob("call_*.json")):
        try:
            yield json.loads(file_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
