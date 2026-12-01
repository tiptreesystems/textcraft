"""Movement resolution: speed-ordered steps with unit collision."""

from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass
from typing import List, Optional, Set, Tuple

from textcraft.config.game_config import (
    BOOSTERS_SPEED_BONUS, BOOSTERS_UNIT_TYPES, RALLY_RADIUS,
    AlertType, UNIT_STATS, UpgradeType,
)
from textcraft.engine.entities import (
    Alert,
    AttackOrder,
    BuildOrder,
    GameState,
    HarvestOrder,
    MoveOrder,
    Player,
    RepairOrder,
    Structure,
    Unit,
)
from textcraft.engine.map import (
    GameMap,
    a_star,
    axis_bias_key,
    chebyshev_distance,
    closest_reachable_cell_toward,
    get_neighbors,
    harvest_stand_cells,
    in_bounds,
    is_passable,
    is_valid_harvest_stand,
    spawn_axis_bias,
)

from textcraft.engine.vision import compute_visible_cells
from textcraft.engine.pursuit import end_search, refresh_target


@dataclass
class _MoveIntent:
    unit: Unit
    player: Player
    speed: int
    goal: Tuple[int, int]
    allow_goal_structure: bool = False
    stop_within_range: Optional[int] = None  # attack: stop when within this range of reference
    stop_min_range: int = 0
    range_reference: Optional[Tuple[int, int]] = None  # attack: enemy position for range checks


def effective_speed(unit: Unit, player: Player) -> int:
    speed = UNIT_STATS[unit.unit_type].speed
    if UpgradeType.BOOSTERS in player.upgrades and unit.unit_type in BOOSTERS_UNIT_TYPES:
        speed += BOOSTERS_SPEED_BONUS
    return speed


def unit_occupancy(state: GameState) -> Set[Tuple[int, int]]:
    """Positions of all living units."""
    occupied: Set[Tuple[int, int]] = set()
    for player in state.players:
        for unit in player.units:
            if not unit.is_dead:
                occupied.add(tuple(unit.position))
    return occupied


def structure_blocking_cells(
    state: GameState,
    allow_cell: Optional[Tuple[int, int]] = None,
) -> Set[Tuple[int, int]]:
    """Structure tiles that block movement (except an allowed build/goal cell)."""
    blocked: Set[Tuple[int, int]] = set()
    for player in state.players:
        for structure in player.structures:
            if structure.is_dead:
                continue
            pos = tuple(structure.position)
            if allow_cell is not None and pos == allow_cell:
                continue
            blocked.add(pos)
    return blocked


def nearest_empty_cell(
    game_map: GameMap,
    target: Tuple[int, int],
    occupied: Set[Tuple[int, int]],
    structure_blocked: Optional[Set[Tuple[int, int]]] = None,
    axis_bias: Tuple[int, int] = (1, 1),
) -> Optional[Tuple[int, int]]:
    """
    Find a passable, unoccupied cell closest to *target* (BFS outward from
    target). Equidistant candidates tie-break along *axis_bias*.

    Same search is used for spawn placement, move fallbacks, harvest waiting,
    and unreachable attack approach (no elevation filter).
    """
    structure_blocked = structure_blocked or set()
    if (
        target not in occupied
        and target not in structure_blocked
        and is_passable(game_map, target[0], target[1])
    ):
        return target

    scan_key = axis_bias_key(axis_bias)

    queue: deque[Tuple[int, int]] = deque([target])
    seen: Set[Tuple[int, int]] = {target}

    while queue:
        cell = queue.popleft()
        for nxt in sorted(get_neighbors(game_map, cell[0], cell[1]), key=scan_key):
            if nxt in seen:
                continue
            seen.add(nxt)
            if (
                nxt not in occupied
                and nxt not in structure_blocked
                and is_passable(game_map, nxt[0], nxt[1])
            ):
                return nxt
            queue.append(nxt)

    return None


def placement_position(
    game_map: GameMap,
    preferred: Tuple[int, int],
    occupied: Set[Tuple[int, int]],
    structure_blocked: Optional[Set[Tuple[int, int]]] = None,
    axis_bias: Tuple[int, int] = (1, 1),
) -> Tuple[int, int]:
    """Best cell for spawning a unit (preferred if free, else nearest empty)."""
    cell = nearest_empty_cell(
        game_map, preferred, occupied, structure_blocked, axis_bias=axis_bias
    )
    return cell if cell is not None else preferred


def map_center(game_map: GameMap) -> Tuple[float, float]:
    """Geometric center of the map in cell coordinates."""
    return ((game_map.width - 1) / 2.0, (game_map.height - 1) / 2.0)


