"""Production: unit training, structure construction, upgrade research."""

from __future__ import annotations

from typing import List, Optional

from textcraft.config.game_config import (
    PLATING_HP_MULTIPLIER,
    UNIT_STATS,
    AlertType,
    STRUCTURE_STATS,
    StructureType,
    UpgradeType,
)
from textcraft.engine.map import a_star, chebyshev_distance
from textcraft.engine.movement import (
    placement_position,
    spawn_axis_bias,
    structure_blocking_cells,
    unit_occupancy,
)
from textcraft.engine.entities import (
    Alert,
    BuildOrder,
    GameState,
    MoveOrder,
    Player,
    Structure,
    Unit,
)


def resolve_production(game_state: GameState) -> None:
    """Tick production/research queues and ability cooldowns before orders."""
    for player in game_state.players:
        if player.defeated:
            continue
        _tick_production_queues(player, game_state)
        _tick_weapons_lab_cooldown(player)


# ---------------------------------------------------------------------------
# Structure construction
# ---------------------------------------------------------------------------

def resolve_construction(game_state: GameState) -> None:
    """Progress existing builds after orders, before movement/foundation placement."""
    for player in game_state.players:
        if not player.defeated:
            _tick_structure_construction(player, game_state)


def _builders_for_structure(
    game_state: GameState, player: Player, structure: Structure
) -> List[Unit]:
    """Workers actively building *structure* (adjacent, not on its tile)."""
    builders: List[Unit] = []
    struct_pos = tuple(structure.position)
    for unit in player.units:
        if unit.is_dead:
            continue
        if not isinstance(unit.current_order, BuildOrder):
            continue
        if unit.current_order.structure_id != structure.id:
            continue
        worker_pos = tuple(unit.position)
        if worker_pos == struct_pos:
            continue
        if chebyshev_distance(worker_pos, struct_pos) > 1:
            continue
        builders.append(unit)
    return builders


