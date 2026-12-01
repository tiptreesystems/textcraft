"""Combat resolution: target selection, damage calculation, simultaneous resolution."""

from __future__ import annotations

import random
from typing import Dict, List, Optional, Tuple

from textcraft.config.game_config import (
    DAMAGE_VARIANCE,
    HIGH_GROUND_DAMAGE_BONUS,
    ORBITAL_STRIKE_RADIUS,
    UNIT_STATS,
    UnitType,
    UpgradeType,
    AlertType,
    unit_matchup_damage_multiplier,
)
from textcraft.engine.entities import (
    Alert,
    AttackOrder,
    GameState,
    Structure,
    Unit,
)
from textcraft.engine.map import chebyshev_distance, is_high_ground, is_low_ground
from textcraft.engine.teams import is_same_team
from textcraft.engine.replay_events import record_attack


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _effective_damage(unit: Unit, upgrades: set) -> int:
    base = UNIT_STATS[unit.unit_type].damage
    if UpgradeType.ORDNANCE in upgrades:
        base = int(base * 1.15)
    return base


def _effective_range(unit: Unit) -> int:
    return UNIT_STATS[unit.unit_type].range


def _effective_min_range(unit: Unit) -> int:
    return UNIT_STATS[unit.unit_type].min_range


def _is_area_damage(unit: Unit) -> bool:
    return UNIT_STATS[unit.unit_type].is_area_damage


def _can_attack(unit: Unit) -> bool:
    return UNIT_STATS[unit.unit_type].can_attack


# ---------------------------------------------------------------------------
# Target selection
# ---------------------------------------------------------------------------

def _ordered_unit_target(
    unit: Unit, game_state: GameState
) -> Optional[Unit]:
    """Return the enemy unit targeted by an attack order, if any."""
    if not isinstance(unit.current_order, AttackOrder):
        return None
    target = game_state.get_unit(unit.current_order.target_id)
    if target is None or target.is_dead or is_same_team(game_state, unit.owner, target.owner):
        return None
    return target


def _ordered_structure_target(
    unit: Unit, game_state: GameState
) -> Optional[Structure]:
    """Return the enemy structure targeted by an attack order, if any."""
    if not isinstance(unit.current_order, AttackOrder):
        return None
    target = game_state.get_structure(unit.current_order.target_id)
    if target is None or target.is_dead or is_same_team(game_state, unit.owner, target.owner):
        return None
    return target


def _apply_structure_attack(
    unit: Unit,
    structure: Structure,
    upgrades: set,
    game_state: GameState,
    structure_damage_map: Dict[str, int],
    structure_attackers: Dict[str, List[int]],
    rng: random.Random,
) -> None:
    """Apply a single unit's attack against a structure."""
    base_dmg = _effective_damage(unit, upgrades)
    dmg = _roll_damage(base_dmg, rng)
    structure_damage_map[structure.id] = (
        structure_damage_map.get(structure.id, 0) + dmg
    )
    structure_attackers.setdefault(structure.id, []).append(unit.owner)
    record_attack(game_state, unit.position, structure.position)
    unit.attack_cooldown_remaining = UNIT_STATS[unit.unit_type].attack_cooldown


# ---------------------------------------------------------------------------
# Damage calculation
# ---------------------------------------------------------------------------

def _roll_damage(base: int, rng: random.Random) -> int:
    """Roll damage with ±25% uniform variance, integer-rounded."""
    if base <= 0:
        return 0
    low = base * (1.0 - DAMAGE_VARIANCE)
    high = base * (1.0 + DAMAGE_VARIANCE)
    return max(1, round(rng.uniform(low, high)))


def _high_ground_bonus(
    attacker: Unit, target_pos: Tuple[int, int], game_map
) -> float:
    """Return the high-ground damage multiplier (1.0 or 1.25)."""
    if is_high_ground(game_map, attacker.position[0], attacker.position[1]):
        if is_low_ground(game_map, target_pos[0], target_pos[1]):
            return 1.0 + HIGH_GROUND_DAMAGE_BONUS
    return 1.0


def _apply_matchup_damage(rolled_damage: int, attacker: Unit, target: Unit) -> int:
    """Apply unit-type matchup modifier to final rolled outgoing damage."""
    if rolled_damage <= 0:
        return 0
    mult = unit_matchup_damage_multiplier(attacker.unit_type, target.unit_type)
    return max(1, round(rolled_damage * mult))


# ---------------------------------------------------------------------------
# Resolve combat (simultaneous)
# ---------------------------------------------------------------------------

