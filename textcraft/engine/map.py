"""Map loading, terrain queries, and A* pathfinding."""

from __future__ import annotations

import heapq
import uuid
from collections import deque
from typing import Any, Dict, List, Optional, Set, Tuple

from textcraft.config.game_config import TERRAIN_CHARS, TerrainType, UnitType
from textcraft.engine.entities import GameMap, ResourceNode


# ---------------------------------------------------------------------------
# Map loading
# ---------------------------------------------------------------------------

def load_map_from_dict(data: Dict[str, Any]) -> GameMap:
    """Load a GameMap from the JSON-derived dict format defined in the spec."""
    width, height = data["size"]
    terrain_rows: List[List[TerrainType]] = []
    for row_str in data["terrain"]:
        row: List[TerrainType] = []
        for ch in row_str:
            row.append(TERRAIN_CHARS.get(ch, TerrainType.OPEN))
        terrain_rows.append(row)

    resource_nodes = [
        ResourceNode(
            id=rn.get("id") or uuid.uuid4().hex[:8],
            position=tuple(rn["position"]),
            reserve=rn["reserve"],
            max_reserve=rn.get("max_reserve", rn["reserve"]),
        )
        for rn in data.get("resource_nodes", [])
    ]

    start_positions = [tuple(p) for p in data.get("start_positions", [])]

    # Optional win condition and starting config
    win_condition = data.get("win_condition", "command_center_destruction")
    starting_resources = data.get("starting_resources")

    # Optional explicit starting units (for skirmish maps)
    raw_starting_units = data.get("starting_units", {})
    starting_units: Dict[int, List[Dict[str, Any]]] = {}
    for key, units in raw_starting_units.items():
        try:
            pid = int(key)
        except (TypeError, ValueError):
            continue
        parsed: List[Dict[str, Any]] = []
        for u in units:
            try:
                ut = UnitType(u["type"])
                pos = tuple(u["pos"])
            except Exception:
                continue
            parsed.append({"type": ut, "pos": pos})
        if parsed:
            starting_units[pid] = parsed

    raw_teams = data.get("teams", [])
    teams: List[List[int]] = []
    for team in raw_teams:
        try:
            members = [int(pid) for pid in team]
        except (TypeError, ValueError):
            continue
        if members:
            teams.append(members)

    return GameMap(
        name=data.get("name", "unnamed"),
        width=width,
        height=height,
        terrain=terrain_rows,
        resource_nodes=resource_nodes,
        start_positions=start_positions,
        win_condition=win_condition,
        starting_resources=starting_resources,
        starting_units=starting_units,
        teams=teams,
    )


# ---------------------------------------------------------------------------
# Terrain queries
# ---------------------------------------------------------------------------

def in_bounds(game_map: GameMap, x: int, y: int) -> bool:
    return 0 <= x < game_map.width and 0 <= y < game_map.height


def get_terrain(game_map: GameMap, x: int, y: int) -> TerrainType:
    if not in_bounds(game_map, x, y):
        return TerrainType.IMPASSABLE
    return game_map.terrain[y][x]


def is_passable(game_map: GameMap, x: int, y: int) -> bool:
    t = get_terrain(game_map, x, y)
    return t not in (
        TerrainType.IMPASSABLE,
        TerrainType.RESOURCE_LOW,
        TerrainType.RESOURCE_HIGH,
    )


def is_resource_tile_low(game_map: GameMap, x: int, y: int) -> bool:
    return get_terrain(game_map, x, y) == TerrainType.RESOURCE_LOW


def is_resource_tile_high(game_map: GameMap, x: int, y: int) -> bool:
    return get_terrain(game_map, x, y) == TerrainType.RESOURCE_HIGH


def is_resource_tile(game_map: GameMap, x: int, y: int) -> bool:
    t = get_terrain(game_map, x, y)
    return t in (TerrainType.RESOURCE_LOW, TerrainType.RESOURCE_HIGH)


def is_high_ground(game_map: GameMap, x: int, y: int) -> bool:
    """Elevation, independent of whether the cell is walkable."""
    return get_terrain(game_map, x, y) in (TerrainType.HIGH_GROUND, TerrainType.RESOURCE_HIGH)


def is_ramp(game_map: GameMap, x: int, y: int) -> bool:
    return get_terrain(game_map, x, y) == TerrainType.RAMP


