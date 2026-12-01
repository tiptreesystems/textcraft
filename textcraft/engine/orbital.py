"""Orbital strike mechanics: designation, countdown, cancellation and impact."""

from __future__ import annotations

import random
from typing import Optional, Set, Tuple

from textcraft.config.game_config import (
    ORBITAL_STRIKE_CC_MIN_HP,
    ORBITAL_STRIKE_DAMAGE,
    ORBITAL_STRIKE_DESIGNATOR_RANGE,
    ORBITAL_STRIKE_RADIUS,
    AlertType,
    StructureType,
    UnitType,
)
from textcraft.engine.entities import Alert, GameState, Player, Unit
from textcraft.engine.map import axis_bias_key, chebyshev_distance, spawn_axis_bias
from textcraft.engine.teams import is_same_team


def designator_range() -> int:
    """Current designator range (read at call time so experiments can patch it)."""
    return ORBITAL_STRIKE_DESIGNATOR_RANGE


def active_designator_ids(game_state: GameState, owner: Optional[int] = None) -> Set[str]:
    """IDs of scouts designating a strike that has neither landed nor been cancelled."""
    return {
        strike.designator_id
        for strike in game_state.orbital_strikes
        if strike.designator_id is not None
        and not strike.impact_resolved
        and not strike.cancelled
        and (owner is None or strike.owner == owner)
    }


def find_designator(
    game_state: GameState,
    player: Player,
    target: Tuple[int, int],
    anchor: Tuple[int, int],
) -> Tuple[Optional[Unit], str, Optional[Tuple[int, int]]]:
    """Pick the scout that designates a strike on *target*.

    Eligible: the player's own living scouts within ``ORBITAL_STRIKE_DESIGNATOR_RANGE``
    (Chebyshev) of the target that are not already designating a strike. The nearest
    wins; ties break by Euclidean distance, then along the axis bias of *anchor* (the
    launching lab) so mirrored seats pick mirrored scouts.

    Returns ``(scout, "", None)`` on success, otherwise ``(None, reason, position)``
    where *position* is the world point quoted in *reason* (if any).
    """
    scouts = [u for u in player.units if not u.is_dead and u.unit_type == UnitType.SCOUT]
    if not scouts:
        return None, "you have no scouts", None
    busy = active_designator_ids(game_state)
    free = [u for u in scouts if u.id not in busy]
    if not free:
        return None, "all your scouts are already designating strikes", None

    tie = axis_bias_key(spawn_axis_bias(game_state.map, anchor))

    def key(unit: Unit):
        dx, dy = unit.position[0] - target[0], unit.position[1] - target[1]
        return (chebyshev_distance(unit.position, target), dx * dx + dy * dy, tie(unit.position), unit.id)

    best = min(free, key=key)
    distance = chebyshev_distance(best.position, target)
    if distance <= designator_range():
        return best, "", None
    pos = tuple(best.position)
    return None, f"nearest available scout {best.id} is {distance} tiles away at {pos}", pos


def resolve_orbital_strikes(game_state: GameState, rng: random.Random) -> None:
    """Tick down orbital strike countdowns, cancel undesignated strikes, resolve impacts.

    Displayed ``ticks_remaining`` is the ticks until impact. Newly launched
    strikes skip the first decrement so the launch tick still shows the full
    countdown. Impact runs when the countdown reaches 0 (shown that tick),
    then the strike is dropped on the following tick.

    A strike whose designating scout is dead or gone is cancelled instead: no
    damage, no refund. Designators are checked against the post-combat state
    before any impact this tick, so strikes landing on the same tick cannot
    cancel each other. Cancelled strikes are dropped on the following tick.

    Every tick a strike is active (countdown 5 through 0), all players get an
    ``ORBITAL_STRIKE_DETECTED`` alert with the current countdown, and an
    ``ORBITAL_STRIKE_CANCELLED`` alert when it is cancelled. Only the launcher
    and teammates receive the target and the designating scout.
    """
    active = [s for s in game_state.orbital_strikes if not s.impact_resolved and not s.cancelled]
    lost = {id(s) for s in active if _designator_lost(s, game_state)}

    for strike in active:
        if strike.just_launched:
            strike.just_launched = False
            due = False
        else:
            strike.ticks_remaining = max(0, strike.ticks_remaining - 1)
            due = strike.ticks_remaining == 0

        if id(strike) in lost:
            strike.cancelled = True
            _emit_cancel_alert(strike, game_state)
            continue

        if due:
            _resolve_impact(strike, game_state)
            strike.impact_resolved = True
        _emit_countdown_alert(strike, game_state)

    game_state.orbital_strikes = active


