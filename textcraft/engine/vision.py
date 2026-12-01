"""Fog of war: vision computation, high ground blocking, memory."""

from __future__ import annotations

from typing import List, Optional, Set, Tuple

from textcraft.config.game_config import (
    EXPANSION_THREAT_RADIUS,
    UNIT_STATS,
    AlertType,
    StructureType,
    UpgradeType,
)
from textcraft.engine.entities import (
    Alert,
    EntitySnapshot,
    GameMap,
    GameState,
    MemoryEntry,
    Player,
)
from textcraft.engine.teams import is_enemy, is_same_team
from textcraft.engine.map import (
    adjacent_to_ramp,
    chebyshev_distance,
    in_bounds,
    is_high_ground,
    is_low_ground,
)


def _effective_vision(unit_type, upgrades: set) -> int:
    base = UNIT_STATS[unit_type].vision
    if UpgradeType.OPTICS in upgrades:
        base += 2
    return base


def compute_visible_cells(
    player: Player,
    game_map: GameMap,
    game_state: GameState | None = None,
    *,
    include_dead_sources: bool = False,
) -> Set[Tuple[int, int]]:
    """
    Compute all cells visible to a player this tick.

    In team games, allied players' units and structures also provide vision
    when that team's ``shared_ally_observations`` flag is enabled (default).
    """
    visible: Set[Tuple[int, int]] = set()
    vision_players: List[Player] = [player]
    if game_state is not None and game_state.team_shares_ally_observations(
        player.team_id
    ):
        for ally in game_state.players:
            if ally.id != player.id and is_same_team(game_state, ally.id, player.id):
                vision_players.append(ally)

    for vision_player in vision_players:
        # Vision from units
        for unit in vision_player.units:
            if unit.is_dead and not include_dead_sources:
                continue
            radius = _effective_vision(unit.unit_type, vision_player.upgrades)
            _add_visible_from(
                game_map, unit.position, radius, visible,
                observer_on_low=is_low_ground(game_map, unit.position[0], unit.position[1]),
                observer_adj_ramp=adjacent_to_ramp(game_map, unit.position[0], unit.position[1]),
            )

        # Vision from structures
        for struct in vision_player.structures:
            if struct.is_dead and not include_dead_sources:
                continue
            from textcraft.config.game_config import STRUCTURE_STATS
            radius = STRUCTURE_STATS[struct.structure_type].vision
            if UpgradeType.OPTICS in vision_player.upgrades:
                radius += 2
            _add_visible_from(
                game_map, struct.position, radius, visible,
                observer_on_low=is_low_ground(game_map, struct.position[0], struct.position[1]),
                observer_adj_ramp=adjacent_to_ramp(game_map, struct.position[0], struct.position[1]),
            )

    return visible


def _add_visible_from(
    game_map: GameMap,
    origin: Tuple[int, int],
    radius: int,
    visible: Set[Tuple[int, int]],
    observer_on_low: bool,
    observer_adj_ramp: bool,
) -> None:
    """Add all cells visible from *origin* within *radius*."""
    ox, oy = origin
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            tx, ty = ox + dx, oy + dy
            if not in_bounds(game_map, tx, ty):
                continue
            if chebyshev_distance(origin, (tx, ty)) > radius:
                continue

            # High ground blocking
            if observer_on_low and not observer_adj_ramp:
                if is_high_ground(game_map, tx, ty):
                    continue  # Can't see high ground from low ground

            visible.add((tx, ty))


def last_known_entity_position(
    player: Player, entity_id: str
) -> Optional[Tuple[int, int]]:
    """Return the most recently observed position for an entity from fog-of-war memory."""
    best_tick = -1
    best_pos: Optional[Tuple[int, int]] = None
    for entry in player.memory.values():
        for snap in entry.contents:
            if snap.id != entity_id:
                continue
            if entry.tick_observed >= best_tick:
                best_tick = entry.tick_observed
                best_pos = tuple(snap.position)
    return best_pos