def is_low_ground(game_map: GameMap, x: int, y: int) -> bool:
    t = get_terrain(game_map, x, y)
    return t not in (TerrainType.HIGH_GROUND, TerrainType.RESOURCE_HIGH, TerrainType.RAMP, TerrainType.IMPASSABLE)


def worker_on_matching_resource_elevation(
    game_map: GameMap,
    worker_pos: Tuple[int, int],
    resource_pos: Tuple[int, int],
) -> bool:
    """True when worker elevation matches the resource tile at *resource_pos*."""
    rt = get_terrain(game_map, resource_pos[0], resource_pos[1])
    if rt == TerrainType.RESOURCE_HIGH:
        return is_high_ground(game_map, worker_pos[0], worker_pos[1])
    if rt == TerrainType.RESOURCE_LOW:
        return is_low_ground(game_map, worker_pos[0], worker_pos[1])
    return False


def is_valid_harvest_stand(
    game_map: GameMap,
    worker_pos: Tuple[int, int],
    resource_pos: Tuple[int, int],
) -> bool:
    """True when *worker_pos* is adjacent to the extractor and on matching elevation."""
    if worker_pos == resource_pos:
        return False
    if chebyshev_distance(worker_pos, resource_pos) > 1:
        return False
    return worker_on_matching_resource_elevation(game_map, worker_pos, resource_pos)


def harvest_stand_cells(
    game_map: GameMap,
    resource_pos: Tuple[int, int],
    structure_blocked: Optional[Set[Tuple[int, int]]] = None,
) -> List[Tuple[int, int]]:
    """Passable cells adjacent to *resource_pos* where a worker can harvest."""
    structure_blocked = structure_blocked or set()
    cells: List[Tuple[int, int]] = []
    for pos in adjacent_passable_cells(game_map, resource_pos):
        if pos in structure_blocked:
            continue
        if is_valid_harvest_stand(game_map, pos, resource_pos):
            cells.append(pos)
    return cells


def spawn_axis_bias(
    game_map: GameMap, pos: Tuple[int, int]
) -> Tuple[int, int]:
    """Per-axis tie-break direction anchored at *pos*.

    +1 prefers low coordinates on that axis, -1 prefers high ones, chosen by
    which half of the map *pos* sits in. On 180°-symmetric maps this makes
    equidistant tie-breaks exact mirrors between the two players instead of
    both resolving toward the global top-left (a seat bias: P1's ties resolve
    into its own corner, P2's toward the map center).
    """
    bx = 1 if pos[0] <= (game_map.width - 1) / 2 else -1
    by = 1 if pos[1] <= (game_map.height - 1) / 2 else -1
    return (bx, by)


def axis_bias_key(bias: Tuple[int, int]):
    """Sort key ordering cells along *bias* (see ``spawn_axis_bias``)."""
    def key(cell: Tuple[int, int]) -> Tuple[int, int]:
        return (bias[0] * cell[0], bias[1] * cell[1])
    return key


def nearest_harvest_wait_cell(
    game_map: GameMap,
    resource_pos: Tuple[int, int],
    occupied: Set[Tuple[int, int]],
    structure_blocked: Optional[Set[Tuple[int, int]]] = None,
) -> Optional[Tuple[int, int]]:
    """
    Nearest passable, unoccupied cell to *resource_pos* (BFS outward).

    Used when all harvest-stand tiles adjacent to the extractor are blocked.
    No elevation filter — any empty reachable neighbor ring is acceptable.
    """
    structure_blocked = structure_blocked or set()
    scan_key = axis_bias_key(spawn_axis_bias(game_map, resource_pos))
    if (
        resource_pos not in occupied
        and resource_pos not in structure_blocked
        and is_passable(game_map, resource_pos[0], resource_pos[1])
    ):
        return resource_pos

    queue: deque[Tuple[int, int]] = deque([resource_pos])
    seen: Set[Tuple[int, int]] = {resource_pos}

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


# Deterministic cap on staging BFS expansions (not wall-clock — keeps replays stable).
# ~2× a fully open 32×32 passable interior; larger maps abort to greedy instead of
# flooding the whole component every jammed unit-tick.
STAGING_BFS_MAX_NODES = 2048


