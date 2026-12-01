"""Early draw when no side can still win before the tick limit.

The tournament runner ends a match as a draw at its tick limit. After every tick it also asks this
module whether any side could still lose all its Command Centers before that limit. The answer uses a
provable upper bound on the damage that could reach each side's Command Centers in the remaining
ticks, with every assumption in favour of the damage dealers:

- every living unit (workers included) hits a Command Center each time its cooldown allows, starting
  now: no walking, no defender fire, no repairs, the Ordnance upgrade, the highest damage roll
  and the unit's configured structure-damage multiplier;
- every resource a player has or could still get is spent on the most damaging units or orbital
  strikes, with no prerequisites, build queues or travel: bank, reserved build costs, queued items,
  unfinished buildings, loads carried by workers, and every node reserve on the map if it can still
  mine (it has a worker, or can afford one and has a finished Command Center);
- tank splash hits every enemy Command Center at once, and future orbital strikes hit every Command
  Center of a side at once, including the launcher's own (strikes have friendly fire). Strikes already
  in flight count with their real target.

Repairs only add HP and are ignored. If the bound is below a side's total Command Center HP for every
side, no sequence of orders can produce a winner before the limit, so the match can end as a draw.
A surrender (a voluntary order) is the only way such a game could still have ended with a winner.
"""

from __future__ import annotations

import math
from typing import Dict, Hashable, List

from textcraft.config.game_config import (
    DAMAGE_VARIANCE,
    ORDNANCE_DAMAGE_MULTIPLIER,
    ORBITAL_STRIKE_COST,
    ORBITAL_STRIKE_COUNTDOWN,
    ORBITAL_STRIKE_DAMAGE,
    ORBITAL_STRIKE_RADIUS,
    STRUCTURE_STATS,
    UNIT_STATS,
    UPGRADE_COST,
    StructureType,
    UnitType,
)
from textcraft.engine.entities import GameState, Player

ORDNANCE_FACTOR = ORDNANCE_DAMAGE_MULTIPLIER


def max_hit(unit_type: UnitType) -> int:
    """Conservative upper bound for one structure hit, including Ordnance and siege."""
    stats = UNIT_STATS[unit_type]
    base = int(stats.damage * ORDNANCE_FACTOR)
    # Combat rounds the damage roll before applying the structure multiplier.
    # Keep the existing ceil bound, then mirror _structure_damage's rounding
    # and minimum damage. Multiplying before rounding could underestimate a hit.
    rolled = math.ceil(base * (1.0 + DAMAGE_VARIANCE)) if base > 0 else 0
    if stats.structure_damage_multiplier == 1.0:
        return rolled
    return max(1, round(rolled * stats.structure_damage_multiplier))


def attacks_within(ticks: int, cooldown: int) -> int:
    """Most attacks a unit can make in `ticks` ticks (first one immediately)."""
    if ticks <= 0:
        return 0
    return math.ceil(ticks / max(1, cooldown))


def _side_key(state: GameState, player: Player) -> Hashable:
    uses_teams = all(p.team_id > 0 for p in state.players)
    return ("team", player.team_id) if uses_teams else ("player", player.id)


def _command_centers(player: Player):
    return [s for s in player.structures if s.structure_type == StructureType.COMMAND_CENTER and not s.is_dead]


def resources_upper_bound(state: GameState, player: Player) -> int:
    """Everything this player has or could still turn into units or strikes."""
    total = player.resources + sum(player.build_reservations.values())
    for s in player.structures:
        if s.is_dead:
            continue
        if not s.is_complete:
            total += STRUCTURE_STATS[s.structure_type].cost  # cancelling refunds at most this
        for item in s.production_queue:
            if item.unit_type is not None:
                total += UNIT_STATS[item.unit_type].cost
            elif item.upgrade is not None:
                total += UPGRADE_COST[item.upgrade]
            else:
                total += item.cost
    workers = [u for u in player.units if not u.is_dead and u.unit_type == UnitType.WORKER]
    total += sum(u.carrying for u in workers)
    reserves = sum(max(0, n.reserve) for n in state.map.resource_nodes)
    has_finished_cc = any(s.is_complete for s in _command_centers(player))
    can_mine = reserves > 0 and (bool(workers) or (total >= UNIT_STATS[UnitType.WORKER].cost and has_finished_cc))
    return total + (reserves if can_mine else 0)


