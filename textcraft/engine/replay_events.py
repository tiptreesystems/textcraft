"""Per-tick movement/attack events for HTML replay visualization."""

from __future__ import annotations

from typing import Optional, Tuple

from textcraft.engine.entities import GameState


def clear_replay_events(state: GameState) -> None:
    state.replay_events.clear()


def record_move(
    state: GameState,
    unit_id: str,
    from_pos: Tuple[int, int],
    to_pos: Tuple[int, int],
) -> None:
    if from_pos == to_pos:
        return
    state.replay_events.append(
        {
            "type": "move",
            "unit_id": unit_id,
            "from": [from_pos[0], from_pos[1]],
            "to": [to_pos[0], to_pos[1]],
        }
    )


def record_attack(
    state: GameState,
    from_pos: Tuple[int, int],
    to_pos: Tuple[int, int],
) -> None:
    state.replay_events.append(
        {
            "type": "attack",
            "from": [from_pos[0], from_pos[1]],
            "to": [to_pos[0], to_pos[1]],
        }
    )


def record_death(
    state: GameState,
    entity_id: str,
    pos: Tuple[int, int],
    entity_kind: str = "unit",
    owner: Optional[int] = None,
) -> None:
    """Record where an entity was removed (post-movement/combat, pre-cleanup)."""
    event: dict = {
        "type": "death",
        "entity_id": entity_id,
        "entity": entity_kind,
        "pos": [pos[0], pos[1]],
    }
    if owner is not None:
        event["owner"] = owner
    state.replay_events.append(event)