def resolve_combat(game_state: GameState, rng: random.Random) -> None:
    """
    Units with an attack order fire at their ordered target if in range.

    Damage is collected first, then applied all at once.
    Dead units are flagged (is_dead=True) but NOT removed — they still
    fire this tick (mutual kills are possible).
    """
    # Collect all living combat units (units that can fire)
    all_units: List[Unit] = []
    for player in game_state.players:
        living_attackers = [u for u in player.units if not u.is_dead and _can_attack(u)]
        all_units.extend(living_attackers)

    # Phase 1: Calculate all damage (before any removals)
    # damage_map: target_unit_id -> total damage
    damage_map: Dict[str, int] = {}
    # structure_damage_map: structure_id -> total damage
    structure_damage_map: Dict[str, int] = {}
    # One owner entry per unit that dealt damage. Random choice from these lists
    # gives each attacking unit equal kill-credit probability.
    unit_attackers: Dict[str, List[int]] = {}
    structure_attackers: Dict[str, List[int]] = {}
    player_upgrades = {p.id: p.upgrades for p in game_state.players}

    for unit in all_units:
        # One-action-per-tick rule: units that moved via a non-attack order (or
        # performed harvest/repair) cannot attack this tick. Attack-order pursuit
        # movement is exempt and may attack if in range after moving.
        if unit.id in game_state.acted_unit_ids:
            continue
        # Attack cooldown rule: units can only attack when cooldown is 0.
        if unit.attack_cooldown_remaining > 0:
            continue

        if not isinstance(unit.current_order, AttackOrder):
            continue

        upgrades = player_upgrades[unit.owner]
        max_range = _effective_range(unit)
        min_range = _effective_min_range(unit)

        ordered_struct = _ordered_structure_target(unit, game_state)
        target = _ordered_unit_target(unit, game_state)

        if ordered_struct is not None:
            target_pos = tuple(ordered_struct.position)
        elif target is not None:
            target_pos = tuple(target.position)
        else:
            continue

        dist = chebyshev_distance(unit.position, target_pos)
        if not (min_range <= dist <= max_range):
            continue

        base_dmg = _effective_damage(unit, upgrades)

        if _is_area_damage(unit):
            hg_mult = _high_ground_bonus(unit, target_pos, game_state.map)
            rolled = _roll_damage(int(base_dmg * hg_mult), rng)
            rolled_struct = _roll_damage(base_dmg, rng)
            _apply_area_damage(
                unit,
                target_pos,
                rolled,
                rolled_struct,
                game_state,
                damage_map,
                structure_damage_map,
                unit_attackers,
                structure_attackers,
            )
            unit.attack_cooldown_remaining = UNIT_STATS[unit.unit_type].attack_cooldown
            game_state.fired_unit_ids.add(unit.id)
            continue

        if ordered_struct is not None:
            _apply_structure_attack(
                unit,
                ordered_struct,
                upgrades,
                game_state,
                structure_damage_map,
                structure_attackers,
                rng,
            )
            game_state.fired_unit_ids.add(unit.id)
            continue

        hg_mult = _high_ground_bonus(unit, target.position, game_state.map)
        rolled = _roll_damage(int(base_dmg * hg_mult), rng)
        dmg = _apply_matchup_damage(rolled, unit, target)

        damage_map[target.id] = damage_map.get(target.id, 0) + dmg
        unit_attackers.setdefault(target.id, []).append(unit.owner)
        record_attack(game_state, unit.position, target.position)
        unit.attack_cooldown_remaining = UNIT_STATS[unit.unit_type].attack_cooldown
        game_state.fired_unit_ids.add(unit.id)

    # Phase 2: Apply all damage simultaneously
    for player in game_state.players:
        for unit in player.units:
            if unit.id in damage_map:
                unit.hp -= damage_map[unit.id]
                if unit.hp <= 0:
                    unit.is_dead = True
                    attackers = unit_attackers.get(unit.id, [])
                    if attackers:
                        game_state.kill_attributions[unit.id] = rng.choice(attackers)

        for structure in player.structures:
            if structure.id in structure_damage_map:
                structure.hp -= structure_damage_map[structure.id]
                if structure.hp <= 0:
                    structure.is_dead = True
                    attackers = structure_attackers.get(structure.id, [])
                    if attackers:
                        game_state.kill_attributions[structure.id] = rng.choice(attackers)

    # Phase 3: Generate alerts
    _generate_combat_alerts(game_state, damage_map, structure_damage_map)