def _construction_hp_gain(structure: Structure, num_workers: int) -> int:
    stats = STRUCTURE_STATS[structure.structure_type]
    if stats.build_time <= 0 or num_workers <= 0:
        return 0
    base = num_workers * (structure.max_hp // stats.build_time)
    remainder = structure.max_hp % stats.build_time
    if remainder:
        structure.construction_carry += num_workers * remainder
        base += structure.construction_carry // stats.build_time
        structure.construction_carry %= stats.build_time
    return max(0, base)


def _tick_structure_construction(player: Player, game_state: GameState) -> None:
    """Advance remaining work and HP independently of damage suffered."""
    for structure in list(player.structures):
        if structure.is_dead:
            continue
        if structure.is_complete:
            continue

        builders = _builders_for_structure(game_state, player, structure)
        if not builders:
            continue

        # Extra workers cannot add HP for work beyond the remaining build time.
        work = min(len(builders), max(0, structure.build_progress))
        gain = _construction_hp_gain(structure, work)
        if gain > 0:
            structure.hp = min(structure.max_hp, structure.hp + gain)

        if structure.build_progress is not None and structure.build_progress > 0:
            structure.build_progress = max(0, structure.build_progress - len(builders))

        if structure.hp <= 0:
            structure.is_dead = True
            _free_builders(player, structure.id)
            continue

        if structure.build_progress is not None and structure.build_progress <= 0:
            structure.hp = min(structure.max_hp, max(1, structure.hp))
            structure.build_progress = None
            structure.construction_carry = 0
            player.alerts.append(Alert(
                alert_type=AlertType.CONSTRUCTION_COMPLETE,
                message=f"{structure.structure_type.value} complete at {structure.position}",
                position=structure.position,
            ))
            _free_builders(player, structure.id, position=structure.position)


def _free_builders(player: Player, structure_id: str, *, position=None) -> None:
    """On completion free adjacent builders; travelling workers finish their trip."""
    for unit in player.units:
        if unit.is_dead:
            continue
        if isinstance(unit.current_order, BuildOrder):
            if unit.current_order.structure_id == structure_id:
                if position is None or chebyshev_distance(unit.position, position) == 1:
                    unit.current_order = None


# ---------------------------------------------------------------------------
# Production queues (units and upgrades)
# ---------------------------------------------------------------------------

def _tick_production_queues(player: Player, game_state: GameState) -> None:
    """Tick down the first item in each structure's production queue."""
    for structure in player.structures:
        if structure.is_dead or not structure.is_complete:
            continue
        if not structure.production_queue:
            continue

        item = structure.production_queue[0]
        item.ticks_remaining -= 1

        if item.ticks_remaining <= 0:
            structure.production_queue.pop(0)

            if item.unit_type is not None:
                _place_unit(player, structure, item.unit_type, game_state)
            elif item.upgrade is not None:
                player.upgrades.add(item.upgrade)
                if item.upgrade == UpgradeType.PLATING:
                    _plate_existing_units(player)
                player.alerts.append(Alert(
                    alert_type=AlertType.RESEARCH_COMPLETE,
                    message=f"{item.upgrade.value} research complete",
                ))


def _plate_existing_units(player: Player) -> None:
    """Plating also raises living units' max HP; current HP rises by the same amount."""
    for unit in player.units:
        if unit.is_dead:
            continue
        bonus = int(UNIT_STATS[unit.unit_type].hp * PLATING_HP_MULTIPLIER) - unit.max_hp
        if bonus > 0:
            unit.max_hp += bonus
            unit.hp += bonus


def _place_unit(
    player: Player,
    structure: Structure,
    unit_type,
    game_state: GameState,
) -> None:
    """Create a new unit at the structure, then move-order to rally point."""
    stats = UNIT_STATS[unit_type]

    # Apply plating upgrade to max HP
    max_hp = stats.hp
    if UpgradeType.PLATING in player.upgrades:
        max_hp = int(max_hp * PLATING_HP_MULTIPLIER)

    occupied = unit_occupancy(game_state)
    struct_blocked = structure_blocking_cells(game_state)

    struct_pos = tuple(structure.position)
    spawn_pos = struct_pos
    if structure.rally_point:
        from textcraft.engine.movement import (
            nearest_passable_in_rally_region,
            rally_placement_position,
            resolve_rally_point,
        )

        rally = resolve_rally_point(
            game_state.map, struct_pos, tuple(structure.rally_point)
        )
        spawn_pos = rally_placement_position(
            game_state.map, struct_pos, rally, occupied, struct_blocked
        )
    else:
        spawn_pos = placement_position(
            game_state.map,
            spawn_pos,
            occupied,
            struct_blocked,
            axis_bias=spawn_axis_bias(game_state.map, struct_pos),
        )

    unit = Unit(
        id=game_state.new_id(),
        owner=player.id,
        unit_type=unit_type,
        hp=max_hp,
        max_hp=max_hp,
        position=spawn_pos,
    )
    occupied.add(spawn_pos)

    # Walk toward rally if not already there
    if structure.rally_point:
        from textcraft.engine.movement import (
            nearest_passable_in_rally_region,
            resolve_rally_point,
        )

        rally = resolve_rally_point(
            game_state.map, struct_pos, tuple(structure.rally_point)
        )
        walk_target = nearest_passable_in_rally_region(
            game_state.map, struct_pos, rally
        )
        if chebyshev_distance(spawn_pos, walk_target) > 0:
            path = a_star(
                game_state.map,
                spawn_pos,
                walk_target,
                blocked=struct_blocked | occupied,
            )
            if path and len(path) > 1:
                unit.current_order = MoveOrder(target=walk_target, path=path[1:])

    player.units.append(unit)
    player.alerts.append(Alert(
        alert_type=AlertType.PRODUCTION_COMPLETE,
        message=f"{unit_type.value} produced at {structure.position}",
        position=structure.position,
    ))


# ---------------------------------------------------------------------------
# Weapons Lab cooldown
# ---------------------------------------------------------------------------

def _tick_weapons_lab_cooldown(player: Player) -> None:
    """Tick down Weapons Lab cooldowns."""
    for structure in player.structures:
        if structure.is_dead:
            continue
        if structure.structure_type == StructureType.WEAPONS_LAB:
            if structure.cooldown is not None and structure.cooldown > 0:
                structure.cooldown -= 1
                if structure.cooldown <= 0:
                    structure.cooldown = None