def closest_reachable_cell_toward(
    game_map: GameMap,
    start: Tuple[int, int],
    target: Tuple[int, int],
    occupied: Set[Tuple[int, int]],
    structure_blocked: Optional[Set[Tuple[int, int]]] = None,
    *,
    max_nodes: int = STAGING_BFS_MAX_NODES,
    prefer_shortest_path: bool = False,
) -> Optional[Tuple[int, int]]:
    """
    Empty (or *start*) cell reachable from *start* that minimizes Chebyshev
    distance to *target*.

    Walkability respects elevation via ``get_neighbors`` and treats other units /
    structures as hard blockers. Use when the globally nearest empty tile by the
    target sits on an unreachable component (e.g. high ground sealed by friendlies).
    With ``prefer_shortest_path``, equal-distance cells favor fewer path steps,
    then the deterministic mirrored neighbor order. This lets a search stop at
    its nearest reachable boundary instead of sliding along an equally near wall.

    If more than *max_nodes* cells are expanded, returns ``None`` so the caller can
    fall back to greedy movement instead of finishing a huge flood-fill.
    """
    structure_blocked = structure_blocked or set()
    scan_key = axis_bias_key(spawn_axis_bias(game_map, target))
    queue: deque[Tuple[int, int]] = deque([start])
    seen: Set[Tuple[int, int]] = {start}
    best: Optional[Tuple[int, int]] = start
    best_dist = chebyshev_distance(start, target)
    expanded = 0

    while queue:
        cell = queue.popleft()
        expanded += 1
        if expanded > max_nodes:
            return None
        neighbors = get_neighbors(game_map, cell[0], cell[1])
        if prefer_shortest_path:
            neighbors = sorted(neighbors, key=scan_key)
        for nxt in neighbors:
            if nxt in seen:
                continue
            if nxt in structure_blocked:
                continue
            if nxt in occupied and nxt != start:
                continue
            if not is_passable(game_map, nxt[0], nxt[1]):
                continue
            seen.add(nxt)
            queue.append(nxt)
            dist = chebyshev_distance(nxt, target)
            if prefer_shortest_path and dist == 0:
                return nxt  # Exact destination found; no full-map flood needed.
            if dist < best_dist or (
                dist == best_dist and not prefer_shortest_path
                and (best is None or scan_key(nxt) < scan_key(best))
            ):
                best_dist = dist
                best = nxt

    return best


def is_cell_empty(
    game_state,
    position: Tuple[int, int],
    *,
    ignore_structure_id: str | None = None,
) -> bool:
    """Return True when no living unit or structure occupies *position*."""
    for player in game_state.players:
        for unit in player.units:
            if not unit.is_dead and tuple(unit.position) == position:
                return False
        for structure in player.structures:
            if structure.is_dead:
                continue
            if ignore_structure_id and structure.id == ignore_structure_id:
                continue
            if tuple(structure.position) == position:
                return False
    return True


# ---------------------------------------------------------------------------
# Distance helpers
# ---------------------------------------------------------------------------