def placement_toward(
    game_map: GameMap,
    preferred: Tuple[int, int],
    occupied: Set[Tuple[int, int]],
    structure_blocked: Optional[Set[Tuple[int, int]]] = None,
    *,
    toward: Optional[Tuple[float, float]] = None,
) -> Tuple[int, int]:
    """
    Nearest empty passable cell to *preferred*, breaking ties toward *toward*.

    Default *toward* is the map center so corner bases place workers inward.
    Used for starting-worker spawn (fair under map symmetries).
    """
    structure_blocked = structure_blocked or set()
    if toward is None:
        toward = map_center(game_map)
    tx, ty = toward
    scan_key = axis_bias_key(spawn_axis_bias(game_map, preferred))

    best: Optional[Tuple[int, int]] = None
    best_key: Optional[Tuple[float, float, Tuple[int, int]]] = None
    for y in range(game_map.height):
        for x in range(game_map.width):
            cell = (x, y)
            if cell in occupied or cell in structure_blocked:
                continue
            if not is_passable(game_map, x, y):
                continue
            d_pref = float(chebyshev_distance(cell, preferred))
            d_toward = (x - tx) ** 2 + (y - ty) ** 2
            key = (d_pref, d_toward, scan_key(cell))
            if best is None or key < best_key:
                best = cell
                best_key = key
    return best if best is not None else preferred


def apply_point_transform(
    pos: Tuple[int, int],
    name: str,
    width: int,
    height: int,
) -> Tuple[int, int]:
    """Apply a named point symmetry of a rectangular map."""
    x, y = pos
    if name == "identity":
        return (x, y)
    if name == "rot180":
        return (width - 1 - x, height - 1 - y)
    if name == "flip_x":
        return (width - 1 - x, y)
    if name == "flip_y":
        return (x, height - 1 - y)
    raise ValueError(f"unknown point transform: {name}")


def infer_point_transform(
    src: Tuple[int, int],
    dst: Tuple[int, int],
    width: int,
    height: int,
) -> Optional[str]:
    """Return the transform name mapping *src* → *dst*, if it is a map symmetry."""
    for name in ("identity", "rot180", "flip_x", "flip_y"):
        if apply_point_transform(src, name, width, height) == dst:
            return name
    return None


def _manhattan(a: Tuple[int, int], b: Tuple[int, int]) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def rally_region_cells(
    game_map: GameMap,
    structure_pos: Tuple[int, int],
) -> List[Tuple[int, int]]:
    """Map cells in the 5×5 square centered on *structure_pos* (in bounds)."""
    sx, sy = structure_pos
    cells: List[Tuple[int, int]] = []
    for x in range(sx - RALLY_RADIUS, sx + RALLY_RADIUS + 1):
        for y in range(sy - RALLY_RADIUS, sy + RALLY_RADIUS + 1):
            if in_bounds(game_map, x, y):
                cells.append((x, y))
    return cells


def resolve_rally_point(
    game_map: GameMap,
    structure_pos: Tuple[int, int],
    requested: Tuple[int, int],
) -> Tuple[int, int]:
    """
    Clamp *requested* to the rally region. If outside the 5×5 square, use the
    nearest cell in that square (may be impassable).
    """
    region = rally_region_cells(game_map, structure_pos)
    if not region:
        return structure_pos
    if requested in region:
        return requested
    tie_key = axis_bias_key(spawn_axis_bias(game_map, structure_pos))
    return min(
        region,
        key=lambda cell: (
            chebyshev_distance(cell, requested),
            _manhattan(cell, requested),
            tie_key(cell),
        ),
    )


def nearest_passable_in_rally_region(
    game_map: GameMap,
    structure_pos: Tuple[int, int],
    target: Tuple[int, int],
) -> Tuple[int, int]:
    """Nearest passable cell to *target* within the rally region."""
    region = rally_region_cells(game_map, structure_pos)
    passable = [
        cell for cell in region if is_passable(game_map, cell[0], cell[1])
    ]
    if not passable:
        return resolve_rally_point(game_map, structure_pos, target)
    tie_key = axis_bias_key(spawn_axis_bias(game_map, structure_pos))
    return min(
        passable,
        key=lambda cell: (
            chebyshev_distance(cell, target),
            _manhattan(cell, target),
            tie_key(cell),
        ),
    )