def _designator_lost(strike, game_state: GameState) -> bool:
    if strike.designator_id is None:
        return False
    unit = game_state.get_unit(strike.designator_id)
    return unit is None or unit.is_dead or unit.owner != strike.owner


def _designator_text(strike) -> Tuple[str, list]:
    """Friendly-alert clause naming the designating scout, plus its alert position."""
    if strike.designator_id is None:
        return "", []
    pos = tuple(strike.designator_pos) if strike.designator_pos is not None else None
    if pos is None:
        return f" designated by scout {strike.designator_id}", []
    return f" designated by scout {strike.designator_id} at {pos}", [pos]


def _emit_countdown_alert(strike, game_state: GameState) -> None:
    tx, ty = strike.target
    for player in game_state.players:
        friendly = is_same_team(game_state, player.id, strike.owner)
        if friendly:
            designator, positions = _designator_text(strike)
            message = (
                f"P{strike.owner} launched an orbital strike at ({tx}, {ty}){designator}! "
                f"Countdown {strike.ticks_remaining}!"
            )
        else:
            positions = []
            message = (
                f"P{strike.owner} launched an orbital strike! "
                f"Countdown {strike.ticks_remaining}!"
            )
        player.alerts.append(Alert(
            alert_type=AlertType.ORBITAL_STRIKE_DETECTED,
            message=message,
            # Do not leak enemy targets or designators through structured alert metadata.
            position=strike.target if friendly else None,
            positions=positions,
        ))


def _emit_cancel_alert(strike, game_state: GameState) -> None:
    tx, ty = strike.target
    for player in game_state.players:
        friendly = is_same_team(game_state, player.id, strike.owner)
        if friendly:
            pos = tuple(strike.designator_pos) if strike.designator_pos is not None else None
            where = f" at {pos}" if pos is not None else ""
            message = (
                f"P{strike.owner} orbital strike at ({tx}, {ty}) cancelled — designating scout "
                f"{strike.designator_id} lost{where}; no damage, no refund."
            )
            positions = [pos] if pos is not None else []
        else:
            message = f"P{strike.owner} orbital strike cancelled — its designating scout was lost."
            positions = []
        player.alerts.append(Alert(
            alert_type=AlertType.ORBITAL_STRIKE_CANCELLED,
            message=message,
            position=strike.target if friendly else None,
            positions=positions,
        ))


def _resolve_impact(strike, game_state: GameState) -> None:
    """Apply orbital strike damage to all units and structures in the blast zone
    (Chebyshev radius ``ORBITAL_STRIKE_RADIUS`` around the target), friend or foe."""
    cx, cy = strike.target
    damage = ORBITAL_STRIKE_DAMAGE

    for player in game_state.players:
        for unit in player.units:
            if unit.is_dead:
                continue
            if (
                abs(unit.position[0] - cx) <= ORBITAL_STRIKE_RADIUS
                and abs(unit.position[1] - cy) <= ORBITAL_STRIKE_RADIUS
            ):
                unit.hp -= damage
                if unit.hp <= 0:
                    unit.is_dead = True
                    game_state.kill_attributions[unit.id] = strike.owner

        for structure in player.structures:
            if structure.is_dead:
                continue
            if (
                abs(structure.position[0] - cx) <= ORBITAL_STRIKE_RADIUS
                and abs(structure.position[1] - cy) <= ORBITAL_STRIKE_RADIUS
            ):
                if structure.structure_type == StructureType.COMMAND_CENTER and ORBITAL_STRIKE_CC_MIN_HP > 0:
                    # With a floor configured: damage but never destroy; no effect at or below it.
                    if structure.hp > ORBITAL_STRIKE_CC_MIN_HP:
                        structure.hp = max(structure.hp - damage, ORBITAL_STRIKE_CC_MIN_HP)
                    continue
                structure.hp -= damage
                if structure.hp <= 0:
                    structure.is_dead = True
                    game_state.kill_attributions[structure.id] = strike.owner
