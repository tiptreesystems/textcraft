"""HTML/JSON replay export for tournament games."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from textcraft.tournament.pairs import canonical_pair


def save_replay_json(
    replay_data: Dict[str, Any],
    directory: str | Path,
) -> Path:
    """Write the JSON half of a replay and return its path."""

    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "replay.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(replay_data, f, separators=(",", ":"))
    return json_path


def save_replay_html(
    replay_data: Dict[str, Any],
    directory: str | Path,
) -> Path:
    """Write the HTML half of a replay and return its path."""

    from textcraft.replay import generate_html

    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "replay.html"
    generate_html(replay_data, str(html_path))
    return html_path


def _safe_name(model: str) -> str:
    return model.replace("/", "__").replace(":", "_")


def game_replay_dir(
    replay_root: str | Path,
    model_a: str,
    model_b: str,
    map_name: str,
    swapped: bool,
    rep_index: int,
    round_number: int | None = None,
    preserve_pair_order: bool = False,
) -> Path:
    """
    Stable replay path across tournament runs (same pair/map/side/rep → same folder).

    Round-robin example:
    data/replays/random__vs__vertex_ai__claude-sonnet-4-6/simple_2p/noswap/rep_00/

    Swiss example:
    data/replays/round_02_random__vs__vertex_ai__claude-sonnet-4-6/simple_2p/noswap/rep_00/
    """
    if preserve_pair_order:
        slot_a, slot_b = model_a, model_b
    else:
        slot_a, slot_b = canonical_pair(model_a, model_b)
    side = "swap" if swapped else "noswap"
    pair_folder = f"{_safe_name(slot_a)}__vs__{_safe_name(slot_b)}"
    if round_number is not None:
        if (
            isinstance(round_number, bool)
            or not isinstance(round_number, int)
            or round_number < 1
        ):
            raise ValueError("round_number must be a positive integer")
        pair_folder = f"round_{round_number:02d}_{pair_folder}"
    sub = f"{pair_folder}/{map_name}/{side}/rep_{rep_index:02d}"
    return Path(replay_root) / sub