def rally_placement_position(
    game_map: GameMap,
    structure_pos: Tuple[int, int],
    rally_point: Tuple[int, int],
    occupied: Set[Tuple[int, int]],
    structure_blocked: Optional[Set[Tuple[int, int]]] = None,
) -> Tuple[int, int]:
    """
    Spawn position for a unit produced with a rally point: stay within the
    rally region, preferring *rally_point* (or nearest passable tile to it).
    """
    structure_blocked = structure_blocked or set()
    resolved = resolve_rally_point(game_map, structure_pos, rally_point)
    preferred = nearest_passable_in_rally_region(game_map, structure_pos, resolved)
    region = set(rally_region_cells(game_map, structure_pos))

    if (
        preferred in region
        and preferred not in occupied
        and preferred not in structure_blocked
        and is_passable(game_map, preferred[0], preferred[1])
    ):
        return preferred

    candidates = [
        cell
        for cell in region
        if cell not in occupied
        and cell not in structure_blocked
        and is_passable(game_map, cell[0], cell[1])
    ]
    if not candidates:
        return preferred
    tie_key = axis_bias_key(spawn_axis_bias(game_map, preferred))
    return min(
        candidates,
        key=lambda cell: (chebyshev_distance(cell, preferred), tie_key(cell)),
    )


def _pathfinding_blocked(
    unit_positions: Set[Tuple[int, int]],
    structure_blocked: Set[Tuple[int, int]],
    start: Tuple[int, int],
    goal: Tuple[int, int],
    allow_goal_structure: bool,
) -> Set[Tuple[int, int]]:
    blocked = set(unit_positions) | structure_blocked
    blocked.discard(start)
    if allow_goal_structure:
        blocked.discard(goal)
    return blocked


def _advance_along_path(
    unit: Unit,
    path: List[Tuple[int, int]],
    speed: int,
    occupied: Set[Tuple[int, int]],
    goal: Tuple[int, int],
    stop_within_range: Optional[int],
    stop_min_range: int,
    range_reference: Optional[Tuple[int, int]] = None,
) -> Tuple[List[Tuple[int, int]], int]:
    """
    Move *unit* up to *speed* steps along *path* (cells after current position).
    Updates *occupied* and unit.position. Returns (unconsumed path suffix, steps taken).
    """
    steps = 0
    pos = tuple(unit.position)
    remaining = list(path)
    ref = range_reference if range_reference is not None else goal

    while remaining and steps < speed:
        nxt = remaining[0]
        if nxt in occupied:
            break

        if stop_within_range is not None:
            dist = chebyshev_distance(nxt, ref)
            if dist < stop_min_range:
                break
            if dist <= stop_within_range:
                occupied.discard(pos)
                pos = nxt
                occupied.add(pos)
                remaining.pop(0)
                steps += 1
                break

        occupied.discard(pos)
        pos = nxt
        occupied.add(pos)
        remaining.pop(0)
        steps += 1

    unit.position = pos
    return remaining, steps


def _cells_in_attack_range(
    enemy_pos: Tuple[int, int],
    min_range: int,
    max_range: int,
    game_map: GameMap,
    structure_blocked: Set[Tuple[int, int]],
) -> List[Tuple[int, int]]:
    """Passable cells from which *enemy_pos* is within [min_range, max_range]."""
    ex, ey = enemy_pos
    cells: List[Tuple[int, int]] = []
    for dy in range(-max_range, max_range + 1):
        for dx in range(-max_range, max_range + 1):
            dist = max(abs(dx), abs(dy))
            if dist < min_range or dist > max_range:
                continue
            x, y = ex + dx, ey + dy
            if (x, y) in structure_blocked:
                continue
            if is_passable(game_map, x, y):
                cells.append((x, y))
    return cells


def _find_best_reachable_attack_cell(
    game_map: GameMap,
    start: Tuple[int, int],
    enemy_pos: Tuple[int, int],
    min_range: int,
    max_range: int,
    occupied: Set[Tuple[int, int]],
    structure_blocked: Set[Tuple[int, int]],
) -> Optional[Tuple[Tuple[int, int], List[Tuple[int, int]]]]:
    """
    Return (cell, path) for the closest reachable cell in [min_range, max_range]
    of *enemy_pos*, or None if blocked.
    """
    best: Optional[Tuple[Tuple[int, int], List[Tuple[int, int]]]] = None
    best_len = float("inf")

    candidates = _cells_in_attack_range(
        enemy_pos, min_range, max_range, game_map, structure_blocked
    )
    tie_key = axis_bias_key(spawn_axis_bias(game_map, enemy_pos))
    candidates.sort(key=lambda c: (chebyshev_distance(start, c), tie_key(c)))

    for cell in candidates:
        if cell in occupied and cell != start:
            continue
        blocked = _pathfinding_blocked(occupied, structure_blocked, start, cell, False)
        path = a_star(game_map, start, cell, blocked=blocked)
        if not path or len(path) <= 1:
            continue
        if len(path) < best_len:
            best_len = len(path)
            best = (cell, path)

    return best