def chebyshev_distance(a: Tuple[int, int], b: Tuple[int, int]) -> int:
    """Chebyshev (chessboard) distance — used for range and vision."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def manhattan_distance(a: Tuple[int, int], b: Tuple[int, int]) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


# ---------------------------------------------------------------------------
# Neighbors (8-connected, respecting terrain)
# ---------------------------------------------------------------------------

_DIRS = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def _can_move(game_map: GameMap, fx: int, fy: int, tx: int, ty: int) -> bool:
    """Check if movement from (fx,fy) to (tx,ty) is legal."""
    if not is_passable(game_map, tx, ty):
        return False

    from_terrain = get_terrain(game_map, fx, fy)
    to_terrain = get_terrain(game_map, tx, ty)

    # Moving onto high ground requires being on ramp or high ground
    if to_terrain == TerrainType.HIGH_GROUND:
        if from_terrain not in (TerrainType.HIGH_GROUND, TerrainType.RAMP):
            return False

    # Moving off high ground requires going to ramp or high ground
    if from_terrain == TerrainType.HIGH_GROUND:
        if to_terrain not in (TerrainType.HIGH_GROUND, TerrainType.RAMP):
            return False

    return True


def get_neighbors(
    game_map: GameMap, x: int, y: int
) -> List[Tuple[int, int]]:
    """Return passable neighbors respecting elevation rules."""
    result: List[Tuple[int, int]] = []
    for dx, dy in _DIRS:
        nx, ny = x + dx, y + dy
        if in_bounds(game_map, nx, ny) and _can_move(game_map, x, y, nx, ny):
            result.append((nx, ny))
    return result


# ---------------------------------------------------------------------------
# A* pathfinding
# ---------------------------------------------------------------------------

def a_star(
    game_map: GameMap,
    start: Tuple[int, int],
    goal: Tuple[int, int],
    blocked: Optional[Set[Tuple[int, int]]] = None,
) -> List[Tuple[int, int]]:
    """
    A* pathfinding on the grid.

    Returns the path as a list of (x,y) positions from start to goal
    (inclusive of both). Returns an empty list if no path exists.

    *blocked* is an optional set of positions to treat as impassable
    (e.g. occupied by structures).
    """
    if start == goal:
        return [start]

    if not is_passable(game_map, goal[0], goal[1]):
        return []

    if blocked and goal in blocked:
        return []

    # Equal-f ties break on smaller Chebyshev h, then smaller Manhattan
    # distance to the goal (a true beeline: Chebyshev alone leaves diagonal
    # "bulges" tied), then along the start-anchored axis bias so mirrored
    # queries expand mirrored frontiers (seat fairness on symmetric maps).
    scan_key = axis_bias_key(spawn_axis_bias(game_map, start))

    def h_scores(pos: Tuple[int, int]) -> Tuple[int, int]:
        dx, dy = abs(pos[0] - goal[0]), abs(pos[1] - goal[1])
        return (max(dx, dy), dx + dy)

    # (f_score, h_cheb, h_manhattan, tie_key, pos)
    open_set: List[
        Tuple[int, int, int, Tuple[int, int], Tuple[int, int]]
    ] = []
    h_start, man_start = h_scores(start)
    heapq.heappush(open_set, (h_start, h_start, man_start, scan_key(start), start))

    came_from: Dict[Tuple[int, int], Tuple[int, int]] = {}
    g_score: Dict[Tuple[int, int], int] = {start: 0}

    while open_set:
        _, _, _, _, current = heapq.heappop(open_set)

        if current == goal:
            # Reconstruct path
            path: List[Tuple[int, int]] = [current]
            while current in came_from:
                current = came_from[current]
                path.append(current)
            path.reverse()
            return path

        for neighbor in get_neighbors(game_map, current[0], current[1]):
            if blocked and neighbor in blocked:
                continue
            tentative_g = g_score[current] + 1
            if tentative_g < g_score.get(neighbor, float("inf")):
                came_from[neighbor] = current
                g_score[neighbor] = tentative_g
                h, man = h_scores(neighbor)
                heapq.heappush(
                    open_set,
                    (tentative_g + h, h, man, scan_key(neighbor), neighbor),
                )

    return []  # No path found


def adjacent_passable_cells(
    game_map: GameMap, center: Tuple[int, int]
) -> List[Tuple[int, int]]:
    """Passable cells adjacent to *center* (8-connected)."""
    cells: List[Tuple[int, int]] = []
    cx, cy = center
    for dx, dy in _DIRS:
        nx, ny = cx + dx, cy + dy
        if in_bounds(game_map, nx, ny) and is_passable(game_map, nx, ny):
            cells.append((nx, ny))
    return cells


def can_reach_position(
    game_map: GameMap,
    start: Tuple[int, int],
    goal: Tuple[int, int],
    *,
    blocked: Optional[Set[Tuple[int, int]]] = None,
) -> bool:
    """True if *start* can path to *goal*, or to a passable cell adjacent to it."""
    if is_passable(game_map, goal[0], goal[1]):
        return bool(a_star(game_map, start, goal, blocked=blocked))
    for adj in adjacent_passable_cells(game_map, goal):
        if a_star(game_map, start, adj, blocked=blocked):
            return True
    return False


def adjacent_to_ramp(game_map: GameMap, x: int, y: int) -> bool:
    """Check if position (x,y) is adjacent (8-connected) to a ramp tile."""
    for dx, dy in _DIRS:
        nx, ny = x + dx, y + dy
        if in_bounds(game_map, nx, ny) and is_ramp(game_map, nx, ny):
            return True
    return False
