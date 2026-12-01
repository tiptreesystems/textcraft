"""Combat resolution: target selection, damage calculation, simultaneous resolution."""

from __future__ import annotations

import random
from typing import Dict, List, Optional, Tuple

from textcraft.config.game_config import (
    DAMAGE_VARIANCE,
    ORDNANCE_DAMAGE_MULTIPLIER,
    HIGH_GROUND_DAMAGE_BONUS,
    LONG_RANGE_ATTACK_MIN_RANGE,
    UPHILL_DAMAGE_PENALTY,
    UNIT_SPLASH_RADIUS,
    STRUCTURE_STATS,
    UNIT_STATS,
    StructureType,
    UnitType,
    UpgradeType,
    AlertType,
    unit_matchup_damage_multiplier,
)
from textcraft.engine.entities import (
    Alert,
    AttackOrder,
    GameState,
    HoldOrder,
    Structure,
    Unit,
)
from textcraft.engine.map import (
    axis_bias_key,
    chebyshev_distance,
    is_high_ground,
    is_low_ground,
    spawn_axis_bias,
)
from textcraft.engine.teams import is_same_team
from textcraft.engine.replay_events import record_attack
from textcraft.engine.vision import compute_visible_cells


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _effective_damage(unit: Unit, upgrades: set) -> int:
    base = UNIT_STATS[unit.unit_type].damage
    if UpgradeType.ORDNANCE in upgrades:
        base = int(base * ORDNANCE_DAMAGE_MULTIPLIER)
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


def _may_auto_fire(unit: Unit) -> bool:
    """Idle or holding with fire allowed; a hidden-target search is not idle.

    Observed deaths and completed searches clear their order before idle fire.
    Move orders never fire, and only unit types with ``auto_fire`` qualify.
    """
    if not UNIT_STATS[unit.unit_type].auto_fire:
        return False
    order = unit.current_order
    if order is None:
        return True
    return isinstance(order, HoldOrder) and order.fire


def _auto_fire_target(
    unit: Unit, game_state: GameState, visible_cache: Dict[int, set]
) -> Optional[Unit]:
    """Enemy unit visible to the owner and within range: army before workers, then the
    nearest (Euclidean), then the lowest HP. Remaining ties break along ``spawn_axis_bias``
    anchored at the shooter, so mirrored situations pick mirrored targets (no seat bias)."""
    if unit.owner not in visible_cache:
        player = game_state.get_player(unit.owner)
        visible_cache[unit.owner] = compute_visible_cells(player, game_state.map, game_state)
    visible = visible_cache[unit.owner]
    lo, hi = _effective_min_range(unit), _effective_range(unit)
    ux, uy = unit.position
    tie = axis_bias_key(spawn_axis_bias(game_state.map, unit.position))
    candidates = [
        e for p in game_state.players
        if not is_same_team(game_state, unit.owner, p.id)
        for e in p.units
        if not e.is_dead and e.position in visible
        and lo <= chebyshev_distance(unit.position, e.position) <= hi
    ]
    return min(
        candidates,
        key=lambda e: (
            e.unit_type == UnitType.WORKER,
            (e.position[0] - ux) ** 2 + (e.position[1] - uy) ** 2,
            e.hp, *tie(e.position), e.owner, e.id,
        ),
        default=None,
    )


def _structure_damage(unit: Unit, rolled: int) -> int:
    """Apply the attacker's structure damage multiplier (tank siege) to rolled damage."""
    mult = UNIT_STATS[unit.unit_type].structure_damage_multiplier
    return rolled if mult == 1.0 else max(1, round(rolled * mult))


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
    dmg = _structure_damage(unit, _roll_damage(base_dmg, rng))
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


def _elevation_multiplier(
    attacker: Unit | Structure, target_pos: Tuple[int, int], game_map
) -> float:
    """Elevation damage multiplier vs enemy units (structures are unaffected).

    1.25 attacking from high ground down to low ground, 0.75 attacking from low
    ground up to high ground, 1.0 otherwise (same elevation, or ramps).
    """
    ax, ay = attacker.position
    tx, ty = target_pos
    if is_high_ground(game_map, ax, ay) and is_low_ground(game_map, tx, ty):
        return 1.0 + HIGH_GROUND_DAMAGE_BONUS
    if is_low_ground(game_map, ax, ay) and is_high_ground(game_map, tx, ty):
        return 1.0 - UPHILL_DAMAGE_PENALTY
    return 1.0


def _apply_matchup_damage(rolled_damage: int, attacker: Unit, target: Unit) -> int:
    """Apply the unit-type matchup modifier and the target's long-range damage reduction
    (enforcers vs marauders and tanks) to final rolled outgoing damage."""
    if rolled_damage <= 0:
        return 0
    mult = unit_matchup_damage_multiplier(attacker.unit_type, target.unit_type)
    reduction = UNIT_STATS[target.unit_type].long_range_damage_reduction
    if reduction and UNIT_STATS[attacker.unit_type].range >= LONG_RANGE_ATTACK_MIN_RANGE:
        mult *= 1.0 - reduction
    return max(1, round(rolled_damage * mult))


# ---------------------------------------------------------------------------
# Resolve combat (simultaneous)
# ---------------------------------------------------------------------------