def _find_best_reachable_harvest_cell(
    game_map: GameMap,
    start: Tuple[int, int],
    resource_pos: Tuple[int, int],
    occupied: Set[Tuple[int, int]],
    structure_blocked: Set[Tuple[int, int]],
) -> Optional[Tuple[Tuple[int, int], List[Tuple[int, int]]]]:
    """Return (cell, path) for the closest reachable harvest-stand tile, or None."""
    best: Optional[Tuple[Tuple[int, int], List[Tuple[int, int]]]] = None
    best_len = float("inf")

    candidates = harvest_stand_cells(game_map, resource_pos, structure_blocked)
    tie_key = axis_bias_key(spawn_axis_bias(game_map, resource_pos))
    candidates.sort(key=lambda c: (chebyshev_distance(start, c), tie_key(c)))

    for cell in candidates:
        if cell in occupied and cell != start:
            continue
        blocked = _pathfinding_blocked(occupied, structure_blocked, start, cell, False)
        path = a_star(game_map, start, cell, blocked=blocked)
        if not path or len(path) <= 1:
            continue
        if len(path) < best_len:
            best_len = len(path)
            best = (cell, path)

    return best


def _greedy_approach_toward(
    unit: Unit,
    enemy_pos: Tuple[int, int],
    speed: int,
    game_map: GameMap,
    occupied: Set[Tuple[int, int]],
    structure_blocked: Set[Tuple[int, int]],
) -> int:
    """
    Move up to *speed* steps toward *enemy_pos*.

    Prefer steps that reduce Chebyshev distance. When the improving diagonal is
    blocked (classic corridor jam), allow equal-distance lateral slides that
    reduce Manhattan distance so units can peel off the diagonal.
    """
    steps = 0
    pos = tuple(unit.position)

    while steps < speed:
        current_dist = chebyshev_distance(pos, enemy_pos)
        current_man = abs(pos[0] - enemy_pos[0]) + abs(pos[1] - enemy_pos[1])
        best_nxt: Optional[Tuple[int, int]] = None
        best_key: Optional[Tuple[int, int, Tuple[int, int]]] = None
        # Anchor the coordinate tie-break at the unit's own position so
        # mirrored jams slide in mirrored directions (seat fairness).
        scan_key = axis_bias_key(spawn_axis_bias(game_map, pos))

        for nxt in get_neighbors(game_map, pos[0], pos[1]):
            if nxt in occupied or nxt in structure_blocked:
                continue
            dist = chebyshev_distance(nxt, enemy_pos)
            if dist > current_dist:
                continue
            man = abs(nxt[0] - enemy_pos[0]) + abs(nxt[1] - enemy_pos[1])
            # Prefer closer Chebyshev, then lower Manhattan (lateral unjam), then
            # stable mirror-equivariant coordinate order.
            key = (dist, man, scan_key(nxt))
            if best_key is None or key < best_key:
                best_key = key
                best_nxt = nxt

        if best_nxt is None:
            break
        # Refuse pure no-ops that neither improve Chebyshev nor Manhattan.
        if (
            chebyshev_distance(best_nxt, enemy_pos) == current_dist
            and abs(best_nxt[0] - enemy_pos[0]) + abs(best_nxt[1] - enemy_pos[1])
            >= current_man
        ):
            break

        occupied.discard(pos)
        pos = best_nxt
        occupied.add(pos)
        steps += 1

    unit.position = pos
    return steps


def _move_toward_wait_near(
    unit: Unit,
    target_pos: Tuple[int, int],
    speed: int,
    game_map: GameMap,
    occupied: Set[Tuple[int, int]],
    structure_blocked: Set[Tuple[int, int]],
) -> int:
    """
    Move toward a staging cell near *target_pos* when the ideal stand /
    attack-range tile is unavailable (congestion).

    Shared by harvest waiting and unreachable attack pursuit:
    1. Prefer the globally nearest empty cell by the target, if reachable
    2. Otherwise stage at the closest *reachable* empty cell toward the target
       (handles elevation islands sealed by friendly units). If that BFS hits
       its node budget, fall back to greedy.
    3. Last resort: greedy approach with lateral unjam
    """
    if speed <= 0:
        return 0

    pos = tuple(unit.position)
    goal: Optional[Tuple[int, int]] = None
    path: Optional[List[Tuple[int, int]]] = None

    wait = nearest_empty_cell(
        game_map,
        target_pos,
        occupied,
        structure_blocked,
        axis_bias=spawn_axis_bias(game_map, target_pos),
    )
    if wait is not None:
        if pos == wait:
            return 0
        blocked = _pathfinding_blocked(
            occupied, structure_blocked, pos, wait, False
        )
        path = a_star(game_map, pos, wait, blocked=blocked)
        if path and len(path) > 1:
            goal = wait
        else:
            path = None

    if goal is None:
        staging = closest_reachable_cell_toward(
            game_map, pos, target_pos, occupied, structure_blocked
        )
        # None => BFS node budget exceeded (or no result); same cell => already best.
        if staging is None or staging == pos:
            return _greedy_approach_toward(
                unit, target_pos, speed, game_map, occupied, structure_blocked
            )
        blocked = _pathfinding_blocked(
            occupied, structure_blocked, pos, staging, False
        )
        path = a_star(game_map, pos, staging, blocked=blocked)
        goal = staging
        if not path or len(path) <= 1:
            return _greedy_approach_toward(
                unit, target_pos, speed, game_map, occupied, structure_blocked
            )

    assert path is not None and goal is not None
    _, steps = _advance_along_path(
        unit, path[1:], speed, occupied, goal, None, 0
    )
    if steps < speed and tuple(unit.position) != goal:
        steps += _greedy_approach_toward(
            unit,
            target_pos,
            speed - steps,
            game_map,
            occupied,
            structure_blocked,
        )
    return steps


