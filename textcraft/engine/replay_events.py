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
    # Preserve display metadata before cleanup, including entities created and
    # killed in the same tick (which never enter a live replay snapshot).
    for player in state.players:
        candidates = player.units if entity_kind == "unit" else player.structures
        entity = next((item for item in candidates if item.id == entity_id), None)
        if entity is None:
            continue
        snapshot = {
            "id": entity.id,
            "type": (entity.unit_type if entity_kind == "unit" else entity.structure_type).value,
            "pos": list(pos),
            "hp": 0,
            "max_hp": entity.max_hp,
        }
        if entity_kind == "unit":
            snapshot.update(carrying=entity.carrying, group=entity.group)
            if entity.current_order is not None:
                snapshot["order"] = entity.current_order.model_dump(mode="json", exclude={"path"})
        else:
            snapshot.update(
                build_progress=entity.build_progress,
                rally_point=list(entity.rally_point) if entity.rally_point else None,
                cooldown=entity.cooldown,
                production_queue=[{
                    "type": (item.unit_type or item.upgrade).value,
                    "ticks_remaining": item.ticks_remaining,
                } for item in entity.production_queue if item.unit_type or item.upgrade],
            )
            node = state.get_resource_node(entity.position)
            if entity.structure_type.value == "extractor" and node is not None:
                snapshot.update(node_reserve=node.reserve, node_max_reserve=node.max_reserve)
        event["snapshot"] = snapshot
        event.setdefault("owner", player.id)
        break
    state.replay_events.append(event)