def _apply_area_damage(
    attacker: Unit,
    center: Tuple[int, int],
    rolled_unit_dmg: int,
    rolled_structure_dmg: int,
    game_state: GameState,
    damage_map: Dict[str, int],
    structure_damage_map: Dict[str, int],
    unit_attackers: Dict[str, List[int]],
    structure_attackers: Dict[str, List[int]],
) -> None:
    """Apply tank area damage to all units and structures in a 3×3 area."""
    cx, cy = center
    for player in game_state.players:
        if is_same_team(game_state, player.id, attacker.owner):
            continue
        for unit in player.units:
            if unit.is_dead:
                continue
            if (
                abs(unit.position[0] - cx) <= ORBITAL_STRIKE_RADIUS
                and abs(unit.position[1] - cy) <= ORBITAL_STRIKE_RADIUS
            ):
                dmg = _apply_matchup_damage(rolled_unit_dmg, attacker, unit)
                damage_map[unit.id] = damage_map.get(unit.id, 0) + dmg
                unit_attackers.setdefault(unit.id, []).append(attacker.owner)
                record_attack(game_state, attacker.position, unit.position)

        for struct in player.structures:
            if struct.is_dead:
                continue
            if (
                abs(struct.position[0] - cx) <= ORBITAL_STRIKE_RADIUS
                and abs(struct.position[1] - cy) <= ORBITAL_STRIKE_RADIUS
            ):
                structure_damage_map[struct.id] = (
                    structure_damage_map.get(struct.id, 0) + rolled_structure_dmg
                )
                structure_attackers.setdefault(struct.id, []).append(attacker.owner)
                record_attack(game_state, attacker.position, struct.position)


def _generate_combat_alerts(
    game_state: GameState,
    damage_map: Dict[str, int],
    structure_damage_map: Dict[str, int],
) -> None:
    """Add combat-related alerts to each player."""
    for player in game_state.players:
        damaged_units = [
            u for u in player.units if u.id in damage_map
        ]
        if damaged_units:
            positions = {u.position for u in damaged_units}
            for pos in positions:
                player.alerts.append(Alert(
                    alert_type=AlertType.UNITS_UNDER_ATTACK,
                    message=f"Units under attack near {pos}",
                    position=pos,
                ))

        damaged_structs = [
            s for s in player.structures if s.id in structure_damage_map
        ]
        if damaged_structs:
            for s in damaged_structs:
                player.alerts.append(Alert(
                    alert_type=AlertType.STRUCTURE_UNDER_ATTACK,
                    message=f"{s.structure_type.value} under attack at {s.position}",
                    position=s.position,
                ))

def generate_death_alerts(game_state: GameState) -> None:
    """Emit owner losses and vision-gated non-owner death events before cleanup."""
    from textcraft.engine.vision import compute_visible_cells

    visible_by_player = {
        player.id: compute_visible_cells(
            player,
            game_state.map,
            game_state,
            include_dead_sources=True,
        )
        for player in game_state.players
    }

    for victim in game_state.players:
        for unit in victim.units:
            if not unit.is_dead:
                continue
            killer = game_state.kill_attributions.get(unit.id)
            detail = f"{unit.unit_type.value} {unit.id} at {unit.position}"
            message = (
                f"P{killer} killed {detail}."
                if killer is not None
                else f"{detail}."
            )
            victim.alerts.append(
                Alert(
                    alert_type=AlertType.UNIT_LOST,
                    message=message,
                    position=unit.position,
                    source_player_id=killer,
                    target_player_id=victim.id,
                )
            )
            for observer in game_state.players:
                if observer.id == victim.id:
                    continue
                if tuple(unit.position) not in visible_by_player[observer.id]:
                    continue
                observer.alerts.append(
                    Alert(
                        alert_type=AlertType.UNIT_LOST,
                        message=message,
                        position=unit.position,
                        source_player_id=killer,
                        target_player_id=victim.id,
                    )
                )
        for structure in victim.structures:
            if not structure.is_dead:
                continue
            killer = game_state.kill_attributions.get(structure.id)
            detail = (
                f"{structure.structure_type.value} "
                f"{structure.id} at {structure.position}"
            )
            message = (
                f"P{killer} destroyed {detail}."
                if killer is not None
                else f"{detail}."
            )
            victim.alerts.append(
                Alert(
                    alert_type=AlertType.STRUCTURE_DESTROYED,
                    message=message,
                    position=structure.position,
                    source_player_id=killer,
                    target_player_id=victim.id,
                )
            )
            for observer in game_state.players:
                if observer.id == victim.id:
                    continue
                if tuple(structure.position) not in visible_by_player[observer.id]:
                    continue
                observer.alerts.append(
                    Alert(
                        alert_type=AlertType.STRUCTURE_DESTROYED,
                        message=message,
                        position=structure.position,
                        source_player_id=killer,
                        target_player_id=victim.id,
                    )
                )


def generate_enemy_destroyed_alerts(game_state: GameState) -> None:
    """Backward-compatible alias for the generalized death-alert generator."""
    generate_death_alerts(game_state)