def _approach_toward_enemy(
    unit: Unit,
    enemy_pos: Tuple[int, int],
    speed: int,
    game_map: GameMap,
    occupied: Set[Tuple[int, int]],
    structure_blocked: Set[Tuple[int, int]],
) -> int:
    """
    Move toward *enemy_pos* when no attack-range cell is reachable.

    Same congestion handling as harvest: path to the nearest empty tile by the
    target, then fall back to A*/greedy toward the target itself.
    """
    return _move_toward_wait_near(
        unit, enemy_pos, speed, game_map, occupied, structure_blocked
    )


def _move_toward_harvest_wait(
    unit: Unit,
    extractor_pos: Tuple[int, int],
    speed: int,
    game_map: GameMap,
    occupied: Set[Tuple[int, int]],
    structure_blocked: Set[Tuple[int, int]],
) -> None:
    """
    Move toward an extractor when no adjacent harvest tile is free.

    Path to the nearest empty cell around the extractor and wait there until
    a 3x3-adjacent tile opens up.
    """
    _move_toward_wait_near(
        unit, extractor_pos, speed, game_map, occupied, structure_blocked
    )


def _execute_harvest_approach_intent(
    intent: _MoveIntent,
    state: GameState,
    occupied: Set[Tuple[int, int]],
) -> None:
    """Path to a free harvest-stand tile adjacent to the extractor, or wait nearby."""
    unit = intent.unit
    extractor_pos = intent.range_reference or intent.goal
    start = tuple(unit.position)
    struct_blocked = structure_blocking_cells(state)

    if is_valid_harvest_stand(state.map, start, extractor_pos):
        return

    best = _find_best_reachable_harvest_cell(
        state.map,
        start,
        extractor_pos,
        occupied,
        struct_blocked,
    )

    if best is not None:
        cell, path = best
        _, steps_used = _advance_along_path(
            unit,
            path[1:],
            intent.speed,
            occupied,
            cell,
            None,
            0,
        )
        if steps_used < intent.speed:
            if not is_valid_harvest_stand(state.map, tuple(unit.position), extractor_pos):
                _move_toward_harvest_wait(
                    unit,
                    extractor_pos,
                    intent.speed - steps_used,
                    state.map,
                    occupied,
                    struct_blocked,
                )
    else:
        _move_toward_harvest_wait(
            unit,
            extractor_pos,
            intent.speed,
            state.map,
            occupied,
            struct_blocked,
        )