def _best_unit_damage_per_resource(ticks: int, cc_count: int) -> float:
    best = 0.0
    for unit_type, stats in UNIT_STATS.items():
        hit = max_hit(unit_type)
        if hit <= 0 or stats.cost <= 0:
            continue
        active = ticks - stats.build_time
        if active <= 0:
            continue
        per_unit = hit * (cc_count if stats.is_area_damage else 1) * (active / max(1, stats.attack_cooldown) + 1)
        best = max(best, per_unit / stats.cost)
    return best


def _cheapest_purchase() -> int:
    return min([s.cost for s in UNIT_STATS.values() if s.cost > 0 and s.damage > 0] + [ORBITAL_STRIKE_COST])


def incoming_damage_bounds(state: GameState, ticks_left: int) -> Dict[Hashable, Dict[str, float]]:
    """Per side: total Command Center HP and the most damage that could reach it in `ticks_left` ticks."""
    sides: Dict[Hashable, List[Player]] = {}
    for p in state.players:
        if not p.defeated:
            sides.setdefault(_side_key(state, p), []).append(p)
    cheapest = _cheapest_purchase()
    out: Dict[Hashable, Dict[str, float]] = {}
    for key, members in sides.items():
        ccs = [cc for m in members for cc in _command_centers(m)]
        hp = sum(max(0, cc.hp) for cc in ccs)
        n_cc = len(ccs)
        strike_coef = (ORBITAL_STRIKE_DAMAGE / ORBITAL_STRIKE_COST) * n_cc if ticks_left > ORBITAL_STRIKE_COUNTDOWN else 0.0
        unit_coef = _best_unit_damage_per_resource(ticks_left, n_cc)
        damage = 0.0
        for p in state.players:
            if p.defeated:
                continue
            enemy = _side_key(state, p) != key
            if enemy:
                for u in p.units:
                    if u.is_dead:
                        continue
                    stats = UNIT_STATS[u.unit_type]
                    hit = max_hit(u.unit_type)
                    damage += hit * attacks_within(ticks_left, stats.attack_cooldown) * (n_cc if stats.is_area_damage else 1)
            resources = resources_upper_bound(state, p)
            if resources >= cheapest:
                coef = max(unit_coef, strike_coef) if enemy else strike_coef  # own side: only strikes hit it
                damage += resources * coef
        for strike in state.orbital_strikes:
            if strike.cancelled or strike.impact_resolved:
                continue
            hits = sum(1 for cc in ccs if abs(cc.position[0] - strike.target[0]) <= ORBITAL_STRIKE_RADIUS
                       and abs(cc.position[1] - strike.target[1]) <= ORBITAL_STRIKE_RADIUS)
            damage += ORBITAL_STRIKE_DAMAGE * hits
        out[key] = {"cc_hp": float(hp), "max_incoming": damage, "cc_count": float(n_cc)}
    return out


def win_still_possible(state: GameState, ticks_left: int) -> bool:
    """False only when no side can lose all its Command Centers in the remaining ticks."""
    win_condition = getattr(state.map, "win_condition", "command_center_destruction")
    if win_condition not in ("command_center_destruction", "team_command_center_destruction"):
        return True  # only Command Center victories are covered
    if ticks_left <= 0:
        return False
    bounds = incoming_damage_bounds(state, ticks_left)
    if len(bounds) < 2:
        return True
    return any(b["max_incoming"] >= b["cc_hp"] for b in bounds.values())