def _collect_command_center_attacks(
    game_state: GameState,
    rng: random.Random,
    damage_map: Dict[str, int],
    unit_attackers: Dict[str, List[int]],
) -> None:
    """Select fresh targets after movement, before any combat damage is applied.

    Range is square/Chebyshev; nearest is Euclidean. Squared distances avoid
    square roots. HP, then position along ``spawn_axis_bias`` anchored at the CC (so
    mirrored seats pick mirrored targets), break ties independently of entity order.
    Owner/id are only a fallback for malformed states with co-located units.
    """
    stats = STRUCTURE_STATS[StructureType.COMMAND_CENTER]
    if stats.damage <= 0:
        return
    for player in game_state.players:
        centers = [
            s for s in player.structures
            if s.structure_type == StructureType.COMMAND_CENTER
            and not s.is_dead and s.is_complete
            and s.attack_cooldown_remaining == 0
        ]
        if not centers:
            continue
        visible = compute_visible_cells(player, game_state.map, game_state)
        enemies = [
            u for enemy in game_state.players
            if not is_same_team(game_state, player.id, enemy.id)
            for u in enemy.units if not u.is_dead and u.position in visible
        ]
        for center in centers:
            cx, cy = center.position
            tie = axis_bias_key(spawn_axis_bias(game_state.map, center.position))
            target = min(
                (u for u in enemies
                 if chebyshev_distance(center.position, u.position) <= stats.range),
                key=lambda u: (
                    (u.position[0] - cx) ** 2 + (u.position[1] - cy) ** 2,
                    u.hp, *tie(u.position), u.owner, u.id,
                ),
                default=None,
            )
            if target is None:
                continue
            # Structure weapons receive terrain/variance, but not unit upgrades
            # or unit-type matchup multipliers.
            base = int(stats.damage * _elevation_multiplier(center, target.position, game_state.map))
            damage_map[target.id] = damage_map.get(target.id, 0) + _roll_damage(base, rng)
            unit_attackers.setdefault(target.id, []).append(center.owner)
            record_attack(game_state, center.position, target.position)
            center.attack_cooldown_remaining = stats.attack_cooldown


def resolve_combat(game_state: GameState, rng: random.Random) -> None:
    """
    Units with an attack order fire at their ordered target if in range.
    Idle or holding units with ``auto_fire`` (not moving, no living ordered target, hold fire
    off) fire at a visible enemy unit already in range, without moving (``_auto_fire_target``).
    Completed Command Centers automatically fire at the nearest visible enemy unit.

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
    # One owner entry per attacker (unit or CC) that dealt damage. Random choice
    # gives each attacker equal kill-credit probability.
    unit_attackers: Dict[str, List[int]] = {}
    structure_attackers: Dict[str, List[int]] = {}
    player_upgrades = {p.id: p.upgrades for p in game_state.players}
    # Visibility per player, computed after movement and before any damage (auto-fire).
    visible_cache: Dict[int, set] = {}

    for unit in all_units:
        # One-action-per-tick rule: units that moved via a non-attack order (or
        # performed harvest/repair) cannot attack this tick. Attack-order pursuit
        # movement is exempt and may attack if in range after moving.
        if unit.id in game_state.acted_unit_ids:
            continue
        # Attack cooldown rule: units can only attack when cooldown is 0.
        if unit.attack_cooldown_remaining > 0:
            continue

        upgrades = player_upgrades[unit.owner]
        max_range = _effective_range(unit)
        min_range = _effective_min_range(unit)

        ordered_struct = _ordered_structure_target(unit, game_state)
        target = _ordered_unit_target(unit, game_state)
        if isinstance(unit.current_order, AttackOrder):
            ordered_target = ordered_struct or target
            if unit.owner not in visible_cache:
                visible_cache[unit.owner] = compute_visible_cells(
                    game_state.get_player(unit.owner), game_state.map, game_state
                )
            if ordered_target is None or tuple(ordered_target.position) not in visible_cache[unit.owner]:
                # Hidden disappearance cannot silently turn a search into auto-fire.
                continue
        if ordered_struct is None and target is None:
            if not _may_auto_fire(unit):
                continue
            target = _auto_fire_target(unit, game_state, visible_cache)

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
            hg_mult = _elevation_multiplier(unit, target_pos, game_state.map)
            rolled = _roll_damage(int(base_dmg * hg_mult), rng)
            rolled_struct = _structure_damage(unit, _roll_damage(base_dmg, rng))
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

        hg_mult = _elevation_multiplier(unit, target.position, game_state.map)
        rolled = _roll_damage(int(base_dmg * hg_mult), rng)
        dmg = _apply_matchup_damage(rolled, unit, target)

        damage_map[target.id] = damage_map.get(target.id, 0) + dmg
        unit_attackers.setdefault(target.id, []).append(unit.owner)
        record_attack(game_state, unit.position, target.position)
        unit.attack_cooldown_remaining = UNIT_STATS[unit.unit_type].attack_cooldown
        game_state.fired_unit_ids.add(unit.id)

    _collect_command_center_attacks(game_state, rng, damage_map, unit_attackers)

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
                abs(unit.position[0] - cx) <= UNIT_SPLASH_RADIUS
                and abs(unit.position[1] - cy) <= UNIT_SPLASH_RADIUS
            ):
                dmg = _apply_matchup_damage(rolled_unit_dmg, attacker, unit)
                damage_map[unit.id] = damage_map.get(unit.id, 0) + dmg
                unit_attackers.setdefault(unit.id, []).append(attacker.owner)
                record_attack(game_state, attacker.position, unit.position)

        for struct in player.structures:
            if struct.is_dead:
                continue
            if (
                abs(struct.position[0] - cx) <= UNIT_SPLASH_RADIUS
                and abs(struct.position[1] - cy) <= UNIT_SPLASH_RADIUS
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