def _non_attack_move_intent_for_unit(
    unit: Unit,
    player: Player,
    state: GameState,
) -> Optional[_MoveIntent]:
    """Movement intent for move/build/repair/harvest orders (not attack pursuit)."""
    order = unit.current_order
    if order is None or isinstance(order, AttackOrder):
        return None

    speed = effective_speed(unit, player)

    if isinstance(order, MoveOrder):
        return _MoveIntent(unit, player, speed, tuple(order.target))

    if isinstance(order, BuildOrder):
        if order.structure_id is not None:
            structure = state.get_structure(order.structure_id)
            if structure is None or structure.is_dead:
                unit.current_order = None
                return None
        struct_pos = tuple(order.position)
        if (
            chebyshev_distance(unit.position, struct_pos) <= 1
            and tuple(unit.position) != struct_pos
        ):
            return None
        return _MoveIntent(
            unit,
            player,
            speed,
            struct_pos,
            stop_within_range=1,
            stop_min_range=1,
            range_reference=struct_pos,
        )

    if isinstance(order, RepairOrder):
        target = state.get_structure(order.target_id)
        if target is None or target.is_dead:
            return None
        dx = abs(unit.position[0] - target.position[0])
        dy = abs(unit.position[1] - target.position[1])
        if dx <= 1 and dy <= 1:
            return None
        return _MoveIntent(unit, player, speed, tuple(target.position))

    if isinstance(order, HarvestOrder):
        if order.returning:
            cc = _nearest_cc(player, unit.position)
            if cc is None:
                return None
            goal = tuple(cc.position)
            if chebyshev_distance(unit.position, goal) <= 1:
                return None
            return _MoveIntent(unit, player, speed, goal)
        extractor = state.get_structure(order.extractor_id)
        if extractor is None or extractor.is_dead:
            return None
        ext_pos = tuple(extractor.position)
        if is_valid_harvest_stand(state.map, tuple(unit.position), ext_pos):
            return None
        return _MoveIntent(
            unit,
            player,
            speed,
            ext_pos,
            stop_within_range=1,
            stop_min_range=1,
            range_reference=ext_pos,
        )

    return None


def _attack_move_intent_for_unit(
    unit: Unit,
    player: Player,
    state: GameState,
    visible: Set[Tuple[int, int]],
) -> Optional[_MoveIntent]:
    """Movement intent for attack-order pursuit toward live or last-known target."""
    order = unit.current_order
    if not isinstance(order, AttackOrder):
        return None

    target = refresh_target(unit, player, state, visible)
    if unit.current_order is None:
        return None

    speed = effective_speed(unit, player)
    attack_range = UNIT_STATS[unit.unit_type].range
    min_range = UNIT_STATS[unit.unit_type].min_range

    if target is None:
        if order.last_seen_position is None:
            end_search(unit, player)
            return None
        # Search the tile itself, not a firing position around an unseen enemy.
        goal = _search_destination(unit, order.last_seen_position, state)
        if goal is None or goal == tuple(unit.position):
            # Do not wander away from an already-reached search destination.
            # Final visibility after all movement decides reacquisition vs loss.
            return None
        return _MoveIntent(unit, player, speed, goal, stop_within_range=0, range_reference=goal)
    goal = tuple(target.position)

    dist = chebyshev_distance(unit.position, goal)
    if min_range <= dist <= attack_range:
        return None

    return _MoveIntent(
        unit,
        player,
        speed,
        goal,
        stop_within_range=attack_range,
        stop_min_range=min_range,
        range_reference=goal,
    )


def _search_destination(
    unit: Unit, last_seen: Tuple[int, int], state: GameState,
) -> Optional[Tuple[int, int]]:
    if tuple(unit.position) == last_seen:
        return last_seen
    return closest_reachable_cell_toward(
        state.map, tuple(unit.position), last_seen, unit_occupancy(state),
        structure_blocking_cells(state), max_nodes=state.map.width * state.map.height,
        prefer_shortest_path=True,
    )


def _nearest_cc(player: Player, position: Tuple[int, int]) -> Optional[Structure]:
    from textcraft.config.game_config import StructureType

    best: Optional[Structure] = None
    best_dist = float("inf")
    for structure in player.structures:
        if (
            not structure.is_dead
            and structure.is_complete
            and structure.structure_type == StructureType.COMMAND_CENTER
        ):
            dist = chebyshev_distance(position, structure.position)
            if dist < best_dist:
                best_dist = dist
                best = structure
    return best


def _execute_attack_move_intent(
    intent: _MoveIntent,
    state: GameState,
    occupied: Set[Tuple[int, int]],
) -> bool:
    """
    Execute attack-order pursuit movement.

    Returns True when no attack-range cell is pathable (target unreachable).
    The unit still moves as close as possible toward the target.
    """
    unit = intent.unit
    enemy_pos = intent.range_reference or intent.goal
    start = tuple(unit.position)
    struct_blocked = structure_blocking_cells(state)
    if isinstance(unit.current_order, BuildOrder):
        # Even before placement, builders path around (not through) the site.
        struct_blocked.add(enemy_pos)

    best = _find_best_reachable_attack_cell(
        state.map,
        start,
        enemy_pos,
        intent.stop_min_range,
        intent.stop_within_range or 0,
        occupied,
        struct_blocked,
    )
    unreachable = best is None

    if best is not None:
        cell, path = best
        _, steps_used = _advance_along_path(
            unit,
            path[1:],
            intent.speed,
            occupied,
            cell,
            intent.stop_within_range,
            intent.stop_min_range,
            enemy_pos,
        )
        if steps_used < intent.speed:
            remaining = intent.speed - steps_used
            dist = chebyshev_distance(unit.position, enemy_pos)
            in_range = (
                intent.stop_min_range <= dist <= (intent.stop_within_range or 0)
            )
            if not in_range:
                _approach_toward_enemy(
                    unit, enemy_pos, remaining, state.map, occupied, struct_blocked
                )
    else:
        _approach_toward_enemy(
            unit, enemy_pos, intent.speed, state.map, occupied, struct_blocked
        )

    return unreachable