def update_memory(
    player: Player, game_state: GameState, visible: Set[Tuple[int, int]]
) -> None:
    """
    Update the player's memory with what they can currently see.

    - Visible cells get updated with current entity snapshots.
    - Non-visible cells retain their previous memory entry (stale data).
    - All visible cells are added to player.explored.
    - Enemy units/structures are always eligible for memory.
    - Ally units/structures are remembered only when the team does **not**
      share ally observations (private vision); with shared vision they appear
      live under ALLY sections instead.
    """
    tick = game_state.tick
    share_ally = game_state.team_shares_ally_observations(player.team_id)

    # Track explored cells
    for cell in visible:
        player.explored.add(f"{cell[0]},{cell[1]}")

    # Build a set of visible cell contents
    for cell in visible:
        key = f"{cell[0]},{cell[1]}"
        contents = []

        for other_player in game_state.players:
            if other_player.id == player.id:
                continue
            ally = is_same_team(game_state, player.id, other_player.id)
            if ally and share_ally:
                # Shared vision: allies stay in ALLY sections, never memory.
                continue
            if not ally and not is_enemy(game_state, player.id, other_player.id):
                continue
            for unit in other_player.units:
                if unit.is_dead:
                    continue
                if unit.position == cell:
                    contents.append(EntitySnapshot(
                        entity_type="unit",
                        id=unit.id,
                        owner=unit.owner,
                        position=unit.position,
                        unit_type=unit.unit_type,
                        hp=unit.hp,
                        max_hp=unit.max_hp,
                    ))
            for struct in other_player.structures:
                if struct.is_dead:
                    continue
                if struct.position == cell:
                    contents.append(EntitySnapshot(
                        entity_type="structure",
                        id=struct.id,
                        owner=struct.owner,
                        position=struct.position,
                        structure_type=struct.structure_type,
                        hp=struct.hp,
                        max_hp=struct.max_hp,
                    ))

        node = game_state.get_resource_node(cell)
        if node is not None:
            contents.append(EntitySnapshot(
                entity_type="resource",
                id=node.id,
                owner=0,
                position=node.position,
                reserve=node.reserve,
                max_reserve=node.max_reserve,
            ))

        # Store memory for enemy/ally (private) entities and/or resource nodes
        if contents:
            player.memory[key] = MemoryEntry(
                tick_observed=tick,
                contents=contents,
            )
        else:
            # Clear memory for this cell if we can see it's empty
            player.memory.pop(key, None)


def generate_vision_alerts(
    player: Player, game_state: GameState, visible: Set[Tuple[int, int]]
) -> None:
    """
    Generate alerts for newly spotted enemies and expansion threats.

    - ENEMY_SPOTTED: enemy units visible now whose IDs were not visible last tick.
    - ENEMY_STRUCTURE_SPOTTED: same for structures.
    - EXPANSION_UNDER_THREAT: enemy units within EXPANSION_THREAT_RADIUS of a living extractor.
    """
    current_enemy_unit_ids: Set[str] = set()
    current_enemy_struct_ids: Set[str] = set()

    # Collect currently visible enemy entities
    for other_player in game_state.players:
        if not is_enemy(game_state, player.id, other_player.id):
            continue
        for unit in other_player.units:
            if unit.is_dead:
                continue
            if unit.position in visible:
                current_enemy_unit_ids.add(unit.id)
        for struct in other_player.structures:
            if struct.is_dead:
                continue
            if struct.position in visible:
                current_enemy_struct_ids.add(struct.id)

    # ENEMY_SPOTTED: newly visible enemy units
    new_enemy_ids = current_enemy_unit_ids - player.visible_enemy_ids
    for other_player in game_state.players:
        if not is_enemy(game_state, player.id, other_player.id):
            continue
        for unit in other_player.units:
            if unit.id in new_enemy_ids:
                player.alerts.append(Alert(
                    alert_type=AlertType.ENEMY_SPOTTED,
                    message=f"Enemy {unit.unit_type.value} spotted at {unit.position}",
                    position=unit.position,
                ))

    # ENEMY_STRUCTURE_SPOTTED: newly visible enemy structures
    new_struct_ids = current_enemy_struct_ids - player.visible_enemy_struct_ids
    for other_player in game_state.players:
        if not is_enemy(game_state, player.id, other_player.id):
            continue
        for struct in other_player.structures:
            if struct.id in new_struct_ids:
                player.alerts.append(Alert(
                    alert_type=AlertType.ENEMY_STRUCTURE_SPOTTED,
                    message=f"Enemy {struct.structure_type.value} spotted at {struct.position}",
                    position=struct.position,
                ))

    # EXPANSION_UNDER_THREAT: enemy units near our extractors
    extractors = [
        s for s in player.structures
        if not s.is_dead
        and s.structure_type == StructureType.EXTRACTOR
        and s.is_complete
    ]
    threatened_extractors: Set[str] = set()
    for other_player in game_state.players:
        if not is_enemy(game_state, player.id, other_player.id):
            continue
        for unit in other_player.units:
            if unit.is_dead or unit.position not in visible:
                continue
            for ext in extractors:
                if ext.id in threatened_extractors:
                    continue
                if chebyshev_distance(unit.position, ext.position) <= EXPANSION_THREAT_RADIUS:
                    threatened_extractors.add(ext.id)
                    player.alerts.append(Alert(
                        alert_type=AlertType.EXPANSION_UNDER_THREAT,
                        message=f"Expansion under threat at {ext.position}",
                        position=ext.position,
                    ))

    # Update tracked visible enemy sets for next tick
    player.visible_enemy_ids = current_enemy_unit_ids
    player.visible_enemy_struct_ids = current_enemy_struct_ids
