"""Order parsing, validation, and application to game state."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from textcraft.config.game_config import (
    CONSTRUCTION_REFUND_RATIO,
    QUEUE_REFUND_RATIO,
    ORBITAL_STRIKE_COOLDOWN,
    ORBITAL_STRIKE_COST,
    ORBITAL_STRIKE_COUNTDOWN,
    PRODUCTION_MAP,
    STRUCTURE_STATS,
    UNIT_PREREQUISITES,
    UNIT_STATS,
    UPGRADE_COST,
    UPGRADE_STRUCTURE,
    UPGRADE_TIME,
    StructureType,
    UnitType,
    UpgradeType,
    AlertType,
)
from textcraft.engine.teams import is_enemy, is_same_team
from textcraft.engine.entities import (
    Alert,
    AttackOrder,
    BuildOrder,
    GameState,
    HarvestOrder,
    HoldOrder,
    MoveOrder,
    OrbitalStrike,
    Player,
    ProductionItem,
    RepairOrder,
    Structure,
    Unit,
)
from textcraft.engine.map import (
    a_star,
    in_bounds,
    is_cell_empty,
    is_passable,
    is_resource_tile,
)
from textcraft.engine.orbital import active_designator_ids, designator_range, find_designator
from textcraft.engine.vision import compute_visible_cells


def validate_and_apply_orders(
    raw_orders: List[Dict[str, Any]],
    game_state: GameState,
    player_id: int,
) -> None:
    """
    Parse, validate, and apply a list of raw order dicts for a player.

    Invalid orders produce ORDER_FAILED alerts. Construction is paid for at
    foundation placement; other resource costs are deducted at order time.
    """
    player = game_state.get_player(player_id)
    ordered_units: Set[str] = set()

    # Surrender takes priority: mark wipe for end-of-tick; ignore other actions.
    if any(isinstance(raw, dict) and raw.get("action") == "surrender" for raw in raw_orders):
        player.pending_surrender = True
        return

    for raw in raw_orders:
        action = raw.get("action")
        if action is None:
            _order_failed(player, "order failed — missing action field")
            continue

        try:
            if action == "move":
                _handle_move(raw, player, game_state, ordered_units)
            elif action == "attack":
                _handle_attack(raw, player, game_state, ordered_units)
            elif action == "hold":
                _handle_hold(raw, player, game_state, ordered_units)
            elif action == "build":
                _handle_build(raw, player, game_state, ordered_units)
            elif action == "produce":
                _handle_produce(raw, player, game_state)
            elif action == "research":
                _handle_research(raw, player, game_state)
            elif action == "group":
                _handle_group(raw, player)
            elif action == "launch_strike":
                _handle_launch_strike(raw, player, game_state, ordered_units)
            elif action == "cancel":
                _handle_cancel(raw, player)
            elif action == "set_rally":
                _handle_set_rally(raw, player, game_state)
            elif action == "repair":
                _handle_repair(raw, player, game_state, ordered_units)
            elif action == "harvest":
                _handle_harvest(raw, player, game_state, ordered_units)
            else:
                _order_failed(player, f"order failed — unrecognized action '{action}'")
        except (KeyError, ValueError, TypeError, IndexError):
            _order_failed(player, f"{action} order failed — malformed order")
            continue


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_own_unit(player: Player, unit_id: str) -> Optional[Unit]:
    for u in player.units:
        if u.id == unit_id and not u.is_dead:
            return u
    return None


def _valid_worker_ids(player: Player) -> List[str]:
    """Return IDs of all living workers owned by the player."""
    return [u.id for u in player.units if not u.is_dead and u.unit_type == UnitType.WORKER]


def _worker_hint(player: Player) -> str:
    """Return a hint string listing valid worker IDs."""
    valid = _valid_worker_ids(player)
    if valid:
        return f" (valid worker ids: {', '.join(valid)})"
    return " (you have no living workers)"


def _get_own_units(player: Player, unit_ids: List[str]) -> List[Unit]:
    return [u for uid in unit_ids if (u := _get_own_unit(player, uid)) is not None]


def _resolve_ordered_workers(
    raw: dict,
    player: Player,
    *,
    action: str,
    fail_context: str,
    position: tuple = None,
) -> List[Unit]:
    """Resolve owned living workers from raw['worker_ids'] (army-style list)."""
    worker_ids = raw.get("worker_ids", [])
    if not isinstance(worker_ids, list):
        worker_ids = [worker_ids]

    units = _get_own_units(player, worker_ids)
    workers = [u for u in units if u.unit_type == UnitType.WORKER]
    non_workers = [u for u in units if u.unit_type != UnitType.WORKER]

    if non_workers:
        ids = ", ".join(u.id for u in non_workers)
        _order_failed(
            player,
            f"{fail_context} failed — non-worker units cannot {action}: {ids}"
            f"{_worker_hint(player)}",
            position,
        )

    if not workers:
        if not non_workers:
            requested = ", ".join(str(x) for x in worker_ids) if worker_ids else ""
            if requested:
                _order_failed(
                    player,
                    f"{fail_context} failed — no valid owned workers "
                    f"(requested: {requested}){_worker_hint(player)}",
                    position,
                )
            else:
                _order_failed(
                    player,
                    f"{fail_context} failed — no valid owned workers{_worker_hint(player)}",
                    position,
                )
        return []

    return workers


def _get_own_structure(player: Player, struct_id: str) -> Optional[Structure]:
    for s in player.structures:
        if s.id == struct_id and not s.is_dead:
            return s
    return None


def _has_prerequisites(player: Player, prereqs: set) -> bool:
    completed = player.completed_structure_types()
    return prereqs.issubset(completed)


def _coerce_point(value: Any) -> Tuple[int, int]:
    """Validate a JSON ``[x, y]`` coordinate and return an integer tuple.

    Coordinate-bearing orders must use a two-item JSON list.  In particular,
    mappings such as ``{"x": 3, "y": 4}`` are malformed.  Integral floats are
    retained for compatibility with providers that serialize ``3`` as
    ``3.0``; non-integral values and booleans are rejected.
    """
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("coordinate must be a two-item JSON list")
    x, y = value

    def integral_coordinate(component: Any) -> int:
        if isinstance(component, bool):
            raise ValueError("coordinate components must be integers")
        if isinstance(component, int):
            return component
        if isinstance(component, float) and component.is_integer():
            return int(component)
        raise ValueError("coordinate components must be integers")

    return (integral_coordinate(x), integral_coordinate(y))


def _alert_point(value: Any) -> Optional[Tuple[int, int]]:
    """Return *value* as an int point for alert metadata, or None."""
    if (
        isinstance(value, tuple)
        and len(value) == 2
        and all(isinstance(v, int) and not isinstance(v, bool) for v in value)
    ):
        return value
    return None


def _order_failed(
    player: Player,
    message: str,
    position: tuple = None,
    positions: List[tuple] = None,
) -> None:
    """Append an ORDER_FAILED alert to the player.

    Any coordinate interpolated into *message* must also be passed via
    *position*/*positions* so player-relative rendering can remap it.
    """
    player.alerts.append(Alert(
        alert_type=AlertType.ORDER_FAILED,
        message=message,
        position=position,
        positions=positions or [],
    ))


def _structure_at_position(
    game_state: GameState, position: Tuple[int, int]
) -> Optional[Structure]:
    """Return the living structure at *position*, if any."""
    for p in game_state.players:
        for s in p.structures:
            if s.position == position and not s.is_dead:
                return s
    return None


def _assign_unit_order(
    unit: Unit,
    order,
    player: Player,
    ordered_units: Set[str],
    action: str,
) -> None:
    """Assign an order to a unit, alerting if it overrides an earlier order this tick."""
    if unit.id in ordered_units:
        _order_failed(
            player,
            f"{action} overrides earlier order for unit {unit.id} — only the last order per unit per tick takes effect",
        )
    unit.current_order = order
    ordered_units.add(unit.id)


_DESIGNATING = "designating an orbital strike until impact or cancellation"


def _drop_locked(
    units: List[Unit],
    player: Player,
    game_state: GameState,
    fail_text,
    position: tuple = None,
    positions: List[tuple] = None,
) -> List[Unit]:
    """Remove scouts that are designating an orbital strike; they take no orders.

    One ORDER_FAILED alert lists the locked units (``fail_text(ids)`` builds its
    text); the remaining units still carry out the order.
    """
    locked_ids = active_designator_ids(game_state, player.id)
    locked = [u for u in units if u.id in locked_ids]
    if not locked:
        return units
    _order_failed(
        player,
        fail_text(", ".join(u.id for u in locked)),
        position,
        positions,
    )
    return [u for u in units if u.id not in locked_ids]


# ---------------------------------------------------------------------------
# Order handlers
# ---------------------------------------------------------------------------

def _handle_move(raw: dict, player: Player, game_state: GameState, ordered_units: Set[str]) -> None:
    unit_ids = raw.get("unit_ids", [])
    target = _coerce_point(raw["target"])
    units = _get_own_units(player, unit_ids)
    if not units:
        _order_failed(player, f"move to {target} failed — no valid owned units", _alert_point(target))
        return
    units = _drop_locked(
        units, player, game_state,
        lambda ids: f"move {ids} to {target} failed — {_DESIGNATING}",
        _alert_point(target),
    )

    for unit in units:
        path = a_star(game_state.map, unit.position, target)
        if path:
            # Remove the starting position from the path
            _assign_unit_order(unit, MoveOrder(target=target, path=path[1:]), player, ordered_units, "move")
        else:
            target_point = _alert_point(target)
            _order_failed(
                player,
                f"move {unit.id} to {target} failed — no path found",
                unit.position,
                positions=[target_point] if target_point else None,
            )


def _handle_attack(raw: dict, player: Player, game_state: GameState, ordered_units: Set[str]) -> None:
    unit_ids = raw.get("unit_ids", [])
    target_id = raw["target_id"]
    units = _get_own_units(player, unit_ids)
    if not units:
        _order_failed(player, f"attack {target_id} failed — no valid owned units")
        return

    # Verify target exists and is an enemy
    target = game_state.get_unit(target_id) or game_state.get_structure(target_id)
    if target is None:
        _order_failed(player, f"attack failed — target {target_id} not found")
        return
    if not is_enemy(game_state, player.id, target.owner):
        _order_failed(player, f"attack failed — target {target_id} is friendly")
        return

    visible = compute_visible_cells(player, game_state.map, game_state)
    if target.position not in visible:
        _order_failed(
            player,
            f"attack failed — target {target_id} not visible",
        )
        return

    # Respect attack capability (workers also support ordinary attack orders).
    combat_units = [u for u in units if UNIT_STATS[u.unit_type].can_attack]
    non_combat = [u for u in units if not UNIT_STATS[u.unit_type].can_attack]

    if non_combat:
        ids = ", ".join(u.id for u in non_combat)
        _order_failed(player, f"attack {target_id} failed — non-combat units cannot attack: {ids}")

    if not combat_units:
        return
    combat_units = _drop_locked(
        combat_units, player, game_state,
        lambda ids: f"attack {target_id} failed for {ids} — {_DESIGNATING}",
    )

    for unit in combat_units:
        _assign_unit_order(unit, AttackOrder(target_id=target_id, last_seen_position=tuple(target.position)), player, ordered_units, "attack")


def _handle_hold(raw: dict, player: Player, game_state: GameState, ordered_units: Set[str]) -> None:
    unit_ids = raw.get("unit_ids", [])
    fire = raw.get("fire", True)
    if not isinstance(fire, bool):
        raise ValueError("hold fire must be true or false")
    units = _get_own_units(player, unit_ids)
    units = _drop_locked(
        units, player, game_state,
        lambda ids: f"hold failed for {ids} — {_DESIGNATING}",
    )
    for unit in units:
        _assign_unit_order(unit, HoldOrder(fire=fire), player, ordered_units, "hold")


def _handle_build(raw: dict, player: Player, game_state: GameState, ordered_units: Set[str]) -> None:
    structure_type = StructureType(raw["structure_type"])
    position = _coerce_point(raw["position"])
    fail_ctx = f"build {structure_type.value} at {position}"

    workers = _resolve_ordered_workers(
        raw, player, action="build", fail_context=fail_ctx, position=position
    )
    if not workers:
        return

    stats = STRUCTURE_STATS[structure_type]

    visible = compute_visible_cells(player, game_state.map, game_state)
    if position not in visible:
        _order_failed(
            player,
            f"{fail_ctx} failed — position not visible",
            position,
        )
        return

    # Check prerequisites
    if not _has_prerequisites(player, stats.prerequisites):
        _order_failed(player, f"{fail_ctx} failed — missing prerequisites", position)
        return

    # Extractors are placed on impassable resource tiles; other structures need passable ground.
    if structure_type == StructureType.EXTRACTOR:
        if not is_resource_tile(game_state.map, position[0], position[1]):
            _order_failed(player, f"build extractor at {position} failed — not a resource tile", position)
            return
    elif not is_passable(game_state.map, position[0], position[1]):
        _order_failed(player, f"{fail_ctx} failed — position not passable", position)
        return

    existing = _structure_at_position(game_state, position)
    if existing is not None:
        if (existing.owner == player.id
                and existing.structure_type == structure_type
                and not existing.is_complete):
            for worker in workers:
                _assign_unit_order(
                    worker,
                    BuildOrder(
                        structure_type=structure_type,
                        position=position,
                        structure_id=existing.id,
                    ),
                    player, ordered_units, "build",
                )
            return
        _order_failed(
            player,
            f"{fail_ctx} failed — position already occupied",
            position,
        )
        return

    if not is_cell_empty(game_state, position):
        _order_failed(
            player,
            f"{fail_ctx} failed — position already occupied",
            position,
        )
        return

    # The cost is reserved now, so it cannot be spent while workers travel; the
    # tile is not. Placement is validated when the first assigned worker reaches
    # adjacency; if no foundation is ever placed the reservation is refunded.
    key = reservation_key(structure_type, position)
    if key not in player.build_reservations:
        if player.resources < stats.cost:
            _order_failed(
                player,
                f"{fail_ctx} failed — insufficient resources (need {stats.cost}, have {player.resources})",
                position,
            )
            return
        player.resources -= stats.cost
        player.build_reservations[key] = stats.cost
    for worker in workers:
        _assign_unit_order(
            worker,
            BuildOrder(structure_type=structure_type, position=position),
            player, ordered_units, "build",
        )


def reservation_key(structure_type: StructureType, position: Tuple[int, int]) -> str:
    """Key of the cost reservation for a pending (not yet placed) build site."""
    return f"{structure_type.value}@{position[0]},{position[1]}"


def _refund_reservation(player: Player, key: str) -> int:
    refund = player.build_reservations.pop(key, 0)
    player.resources += refund
    return refund


def release_abandoned_reservations(game_state: GameState) -> None:
    """Refund reservations of pending sites that no living worker is assigned to.

    Runs after orders each tick, so reassigning, holding or losing every builder
    before a foundation is placed returns the full reserved cost.
    """
    for player in game_state.players:
        if not player.build_reservations:
            continue
        pending = {
            reservation_key(u.current_order.structure_type, u.current_order.position)
            for u in player.units
            if not u.is_dead and isinstance(u.current_order, BuildOrder)
            and u.current_order.structure_id is None
        }
        for key in [k for k in player.build_reservations if k not in pending]:
            refund = _refund_reservation(player, key)
            structure_type, xy = key.split("@")
            position = tuple(int(v) for v in xy.split(","))
            player.alerts.append(Alert(
                alert_type=AlertType.BUILD_CANCELLED,
                message=(f"Pending {structure_type} at {position} cancelled before placement "
                         f"(no assigned worker) — {refund} refunded"),
                position=position,
            ))


def place_build_foundation(worker: Unit, player: Player, game_state: GameState) -> None:
    """Place/join a foundation on arrival; this never advances construction."""
    from textcraft.engine.map import chebyshev_distance

    order = worker.current_order
    if not isinstance(order, BuildOrder) or worker.is_dead:
        return
    if chebyshev_distance(worker.position, order.position) != 1:
        return
    if order.structure_id is not None:
        structure = game_state.get_structure(order.structure_id)
        if structure is None or structure.is_dead or structure.is_complete:
            worker.current_order = None
        return

    position = order.position
    stats = STRUCTURE_STATS[order.structure_type]
    key = reservation_key(order.structure_type, position)
    reserved = key in player.build_reservations
    structure = _structure_at_position(game_state, position)
    reason = None
    if structure is not None:
        if structure.owner != player.id or structure.structure_type != order.structure_type:
            reason = "position already occupied"
    elif not is_cell_empty(game_state, position):
        reason = "position already occupied"
    elif not _has_prerequisites(player, stats.prerequisites):
        reason = "missing prerequisites"
    elif not reserved and player.resources < stats.cost:
        # Only orders created without a reservation (e.g. hand-built states) pay now.
        reason = f"insufficient resources (need {stats.cost}, have {player.resources})"

    # Bind all workers on this project, including those still travelling, so a
    # later cancellation/destruction cannot make them lay a replacement for free.
    assigned = [
        unit for unit in player.units
        if not unit.is_dead and isinstance(unit.current_order, BuildOrder)
        and unit.current_order.structure_id is None
        and unit.current_order.position == position
        and unit.current_order.structure_type == order.structure_type
    ]
    if reason is not None:
        refund = _refund_reservation(player, key)
        note = f"; {refund} refunded" if refund else ""
        _order_failed(player, f"build {order.structure_type.value} at {position} failed — {reason}{note}", position)
        for unit in assigned:
            unit.current_order = None
        return
    if structure is None:
        if reserved:
            player.build_reservations.pop(key)
        else:
            player.resources -= stats.cost
        structure = Structure(
            id=game_state.new_id(), owner=player.id, structure_type=order.structure_type,
            hp=1, max_hp=stats.hp, position=position, build_progress=stats.build_time,
        )
        player.structures.append(structure)
    for unit in assigned:
        unit.current_order.structure_id = structure.id
    if structure.is_complete:
        worker.current_order = None


def _handle_produce(raw: dict, player: Player, game_state: GameState) -> None:
    struct_id = raw["structure_id"]
    unit_type = UnitType(raw["unit_type"])

    structure = _get_own_structure(player, struct_id)
    if structure is None or not structure.is_complete:
        _order_failed(player, f"produce {unit_type.value} at {struct_id} failed — structure not found or not complete")
        return

    # Check this structure can produce this unit
    producible = PRODUCTION_MAP.get(structure.structure_type, set())
    if unit_type not in producible:
        _order_failed(player, f"produce {unit_type.value} at {struct_id} failed — structure cannot produce this unit type")
        return

    # Check tech prerequisites
    prereqs = UNIT_PREREQUISITES.get(unit_type, frozenset())
    if not _has_prerequisites(player, prereqs):
        _order_failed(player, f"produce {unit_type.value} failed — missing tech prerequisites")
        return

    stats = UNIT_STATS[unit_type]

    # Check resources
    if player.resources < stats.cost:
        _order_failed(
            player,
            f"produce {unit_type.value} failed — insufficient resources (need {stats.cost}, have {player.resources})",
        )
        return

    # Deduct resources
    player.resources -= stats.cost

    # Add to production queue
    structure.production_queue.append(ProductionItem(
        unit_type=unit_type,
        ticks_remaining=stats.build_time,
        cost=stats.cost,
    ))


def _handle_research(raw: dict, player: Player, game_state: GameState) -> None:
    struct_id = raw["structure_id"]
    upgrade = UpgradeType(raw["upgrade"])

    structure = _get_own_structure(player, struct_id)
    if structure is None or not structure.is_complete:
        _order_failed(player, f"research {upgrade.value} failed — structure not found or not complete")
        return

    # Check upgrade hasn't been researched
    if upgrade in player.upgrades:
        _order_failed(player, f"research {upgrade.value} failed — already researched")
        return

    # Check the structure is the right type for this upgrade
    required_struct = UPGRADE_STRUCTURE.get(upgrade)
    if required_struct != structure.structure_type:
        _order_failed(player, f"research {upgrade.value} at {struct_id} failed — wrong structure type")
        return

    cost = UPGRADE_COST[upgrade]
    if player.resources < cost:
        _order_failed(
            player,
            f"research {upgrade.value} failed — insufficient resources (need {cost}, have {player.resources})",
        )
        return

    # Check not already researching this upgrade
    for item in structure.production_queue:
        if item.upgrade == upgrade:
            _order_failed(player, f"research {upgrade.value} failed — already in progress")
            return

    player.resources -= cost

    structure.production_queue.append(ProductionItem(
        upgrade=upgrade,
        ticks_remaining=UPGRADE_TIME[upgrade],
        cost=cost,
    ))


def _handle_group(raw: dict, player: Player) -> None:
    unit_ids = raw.get("unit_ids", [])
    name = raw["name"]
    units = _get_own_units(player, unit_ids)
    if not units:
        _order_failed(player, f"group '{name}' failed — no valid owned units")
        return

    # Remove these units from any existing groups
    for gname in list(player.groups.keys()):
        player.groups[gname] = [
            uid for uid in player.groups[gname] if uid not in unit_ids
        ]
        if not player.groups[gname]:
            del player.groups[gname]

    # Set group membership on units
    for unit in units:
        unit.group = name

    player.groups[name] = [u.id for u in units]


def _handle_launch_strike(
    raw: dict, player: Player, game_state: GameState, ordered_units: Set[str]
) -> None:
    struct_id = raw["structure_id"]
    target = _coerce_point(raw["target"])

    structure = _get_own_structure(player, struct_id)
    if structure is None or not structure.is_complete:
        _order_failed(player, "launch_strike failed — structure not found or not complete")
        return
    if structure.structure_type != StructureType.WEAPONS_LAB:
        _order_failed(player, "launch_strike failed — not a weapons lab")
        return
    if structure.cooldown is not None and structure.cooldown > 0:
        _order_failed(player, "launch_strike failed — weapons lab on cooldown")
        return
    if not in_bounds(game_state.map, *target):
        _order_failed(
            player,
            f"launch_strike at {target} failed — target outside map bounds",
            target,
        )
        return

    if player.resources < ORBITAL_STRIKE_COST:
        _order_failed(
            player,
            f"launch_strike failed — insufficient resources (need {ORBITAL_STRIKE_COST}, have {player.resources})",
        )
        return

    scout, reason, hint_pos = find_designator(game_state, player, target, tuple(structure.position))
    if scout is None:
        _order_failed(
            player,
            f"launch_strike at {target} failed — needs one of your scouts within "
            f"{designator_range()} tiles of the target, not already designating a strike ({reason})",
            target,
            positions=[hint_pos] if hint_pos else None,
        )
        return

    player.resources -= ORBITAL_STRIKE_COST
    structure.cooldown = ORBITAL_STRIKE_COOLDOWN

    # The designating scout drops its order and is locked until impact or cancellation.
    if scout.id in ordered_units:
        _order_failed(
            player,
            f"launch_strike overrides earlier order for unit {scout.id} — it is designating the strike",
        )
    scout.current_order = None
    ordered_units.add(scout.id)

    game_state.orbital_strikes.append(OrbitalStrike(
        owner=player.id,
        target=target,
        ticks_remaining=ORBITAL_STRIKE_COUNTDOWN,
        weapons_lab_id=structure.id,
        designator_id=scout.id,
        designator_pos=tuple(scout.position),
    ))


def _handle_cancel(raw: dict, player: Player) -> None:
    struct_id = raw["structure_id"]
    structure = _get_own_structure(player, struct_id)
    if structure is None:
        _order_failed(player, f"cancel at {struct_id} failed — structure not found")
        return

    if "unit_type" in raw and "upgrade" in raw:
        _order_failed(player, f"cancel at {struct_id} failed — specify unit_type or upgrade, not both")
        return

    if "unit_type" in raw or "upgrade" in raw:
        field = "unit_type" if "unit_type" in raw else "upgrade"
        kind = UnitType(raw[field]) if field == "unit_type" else UpgradeType(raw[field])
        for index in range(len(structure.production_queue) - 1, -1, -1):
            item = structure.production_queue[index]
            if getattr(item, field) == kind:
                structure.production_queue.pop(index)
                player.resources += int(item.cost * QUEUE_REFUND_RATIO)
                return
        _order_failed(player, f"cancel {kind.value} at {struct_id} failed — no matching queued item")
        return

    if structure.is_complete:
        _order_failed(player, f"cancel at {struct_id} failed — completed structure; specify unit_type or upgrade to cancel a queued item")
        return

    stats = STRUCTURE_STATS[structure.structure_type]
    remaining = max(0, min(structure.build_progress, stats.build_time))
    refund = int(stats.cost * CONSTRUCTION_REFUND_RATIO * remaining / stats.build_time)
    player.resources += refund
    structure.is_dead = True
    for worker in player.units:
        if isinstance(worker.current_order, BuildOrder) and worker.current_order.structure_id == struct_id:
            worker.current_order = None


def _handle_set_rally(raw: dict, player: Player, game_state: GameState) -> None:
    from textcraft.engine.movement import resolve_rally_point

    struct_id = raw["structure_id"]
    position = _coerce_point(raw["position"])
    structure = _get_own_structure(player, struct_id)
    if structure is None:
        _order_failed(player, f"set_rally at {struct_id} failed — structure not found")
        return
    structure.rally_point = resolve_rally_point(
        game_state.map,
        tuple(structure.position),
        position,
    )


def _handle_harvest(raw: dict, player: Player, game_state: GameState, ordered_units: Set[str]) -> None:
    extractor_id = raw["extractor_id"]
    fail_ctx = f"harvest from {extractor_id}"

    workers = _resolve_ordered_workers(
        raw, player, action="harvest", fail_context=fail_ctx
    )
    if not workers:
        return

    extractor = _get_own_structure(player, extractor_id)
    if extractor is None:
        other = game_state.get_structure(extractor_id)
        if other is None or other.is_dead:
            _order_failed(
                player, f"{fail_ctx} failed — extractor not found"
            )
        elif is_same_team(game_state, player.id, other.owner):
            _order_failed(
                player,
                f"{fail_ctx} failed — cannot harvest from ally "
                f"extractor (use your own extractors only)",
            )
        else:
            _order_failed(
                player,
                f"{fail_ctx} failed — cannot harvest from enemy "
                f"extractor",
            )
        return
    if not extractor.is_complete:
        _order_failed(
            player,
            f"{fail_ctx} failed — extractor not complete",
        )
        return
    if extractor.structure_type != StructureType.EXTRACTOR:
        _order_failed(player, f"{fail_ctx} failed — not an extractor")
        return

    node = game_state.get_resource_node(extractor.position)
    if node is None or node.reserve <= 0:
        _order_failed(player, f"{fail_ctx} failed — resource node depleted")
        return

    from textcraft.config.game_config import WORKER_CARRY_CAPACITY

    for worker in workers:
        # Full load → finish trip to CC (returning=True). Otherwise head to extractor.
        returning = worker.carrying >= WORKER_CARRY_CAPACITY
        _assign_unit_order(
            worker,
            HarvestOrder(extractor_id=extractor.id, returning=returning),
            player,
            ordered_units,
            "harvest",
        )


def _handle_repair(raw: dict, player: Player, game_state: GameState, ordered_units: Set[str]) -> None:
    target_id = raw["target_id"]
    fail_ctx = f"repair {target_id}"

    workers = _resolve_ordered_workers(
        raw, player, action="repair", fail_context=fail_ctx
    )
    if not workers:
        return

    target = _get_own_structure(player, target_id)
    if target is None:
        _order_failed(player, f"{fail_ctx} failed — structure not found")
        return

    if not target.is_complete:
        _order_failed(player, f"{fail_ctx} failed — structure under construction")
        return

    if target.hp >= target.max_hp:
        _order_failed(player, f"{fail_ctx} failed — structure not damaged")
        return

    for worker in workers:
        _assign_unit_order(
            worker, RepairOrder(target_id=target_id), player, ordered_units, "repair"
        )