def _execute_move_intent(
    intent: _MoveIntent,
    state: GameState,
    occupied: Set[Tuple[int, int]],
    rng: random.Random,
) -> None:
    unit = intent.unit
    goal = intent.goal
    start = tuple(unit.position)

    struct_blocked = structure_blocking_cells(
        state,
        allow_cell=goal if intent.allow_goal_structure else None,
    )
    blocked = _pathfinding_blocked(
        occupied, struct_blocked, start, goal, intent.allow_goal_structure
    )

    path = a_star(state.map, start, goal, blocked=blocked)
    if not path or len(path) <= 1:
        alt = nearest_empty_cell(
            state.map,
            goal,
            occupied,
            struct_blocked,
            axis_bias=spawn_axis_bias(state.map, goal),
        )
        if alt is None or alt == start:
            return
        blocked = _pathfinding_blocked(
            occupied, struct_blocked, start, alt, intent.allow_goal_structure
        )
        path = a_star(state.map, start, alt, blocked=blocked)
        if not path or len(path) <= 1:
            return
        goal = alt

    remaining, steps_used = _advance_along_path(
        unit,
        path[1:],
        intent.speed,
        occupied,
        goal,
        intent.stop_within_range,
        intent.stop_min_range,
    )

    # Blocked short of goal — step toward nearest empty cell near goal if speed remains.
    if tuple(unit.position) != goal and steps_used < intent.speed:
        alt = nearest_empty_cell(
            state.map,
            goal,
            occupied,
            struct_blocked,
            axis_bias=spawn_axis_bias(state.map, goal),
        )
        if alt is not None and alt != tuple(unit.position):
            blocked = _pathfinding_blocked(
                occupied, struct_blocked, tuple(unit.position), alt, False
            )
            alt_path = a_star(state.map, tuple(unit.position), alt, blocked=blocked)
            if alt_path and len(alt_path) > 1:
                _advance_along_path(
                    unit,
                    alt_path[1:],
                    intent.speed - steps_used,
                    occupied,
                    alt,
                    None,
                    0,
                )

    # Clear move order when destination reached (plain MoveOrder only).
    order = unit.current_order
    if isinstance(order, MoveOrder) and tuple(unit.position) == tuple(order.target):
        unit.current_order = None
    elif isinstance(order, MoveOrder) and not remaining:
        if tuple(unit.position) == tuple(order.target):
            unit.current_order = None


def _resolve_intents(
    intents: List[_MoveIntent],
    state: GameState,
    occupied: Set[Tuple[int, int]],
    rng: random.Random,
) -> Tuple[List[Tuple[str, Tuple[int, int], Tuple[int, int]]], List[_MoveIntent]]:
    """Execute movement intents in descending speed order."""
    speed_groups: dict[int, List[_MoveIntent]] = {}
    for intent in intents:
        speed_groups.setdefault(intent.speed, []).append(intent)

    moves_record: List[Tuple[str, Tuple[int, int], Tuple[int, int]]] = []
    unreachable_intents: List[_MoveIntent] = []

    for speed in sorted(speed_groups.keys(), reverse=True):
        group = speed_groups[speed]
        rng.shuffle(group)
        for intent in group:
            if intent.unit.current_order is None:
                continue
            start_pos = tuple(intent.unit.position)
            if intent.stop_within_range is not None:
                order = intent.unit.current_order
                if isinstance(order, HarvestOrder) and not order.returning:
                    _execute_harvest_approach_intent(intent, state, occupied)
                elif _execute_attack_move_intent(intent, state, occupied):
                    unreachable_intents.append(intent)
            else:
                _execute_move_intent(intent, state, occupied, rng)
            end_pos = tuple(intent.unit.position)
            if end_pos != start_pos:
                moves_record.append((intent.unit.id, start_pos, end_pos))
            if isinstance(intent.unit.current_order, BuildOrder):
                from textcraft.engine.orders import place_build_foundation

                place_build_foundation(intent.unit, intent.player, state)

    return moves_record, unreachable_intents


