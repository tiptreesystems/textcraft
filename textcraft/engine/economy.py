"""Economy: worker harvest pickup/dropoff and resource node depletion."""

from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

from textcraft.config.game_config import INCOME_WINDOW_TICKS, WORKER_CARRY_CAPACITY, AlertType, StructureType
from textcraft.engine.entities import Alert, GameState, HarvestOrder, Player, Structure
from textcraft.engine.map import worker_on_matching_resource_elevation


def _adjacent(a: Tuple[int, int], b: Tuple[int, int]) -> bool:
    """Chebyshev distance <= 1."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= 1


def _nearest_cc(player: Player, position: Tuple[int, int]) -> Optional[Structure]:
    """Find the nearest completed Command Center for a player."""
    best = None
    best_dist = float("inf")
    for s in player.structures:
        if (
            not s.is_dead
            and s.is_complete
            and s.structure_type == StructureType.COMMAND_CENTER
        ):
            dist = max(abs(position[0] - s.position[0]), abs(position[1] - s.position[1]))
            if dist < best_dist:
                best_dist = dist
                best = s
    return best


def measured_income(player: Player, tick: int) -> float:
    """Resources per tick the player's workers deposited over the last INCOME_WINDOW_TICKS ticks."""
    window = max(1, min(INCOME_WINDOW_TICKS, tick))
    total = sum(amount for t, amount in player.deposits.items() if tick - window < t <= tick)
    return total / window


def resolve_economy(game_state: GameState) -> None:
    """
    Resolve harvest pickup and dropoff for all workers with HarvestOrders.

    Workers at an extractor pick up resources; workers at their nearest CC
    deposit carried resources into the player's resource pool.
    """
    for player in game_state.players:
        for unit in player.units:
            if unit.is_dead:
                continue
            if not isinstance(unit.current_order, HarvestOrder):
                continue
            # One-action-per-tick rule: workers that moved this tick cannot also
            # pick up or drop off resources.
            if unit.id in game_state.acted_unit_ids:
                continue

            order = unit.current_order
            extractor = game_state.get_structure(order.extractor_id)

            if not order.returning:
                # PICKUP: worker at extractor?
                if extractor and not extractor.is_dead and extractor.is_complete:
                    if (
                        _adjacent(unit.position, extractor.position)
                        and unit.position != extractor.position
                        and worker_on_matching_resource_elevation(
                            game_state.map,
                            tuple(unit.position),
                            tuple(extractor.position),
                        )
                    ):
                        node = game_state.get_resource_node(extractor.position)
                        if node and node.reserve > 0:
                            pickup = min(WORKER_CARRY_CAPACITY, node.reserve)
                            node.reserve -= pickup
                            unit.carrying = pickup
                            order.returning = True
                            game_state.acted_unit_ids.add(unit.id)
                        else:
                            # Node depleted — clear order so worker becomes idle
                            unit.current_order = None
                            pos = extractor.position
                            player.alerts.append(Alert(
                                alert_type=AlertType.RESOURCE_DEPLETED,
                                message=f"Resource node depleted at {pos} — worker {unit.id} idled",
                                position=pos,
                            ))
                            continue
                else:
                    # Extractor gone — clear order
                    unit.current_order = None
                    continue

            else:  # returning == True
                # DROPOFF: worker at nearest CC?
                cc = _nearest_cc(player, unit.position)
                if cc and _adjacent(unit.position, cc.position):
                    player.resources += unit.carrying
                    tick = game_state.tick
                    player.deposits[tick] = player.deposits.get(tick, 0) + unit.carrying
                    unit.carrying = 0
                    game_state.acted_unit_ids.add(unit.id)
                    # If extractor is gone or node depleted, clear order after deposit
                    if not extractor or extractor.is_dead:
                        unit.current_order = None
                    else:
                        node = game_state.get_resource_node(extractor.position)
                        if node is None or node.reserve <= 0:
                            unit.current_order = None
                        else:
                            order.returning = False

    # Keep only the deposits the income window can still use.
    for player in game_state.players:
        for t in [t for t in player.deposits if t <= game_state.tick - INCOME_WINDOW_TICKS]:
            del player.deposits[t]

    # Sweep: clear harvest orders on depleted nodes for in-transit workers
    # and fire RESOURCE_DEPLETED alerts
    _clear_depleted_harvesters(game_state)


def _clear_depleted_harvesters(game_state: GameState) -> None:
    """Clear harvest orders targeting depleted resource nodes and alert players."""
    # Build set of depleted extractor IDs
    depleted_extractor_ids: Set[str] = set()
    for player in game_state.players:
        for s in player.structures:
            if s.is_dead or s.structure_type != StructureType.EXTRACTOR:
                continue
            if not s.is_complete:
                continue
            node = game_state.get_resource_node(s.position)
            if node is None or node.reserve <= 0:
                depleted_extractor_ids.add(s.id)

    if not depleted_extractor_ids:
        return

    # Clear harvest orders and fire alerts (one per extractor per player, listing affected workers)
    for player in game_state.players:
        idled_workers_by_extractor: Dict[str, List[str]] = {}
        for unit in player.units:
            if unit.is_dead:
                continue
            if not isinstance(unit.current_order, HarvestOrder):
                continue
            if unit.current_order.extractor_id in depleted_extractor_ids and not unit.current_order.returning:
                ext_id = unit.current_order.extractor_id
                unit.current_order = None
                idled_workers_by_extractor.setdefault(ext_id, []).append(unit.id)

        for ext_id, worker_ids in idled_workers_by_extractor.items():
            extractor = game_state.get_structure(ext_id)
            pos = extractor.position if extractor else None
            workers_str = ", ".join(worker_ids)
            player.alerts.append(Alert(
                alert_type=AlertType.RESOURCE_DEPLETED,
                message=f"Resource node depleted at {pos} — workers {workers_str} idled",
                position=pos,
            ))
