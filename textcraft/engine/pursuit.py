"""Attack-order knowledge: only observations can update or end a target track."""

from __future__ import annotations

from textcraft.config.game_config import AlertType
from textcraft.engine.entities import Alert, AttackOrder, GameState, Player, Structure, Unit
from textcraft.engine.vision import compute_visible_cells, last_known_entity_position


def refresh_target(
    unit: Unit, player: Player, state: GameState, visible: set[tuple[int, int]],
) -> Unit | Structure | None:
    """Return a currently visible living target, otherwise retain only last sighting.

    An absent target and a living target in fog must take the same search path.
    The fallback supports older serialized orders without a saved sighting.
    """
    order = unit.current_order
    if not isinstance(order, AttackOrder):
        return None
    target = state.get_unit(order.target_id) or state.get_structure(order.target_id)
    if target is not None and tuple(target.position) in visible:
        if target.is_dead:
            unit.current_order = None
            return None
        order.last_seen_position = tuple(target.position)
        order.searching = False
        return target
    if order.last_seen_position is None:
        order.last_seen_position = last_known_entity_position(player, order.target_id)
    order.searching = True
    return None


def refresh_tracks(state: GameState) -> None:
    """Remember sightings before movement, and refresh statuses after the tick."""
    for player in state.players:
        visible = compute_visible_cells(player, state.map, state)
        for unit in player.units:
            if not unit.is_dead and isinstance(unit.current_order, AttackOrder):
                refresh_target(unit, player, state, visible)


def end_search(unit: Unit, player: Player) -> None:
    """Clear the order and emit exactly one lost-contact alert, not a death claim."""
    order = unit.current_order
    if not isinstance(order, AttackOrder):
        return
    position = order.last_seen_position
    detail = (f"target not found near last-seen position {position}"
              if position is not None else "no last-seen position is available")
    player.alerts.append(Alert(
        alert_type=AlertType.ATTACK_TARGET_LOST,
        message=f"Unit {unit.id} ended pursuit of {order.target_id}: {detail}.",
        position=position,
    ))
    unit.current_order = None


def clear_observed_deaths(state: GameState) -> None:
    """Use the same visibility as death alerts, before dead entities are removed."""
    dead = {entity.id: entity for player in state.players
            for entity in [*player.units, *player.structures] if entity.is_dead}
    if not dead:
        return
    for player in state.players:
        visible = compute_visible_cells(player, state.map, state, include_dead_sources=True)
        for unit in player.units:
            order = unit.current_order
            if isinstance(order, AttackOrder):
                target = dead.get(order.target_id)
                if target is not None and tuple(target.position) in visible:
                    unit.current_order = None