def resolve_non_attack_movement(
    state: GameState, rng: random.Random
) -> List[Tuple[str, Tuple[int, int], Tuple[int, int]]]:
    """
    Resolve move/build/repair/harvest movement (first movement phase).

    Units that move in this phase are marked in ``acted_unit_ids`` and cannot
    attack or harvest on the same tick. Builders may place a foundation on arrival,
    but construction work is resolved separately before movement.
    """
    occupied = unit_occupancy(state)
    intents: List[_MoveIntent] = []

    for player in state.players:
        for unit in player.units:
            if unit.is_dead:
                continue
            if isinstance(unit.current_order, BuildOrder):
                from textcraft.engine.orders import place_build_foundation

                place_build_foundation(unit, player, state)
            intent = _non_attack_move_intent_for_unit(unit, player, state)
            if intent is not None:
                intents.append(intent)

    return _resolve_intents(intents, state, occupied, rng)[0]


def _alert_attack_unreachable(player: Player, unit: Unit, target_id: str) -> None:
    player.alerts.append(
        Alert(
            alert_type=AlertType.ATTACK_TARGET_UNREACHABLE,
            message=(
                f"Unit {unit.id} cannot reach attack target {target_id} "
                f"(path blocked — moving as close as possible)"
            ),
            position=unit.position,
        )
    )


def resolve_attack_movement(
    state: GameState, rng: random.Random
) -> List[Tuple[str, Tuple[int, int], Tuple[int, int]]]:
    """
    Resolve attack-order pursuit movement (second movement phase).

    Units may attack on the same tick after moving in this phase if their
    ordered target is in range after the move.
    """
    occupied = unit_occupancy(state)
    intents: List[_MoveIntent] = []
    visible_by_player = {
        player.id: compute_visible_cells(player, state.map, state)
        for player in state.players
    }

    for player in state.players:
        visible = visible_by_player[player.id]
        for unit in player.units:
            if unit.is_dead:
                continue
            intent = _attack_move_intent_for_unit(unit, player, state, visible)
            if intent is not None:
                intents.append(intent)

    moves, unreachable = _resolve_intents(intents, state, occupied, rng)
    for intent in unreachable:
        order = intent.unit.current_order
        if isinstance(order, AttackOrder) and not order.searching:
            _alert_attack_unreachable(intent.player, intent.unit, order.target_id)
    # All movement has finished. Reacquisition takes priority over ending a search.
    for player in state.players:
        visible = compute_visible_cells(player, state.map, state)
        for unit in player.units:
            order = unit.current_order
            if unit.is_dead or not isinstance(order, AttackOrder):
                continue
            refresh_target(unit, player, state, visible)
            if unit.current_order is order and order.searching and order.last_seen_position is not None:
                destination = _search_destination(unit, order.last_seen_position, state)
                if destination == tuple(unit.position):
                    end_search(unit, player)
    return moves


def resolve_movement(
    state: GameState, rng: random.Random
) -> List[Tuple[str, Tuple[int, int], Tuple[int, int]]]:
    """Resolve all unit movement for this tick (both phases)."""
    moves: List[Tuple[str, Tuple[int, int], Tuple[int, int]]] = []
    moves.extend(resolve_non_attack_movement(state, rng))
    moves.extend(resolve_attack_movement(state, rng))
    return moves


def resolve_repair_adjacent(state: GameState) -> None:
    """Repair structures when worker is already adjacent (no movement)."""
    from textcraft.config.game_config import (
        AlertType,
        WORKER_REPAIR_COST_PER_TICK,
        WORKER_REPAIR_RATE,
    )
    from textcraft.engine.entities import Alert

    for player in state.players:
        alerted_structs: set[str] = set()
        for unit in player.units:
            if unit.is_dead:
                continue
            if not isinstance(unit.current_order, RepairOrder):
                continue
            target = state.get_structure(unit.current_order.target_id)
            if target is None or target.is_dead:
                unit.current_order = None
                continue
            dx = abs(unit.position[0] - target.position[0])
            dy = abs(unit.position[1] - target.position[1])
            if dx <= 1 and dy <= 1 and target.hp < target.max_hp:
                if player.resources < WORKER_REPAIR_COST_PER_TICK:
                    if target.id not in alerted_structs:
                        player.alerts.append(
                            Alert(
                                alert_type=AlertType.REPAIR_STALLED_NO_RESOURCES,
                                message=(
                                    f"repair {target.id} stalled — insufficient resources "
                                    f"(need {WORKER_REPAIR_COST_PER_TICK}/tick)"
                                ),
                                position=target.position,
                            )
                        )
                        alerted_structs.add(target.id)
                    continue
                player.resources -= WORKER_REPAIR_COST_PER_TICK
                target.hp = min(target.hp + WORKER_REPAIR_RATE, target.max_hp)
                state.acted_unit_ids.add(unit.id)
