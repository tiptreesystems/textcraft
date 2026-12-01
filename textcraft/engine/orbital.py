"""Orbital strike mechanics: countdown and impact resolution."""

from __future__ import annotations

import random

from textcraft.config.game_config import (
    ORBITAL_STRIKE_DAMAGE,
    ORBITAL_STRIKE_RADIUS,
    AlertType,
)
from textcraft.engine.entities import Alert, GameState


def resolve_orbital_strikes(game_state: GameState, rng: random.Random) -> None:
    """Tick down orbital strike countdowns and resolve impacts.

    Displayed ``ticks_remaining`` is the ticks until impact. Newly launched
    strikes skip the first decrement so the launch tick still shows the full
    countdown. Impact runs when the countdown reaches 0 (shown that tick),
    then the strike is dropped on the following tick.

    Every tick a strike is active (countdown 5 through 0), all players get an
    ``ORBITAL_STRIKE_DETECTED`` alert with the current countdown.
    """
    remaining = []

    for strike in game_state.orbital_strikes:
        if strike.impact_resolved:
            continue

        if strike.just_launched:
            strike.just_launched = False
        else:
            strike.ticks_remaining -= 1
            if strike.ticks_remaining <= 0:
                strike.ticks_remaining = 0
                _resolve_impact(strike, game_state)
                strike.impact_resolved = True

        _emit_countdown_alert(strike, game_state)
        remaining.append(strike)

    game_state.orbital_strikes = remaining


def _emit_countdown_alert(strike, game_state: GameState) -> None:
    tx, ty = strike.target
    message = (
        f"P{strike.owner} launched an orbital strike at ({tx}, {ty})! "
        f"Countdown {strike.ticks_remaining}!"
    )
    for player in game_state.players:
        player.alerts.append(Alert(
            alert_type=AlertType.ORBITAL_STRIKE_DETECTED,
            message=message,
            position=strike.target,
        ))


def _resolve_impact(strike, game_state: GameState) -> None:
    """Apply orbital strike damage to all units and structures in the 3×3 blast zone."""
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
                structure.hp -= damage
                if structure.hp <= 0:
                    structure.is_dead = True
                    game_state.kill_attributions[structure.id] = strike.owner
