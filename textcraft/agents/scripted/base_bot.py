"""Shared helpers for deterministic scripted bots."""

from __future__ import annotations

import random
from abc import abstractmethod
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from textcraft.agents.base import ScriptedAgent
from textcraft.config.game_config import (
    ORBITAL_STRIKE_COST,
    PRODUCTION_MAP,
    STRUCTURE_STATS,
    UNIT_PREREQUISITES,
    UNIT_STATS,
    UPGRADE_COST,
    UPGRADE_STRUCTURE,
    StructureType,
    UnitType,
    UpgradeType,
)
from textcraft.engine.orders import reservation_key
from textcraft.engine.entities import (
    AttackOrder,
    BuildOrder,
    EntitySnapshot,
    GameState,
    HarvestOrder,
    Player,
    ResourceNode,
    Structure,
    Unit,
)
from textcraft.engine.teams import enemy_player_ids, is_enemy
from textcraft.engine.map import (
    a_star,
    can_reach_position,
    chebyshev_distance,
    in_bounds,
    is_cell_empty,
    is_passable,
    is_resource_tile,
    spawn_axis_bias,
)


OrderDict = Dict[str, Any]
Position = Tuple[int, int]


class ScriptedBot(ScriptedAgent):
    """Base class for scripted bots with legal-order helper methods.

    Subclasses implement :meth:`plan_orders` and use the helper methods to
    reserve resources and avoid assigning two orders to the same unit in one
    tick.
    """

    name = "scripted"

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)
        self._orders: List[OrderDict] = []
        self._ordered_unit_ids: set[str] = set()
        self._available_resources = 0
        self._planned_unit_counts: Dict[UnitType, int] = {}
        self._planned_structure_counts: Dict[StructureType, int] = {}
        self._planned_structure_positions: set[Position] = set()
        self._state: Optional[GameState] = None
        self._player: Optional[Player] = None

    def get_orders(self, game_state: GameState, player_id: int) -> List[OrderDict]:
        player = game_state.get_player(player_id)
        self._orders = []
        self._ordered_unit_ids = set()
        self._available_resources = player.resources
        self._planned_unit_counts = {}
        self._planned_structure_counts = {}
        self._planned_structure_positions = set()
        self._state = game_state
        self._player = player

        # Pending foundations are real plans: count them so the next bot turn does
        # not assign another worker to a duplicate site. Orders accepted by the
        # engine already reserved (deducted) their cost; budget only for pending
        # sites without a reservation (e.g. hand-built states).
        pending = {
            (u.current_order.structure_type, u.current_order.position)
            for u in player.units
            if not u.is_dead and isinstance(u.current_order, BuildOrder)
            and u.current_order.structure_id is None
        }
        for kind, position in pending:
            self._planned_structure_counts[kind] = self._planned_structure_counts.get(kind, 0) + 1
            self._planned_structure_positions.add(position)
            if reservation_key(kind, position) not in player.build_reservations:
                self._available_resources -= STRUCTURE_STATS[kind].cost
        self._available_resources = max(0, self._available_resources)

        try:
            self.plan_orders(game_state, player)
            return list(self._orders)
        finally:
            self._state = None
            self._player = None

    @abstractmethod
    def plan_orders(self, game_state: GameState, player: Player) -> None:
        """Append this tick's orders using helper methods."""
        ...

    # ------------------------------------------------------------------
    # Turn context and resources
    # ------------------------------------------------------------------

    @property
    def available_resources(self) -> int:
        return self._available_resources

    def _context(self) -> Tuple[GameState, Player]:
        if self._state is None or self._player is None:
            raise RuntimeError("scripted bot helpers require an active turn")
        return self._state, self._player

    def _reserve_resources(self, cost: int) -> bool:
        if cost > self._available_resources:
            return False
        self._available_resources -= cost
        return True

    # ------------------------------------------------------------------
    # Selectors
    # ------------------------------------------------------------------

    def own_units(
        self,
        unit_type: Optional[UnitType] = None,
        *,
        idle_only: bool = False,
        player: Optional[Player] = None,
    ) -> List[Unit]:
        _, current_player = self._context()
        owner = player or current_player
        units = [
            u for u in owner.units
            if not u.is_dead
            and (unit_type is None or u.unit_type == unit_type)
        ]
        if idle_only:
            units = [
                u for u in units
                if u.current_order is None
                and u.id not in self._ordered_unit_ids
                and u.carrying == 0
            ]
        return sorted(units, key=lambda u: (*self._frame_key(u.position), u.id))

    def idle_workers(self) -> List[Unit]:
        return self.own_units(UnitType.WORKER, idle_only=True)

    def workers_for_build(
        self,
        *,
        allow_harvest_pull: bool = False,
    ) -> List[Unit]:
        """Return workers suitable for construction, preferring idle workers."""
        workers = self.idle_workers()
        if not allow_harvest_pull:
            return workers

        harvesting_workers = [
            u for u in self.own_units(UnitType.WORKER)
            if u.id not in self._ordered_unit_ids
            and u.carrying == 0
            and isinstance(u.current_order, HarvestOrder)
        ]
        return workers + harvesting_workers

    def combat_units(self, *, idle_only: bool = False) -> List[Unit]:
        """Standing army, excluding workers reserved for the economy."""
        return [
            u for u in self.own_units(idle_only=idle_only)
            if u.unit_type != UnitType.WORKER and UNIT_STATS[u.unit_type].can_attack
        ]

    def _has_live_attack_order(self, unit: Unit) -> bool:
        """Return whether a unit is already attacking a living target."""
        if not isinstance(unit.current_order, AttackOrder):
            return False

        state, player = self._context()
        target = (
            state.get_unit(unit.current_order.target_id)
            or state.get_structure(unit.current_order.target_id)
        )
        return (
            target is not None
            and not target.is_dead
            and is_enemy(state, player.id, getattr(target, "owner", player.id))
        )

    def own_structures(
        self,
        structure_type: Optional[StructureType] = None,
        *,
        completed: Optional[bool] = None,
        player: Optional[Player] = None,
    ) -> List[Structure]:
        _, current_player = self._context()
        owner = player or current_player
        structures = [
            s for s in owner.structures
            if not s.is_dead
            and (structure_type is None or s.structure_type == structure_type)
            and (completed is None or s.is_complete == completed)
        ]
        return sorted(structures, key=lambda s: (*self._frame_key(s.position), s.id))

    def completed_structures(
        self, structure_type: StructureType
    ) -> List[Structure]:
        return self.own_structures(structure_type, completed=True)

    def structure_count(
        self,
        structure_type: StructureType,
        *,
        include_incomplete: bool = True,
        include_planned: bool = True,
    ) -> int:
        completed = None if include_incomplete else True
        count = len(self.own_structures(structure_type, completed=completed))
        if include_incomplete and include_planned:
            count += self._planned_structure_counts.get(structure_type, 0)
        return count

    def queued_unit_count(self, unit_type: UnitType) -> int:
        _, player = self._context()
        return sum(
            1
            for structure in player.structures
            if not structure.is_dead
            for item in structure.production_queue
            if item.unit_type == unit_type
        )

    def unit_count(
        self,
        unit_type: UnitType,
        *,
        include_queued: bool = True,
        include_planned: bool = True,
    ) -> int:
        count = len(self.own_units(unit_type))
        if include_queued:
            count += self.queued_unit_count(unit_type)
        if include_planned:
            count += self._planned_unit_counts.get(unit_type, 0)
        return count

    def enemy_player(self) -> Optional[Player]:
        """Return a representative enemy player (first enemy)."""
        state, player = self._context()
        for pid in enemy_player_ids(state, player.id):
            return state.get_player(pid)
        return None

    def enemy_players(self) -> List[Player]:
        state, player = self._context()
        return [state.get_player(pid) for pid in enemy_player_ids(state, player.id)]

    def main_cc(self, player: Optional[Player] = None) -> Optional[Structure]:
        _, current_player = self._context()
        owner = player or current_player
        ccs = self.own_structures(
            StructureType.COMMAND_CENTER,
            completed=True,
            player=owner,
        )
        return ccs[0] if ccs else None

    def command_centers(
        self,
        *,
        completed: Optional[bool] = True,
        player: Optional[Player] = None,
    ) -> List[Structure]:
        """All living command centers (optionally only completed)."""
        return self.own_structures(
            StructureType.COMMAND_CENTER,
            completed=completed,
            player=player,
        )

    def home_centroid(self) -> Position:
        """Average position of all completed CCs (falls back to ``home_position``)."""
        ccs = self.command_centers(completed=True)
        if not ccs:
            return self.home_position()
        if len(ccs) == 1:
            return ccs[0].position
        pts = [self._to_frame(cc.position) for cc in ccs]  # floor in the own frame: mirrored seats agree
        x = sum(p[0] for p in pts) // len(pts)
        y = sum(p[1] for p in pts) // len(pts)
        return self.nearest_passable_to(self._to_frame((x, y)), reachable_from=ccs[0].position)

    def nearest_command_center(
        self,
        position: Position,
        *,
        completed: Optional[bool] = True,
    ) -> Optional[Structure]:
        ccs = self.command_centers(completed=completed)
        if not ccs:
            return None
        return min(
            ccs,
            key=lambda cc: (
                chebyshev_distance(position, cc.position),
                cc.id,
            ),
        )

    def ensure_structures_near_each_cc(
        self,
        structure_type: StructureType,
        per_cc: int = 1,
        *,
        max_radius: int = 6,
        allow_harvest_pull: bool = False,
    ) -> bool:
        """Build up to *per_cc* of *structure_type* anchored at each completed CC."""
        made_order = False
        for cc in self.command_centers(completed=True):
            while True:
                nearby_live = sum(
                    1
                    for s in self.own_structures(structure_type)
                    if chebyshev_distance(s.position, cc.position) <= max_radius + 2
                )
                nearby_planned = sum(
                    1
                    for pos in self._planned_structure_positions
                    if chebyshev_distance(pos, cc.position) <= max_radius + 2
                )
                if nearby_live + nearby_planned >= per_cc:
                    break
                before = self.structure_count(structure_type)
                if not self.ensure_structure(
                    structure_type,
                    before + 1,
                    anchor=cc.position,
                    max_radius=max_radius,
                    allow_harvest_pull=allow_harvest_pull,
                ):
                    break
                made_order = True
                if self.structure_count(structure_type) <= before:
                    break
        return made_order

    # Seat-neutral geometry: ties and rounding are resolved in the bot's own frame (its start
    # mirrored into the top-left on 180-degree maps), so both seats make mirrored decisions.
    def _frame_bias(self) -> Tuple[int, int]:
        state, player = self._context()
        starts = state.map.start_positions
        if player.id - 1 < len(starts):
            anchor = starts[player.id - 1]
        else:  # no start (e.g. skirmish arenas): own CC, else the centre of own units (both mirror)
            ccs = [s.position for s in player.structures
                   if not s.is_dead and s.structure_type == StructureType.COMMAND_CENTER]
            pts = ccs or [u.position for u in player.units if not u.is_dead] or [(0, 0)]
            anchor = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
        return spawn_axis_bias(state.map, anchor)

    def _frame_key(self, pos: Position) -> Tuple[int, int]:
        """Tie-break key (row, then column) in the bot's own frame."""
        bx, by = self._frame_bias()
        return (by * pos[1], bx * pos[0])

    def _to_frame(self, pos: Position) -> Position:
        """Map a world position into the bot's own frame (an involution: also maps back)."""
        state, _ = self._context()
        bx, by = self._frame_bias()
        return (pos[0] if bx > 0 else state.map.width - 1 - pos[0],
                pos[1] if by > 0 else state.map.height - 1 - pos[1])

    def home_position(self) -> Position:
        state, player = self._context()
        cc = self.main_cc()
        if cc:
            return cc.position
        if player.id - 1 < len(state.map.start_positions):
            return state.map.start_positions[player.id - 1]
        units = self.own_units()
        return units[0].position if units else (0, 0)

    def enemy_start_position(self) -> Position:
        state, player = self._context()
        enemies = self.enemy_players()
        if enemies:
            # Prefer nearest enemy command center to our home.
            home = self.home_position()
            best_pos: Optional[Position] = None
            best_dist = float("inf")
            for enemy in enemies:
                enemy_cc = self.main_cc(enemy)
                if enemy_cc:
                    dist = chebyshev_distance(home, enemy_cc.position)
                    if dist < best_dist:
                        best_dist = dist
                        best_pos = enemy_cc.position
            if best_pos is not None:
                return best_pos
            if enemies[0].id - 1 < len(state.map.start_positions):
                return state.map.start_positions[enemies[0].id - 1]

        home_x, home_y = self.home_position()
        return (state.map.width - 1 - home_x, state.map.height - 1 - home_y)

    def raw_enemy_targets(self) -> List[Any]:
        """Return all living enemy targets from ground truth."""
        state, player = self._context()
        structures: List[Structure] = []
        units: List[Unit] = []
        for enemy in self.enemy_players():
            structures.extend(s for s in enemy.structures if not s.is_dead)
            units.extend(u for u in enemy.units if not u.is_dead)
        structures.sort(
            key=lambda s: (
                s.structure_type != StructureType.COMMAND_CENTER,
                chebyshev_distance(self.home_position(), s.position),
                s.id,
            )
        )
        units.sort(key=lambda u: (chebyshev_distance(self.home_position(), u.position), u.id))
        return [*structures, *units]

    def enemy_targets(self) -> List[Any]:
        """Return currently visible enemy targets."""
        return self.visible_enemy_targets()

    def primary_enemy_target(self) -> Optional[Any]:
        targets = self.visible_enemy_targets()
        return targets[0] if targets else None

    def visible_enemy_targets(self) -> List[Any]:
        state, player = self._context()
        units: List[Unit] = []
        structures: List[Structure] = []
        for enemy in self.enemy_players():
            units.extend(
                u for u in enemy.units
                if not u.is_dead and u.id in player.visible_enemy_ids
            )
            structures.extend(
                s for s in enemy.structures
                if not s.is_dead and s.id in player.visible_enemy_struct_ids
            )

        structures.sort(
            key=lambda s: (
                s.structure_type != StructureType.COMMAND_CENTER,
                chebyshev_distance(self.home_position(), s.position),
                s.id,
            )
        )
        units.sort(
            key=lambda u: (
                not UNIT_STATS[u.unit_type].can_attack,
                chebyshev_distance(self.home_position(), u.position),
                u.id,
            )
        )
        return [*structures, *units]

    def visible_enemy_targets_near(self, position: Position, radius: int) -> List[Any]:
        return [
            target for target in self.visible_enemy_targets()
            if chebyshev_distance(position, target.position) <= radius
        ]

    def visible_threats_near(self, position: Position, radius: int) -> List[Any]:
        return [
            target for target in self.visible_enemy_targets_near(position, radius)
            if (
                not hasattr(target, "unit_type")
                or UNIT_STATS[target.unit_type].can_attack
            )
        ]

    def economy_positions(self) -> List[Position]:
        structures = [
            structure for structure in self.own_structures()
            if structure.structure_type
            in {StructureType.COMMAND_CENTER, StructureType.EXTRACTOR}
        ]
        structures.sort(
            key=lambda structure: (
                structure.structure_type != StructureType.COMMAND_CENTER,
                chebyshev_distance(self.home_position(), structure.position),
                structure.id,
            )
        )
        return [structure.position for structure in structures]

    def visible_threats_near_economy(self, radius: int) -> List[Any]:
        threats: List[Any] = []
        seen: set[str] = set()
        for position in self.economy_positions():
            for target in self.visible_threats_near(position, radius):
                target_id = getattr(target, "id", None)
                if target_id is not None and target_id in seen:
                    continue
                if target_id is not None:
                    seen.add(target_id)
                threats.append(target)
        threats.sort(
            key=lambda target: (
                self._target_threat_priority(target),
                min(
                    chebyshev_distance(target.position, pos)
                    for pos in self.economy_positions()
                ),
                target.id,
            )
        )
        return threats

    def economy_guard_position(self) -> Position:
        positions = self.economy_positions()
        if not positions:
            return self.defensive_position()
        if len(positions) == 1:
            return self.nearest_passable_to(
                positions[0],
                max_radius=2,
                reachable_from=self.home_position(),
            )

        home = self.home_position()
        closest_expansion = min(
            positions[1:],
            key=lambda pos: chebyshev_distance(home, pos),
        )
        return self.point_toward(home, closest_expansion, 0.45)

    def _target_threat_priority(self, target: Any) -> int:
        if hasattr(target, "unit_type"):
            return -UNIT_STATS[target.unit_type].damage
        return 0

    def remembered_enemy_snapshots(self) -> List[EntitySnapshot]:
        _, player = self._context()
        enemy_ids = {enemy.id for enemy in self.enemy_players()}
        snapshots: List[tuple[int, EntitySnapshot]] = []
        for entry in player.memory.values():
            for snapshot in entry.contents:
                # Memory also contains neutral resource nodes and, with private
                # team vision, allies. Neither is an enemy scouting target.
                if (
                    snapshot.entity_type not in ("unit", "structure")
                    or snapshot.owner not in enemy_ids
                ):
                    continue
                snapshots.append((entry.tick_observed, snapshot))

        snapshots.sort(
            key=lambda item: (
                -item[0],
                item[1].entity_type != "structure",
                item[1].structure_type != StructureType.COMMAND_CENTER,
                *self._frame_key(item[1].position),
            )
        )
        return [snapshot for _, snapshot in snapshots]

    def remembered_enemy_positions(self) -> List[Position]:
        positions: List[Position] = []
        seen: set[Position] = set()
        for snapshot in self.remembered_enemy_snapshots():
            if snapshot.position in seen:
                continue
            seen.add(snapshot.position)
            positions.append(snapshot.position)
        return positions

    def scout_positions(self) -> List[Position]:
        state, player = self._context()
        positions: List[Position] = []
        seen: set[Position] = set()

        def add(position: Position) -> None:
            if position in seen:
                return
            seen.add(position)
            positions.append(position)

        for position in self.remembered_enemy_positions():
            add(position)

        add(self.enemy_start_position())

        resources = sorted(
            state.map.resource_nodes,
            key=lambda node: (
                f"{node.position[0]},{node.position[1]}" in player.explored,
                chebyshev_distance(self.home_position(), node.position),
                *self._frame_key(node.position),
            ),
        )
        for node in resources:
            if node.reserve > 0:
                add(node.position)

        add(self._to_frame((state.map.width // 2, state.map.height // 2)))
        return [
            self.nearest_passable_to(position, reachable_from=self.home_position())
            for position in positions
        ]

    def primary_scout_position(self) -> Position:
        positions = self.scout_positions()
        return positions[0] if positions else self.forward_rally_position()

    def enemy_targets_near(self, position: Position, radius: int) -> List[Any]:
        return [
            target for target in self.visible_enemy_targets()
            if chebyshev_distance(position, target.position) <= radius
        ]

    def damaged_structures(self) -> List[Structure]:
        return sorted(
            [
                s for s in self.own_structures()
                if s.is_complete and s.hp < s.max_hp
            ],
            key=lambda s: (s.hp / max(1, s.max_hp), s.id),
        )

    def available_extractors(self) -> List[Structure]:
        state, _ = self._context()
        extractors = []
        for structure in self.completed_structures(StructureType.EXTRACTOR):
            node = state.get_resource_node(structure.position)
            if node and node.reserve > 0:
                extractors.append(structure)
        return extractors

    def local_income_stalled(self) -> bool:
        return bool(
            self.completed_structures(StructureType.EXTRACTOR)
            and not self.available_extractors()
        )

    def harvesting_workers(self, extractor_id: Optional[str] = None) -> List[Unit]:
        workers = []
        for worker in self.own_units(UnitType.WORKER):
            order = worker.current_order
            if not isinstance(order, HarvestOrder):
                continue
            if extractor_id is not None and order.extractor_id != extractor_id:
                continue
            workers.append(worker)
        return workers

    # ------------------------------------------------------------------
    # Map helpers
    # ------------------------------------------------------------------

    def _structure_position_occupied(self, position: Position) -> bool:
        state, _ = self._context()
        if position in self._planned_structure_positions:
            return True
        return any(
            s.position == position and not s.is_dead
            for p in state.players
            for s in p.structures
        )

    def _visible_cells(self) -> set[Tuple[int, int]]:
        state, player = self._context()
        from textcraft.engine.vision import compute_visible_cells

        return compute_visible_cells(player, state.map, state)

    def _tile_visible(self, position: Position) -> bool:
        return position in self._visible_cells()

    def _legal_build_tile(
        self, position: Position, structure_type: StructureType
    ) -> bool:
        state, _ = self._context()
        x, y = position
        if not in_bounds(state.map, x, y):
            return False
        if not self._tile_visible(position):
            return False
        if position in self._planned_structure_positions:
            return False
        if not is_cell_empty(state, position):
            return False
        if structure_type == StructureType.EXTRACTOR:
            return is_resource_tile(state.map, x, y)
        if not is_passable(state.map, x, y):
            return False
        return not is_resource_tile(state.map, x, y)

    def _reachable(self, unit: Unit, position: Position) -> bool:
        state, _ = self._context()
        return can_reach_position(state.map, tuple(unit.position), position)

    def resource_nodes(self) -> List[ResourceNode]:
        state, _ = self._context()
        home = self.home_position()
        nodes = [rn for rn in state.map.resource_nodes if rn.reserve > 0]
        return sorted(
            nodes,
            key=lambda rn: (
                chebyshev_distance(home, rn.position),
                *self._frame_key(rn.position),
            ),
        )

    def available_resource_nodes(
        self, worker: Optional[Unit] = None
    ) -> List[ResourceNode]:
        state, _ = self._context()
        nodes = [
            rn for rn in self.resource_nodes()
            if not self._structure_position_occupied(rn.position)
            and self._tile_visible(rn.position)
            and is_cell_empty(state, rn.position)
        ]
        if worker is not None:
            nodes = [
                rn for rn in nodes
                if self._reachable(worker, rn.position)
            ]
        return nodes

    def expansion_resource_nodes(self, min_cc_distance: int = 5) -> List[ResourceNode]:
        ccs = self.own_structures(StructureType.COMMAND_CENTER)
        nodes = []
        for node in self.resource_nodes():
            if all(
                chebyshev_distance(node.position, cc.position) > min_cc_distance
                for cc in ccs
            ):
                nodes.append(node)
        return nodes

    def nearest_passable_to(
        self,
        position: Position,
        *,
        max_radius: int = 6,
        reachable_from: Optional[Position] = None,
    ) -> Position:
        state, _ = self._context()
        candidates: List[Position] = []
        for radius in range(max_radius + 1):
            for y in range(position[1] - radius, position[1] + radius + 1):
                for x in range(position[0] - radius, position[0] + radius + 1):
                    pos = (x, y)
                    if chebyshev_distance(pos, position) != radius:
                        continue
                    if not in_bounds(state.map, x, y) or not is_passable(state.map, x, y):
                        continue
                    if reachable_from is not None and not a_star(state.map, reachable_from, pos):
                        continue
                    candidates.append(pos)
            if candidates:
                candidates.sort(
                    key=lambda pos: (
                        chebyshev_distance(pos, position),
                        *self._frame_key(pos),
                    )
                )
                return candidates[0]
        return self.home_position()

    def point_toward(self, start: Position, end: Position, ratio: float) -> Position:
        s, e = self._to_frame(start), self._to_frame(end)  # round in the own frame: mirrored seats agree
        x = round(s[0] + (e[0] - s[0]) * ratio)
        y = round(s[1] + (e[1] - s[1]) * ratio)
        return self.nearest_passable_to(self._to_frame((x, y)), reachable_from=start)

    def defensive_position(self) -> Position:
        return self.point_toward(self.home_position(), self.enemy_start_position(), 0.16)

    def forward_rally_position(self) -> Position:
        return self.point_toward(self.home_position(), self.enemy_start_position(), 0.45)

    def find_build_position(
        self,
        worker: Unit,
        structure_type: StructureType,
        *,
        anchor: Optional[Position] = None,
        max_radius: int = 6,
    ) -> Optional[Position]:
        if structure_type == StructureType.EXTRACTOR:
            nodes = self.available_resource_nodes(worker)
            return nodes[0].position if nodes else None

        state, _ = self._context()
        center = anchor or self.home_position()
        candidates: List[Position] = []
        for radius in range(1, max_radius + 1):
            for y in range(center[1] - radius, center[1] + radius + 1):
                for x in range(center[0] - radius, center[0] + radius + 1):
                    pos = (x, y)
                    if chebyshev_distance(pos, center) != radius:
                        continue
                    if not self._legal_build_tile(pos, structure_type):
                        continue
                    if not self._reachable(worker, pos):
                        continue
                    candidates.append(pos)
            if candidates:
                candidates.sort(
                    key=lambda pos: (
                        chebyshev_distance(pos, center),
                        chebyshev_distance(pos, self.enemy_start_position()),
                        *self._frame_key(pos),
                    )
                )
                return candidates[0]
        return None

    # ------------------------------------------------------------------
    # Raw order helpers
    # ------------------------------------------------------------------

    def order_produce(self, structure: Structure, unit_type: UnitType) -> bool:
        _, player = self._context()
        if structure.is_dead or not structure.is_complete or structure.production_queue:
            return False
        if unit_type not in PRODUCTION_MAP.get(structure.structure_type, set()):
            return False
        if not UNIT_PREREQUISITES.get(unit_type, frozenset()).issubset(
            player.completed_structure_types()
        ):
            return False

        cost = UNIT_STATS[unit_type].cost
        if not self._reserve_resources(cost):
            return False

        self._orders.append({
            "action": "produce",
            "structure_id": structure.id,
            "unit_type": unit_type.value,
        })
        self._planned_unit_counts[unit_type] = (
            self._planned_unit_counts.get(unit_type, 0) + 1
        )
        return True

    def order_research(self, structure: Structure, upgrade: UpgradeType) -> bool:
        _, player = self._context()
        if structure.is_dead or not structure.is_complete:
            return False
        if upgrade in player.upgrades:
            return False
        if UPGRADE_STRUCTURE.get(upgrade) != structure.structure_type:
            return False
        if any(item.upgrade == upgrade for item in structure.production_queue):
            return False

        cost = UPGRADE_COST[upgrade]
        if not self._reserve_resources(cost):
            return False

        self._orders.append({
            "action": "research",
            "structure_id": structure.id,
            "upgrade": upgrade.value,
        })
        return True

    def order_build(
        self,
        worker: Unit,
        structure_type: StructureType,
        position: Position,
        *,
        allow_harvest_pull: bool = False,
    ) -> bool:
        _, player = self._context()
        can_pull_harvester = (
            allow_harvest_pull
            and worker.carrying == 0
            and isinstance(worker.current_order, HarvestOrder)
        )
        if (
            worker.is_dead
            or worker.unit_type != UnitType.WORKER
            or (worker.current_order is not None and not can_pull_harvester)
            or worker.id in self._ordered_unit_ids
            or worker.carrying > 0
        ):
            return False
        if not STRUCTURE_STATS[structure_type].prerequisites.issubset(
            player.completed_structure_types()
        ):
            return False
        if not self._legal_build_tile(position, structure_type):
            return False
        if not self._reachable(worker, position):
            return False

        cost = STRUCTURE_STATS[structure_type].cost
        if not self._reserve_resources(cost):
            return False

        self._orders.append({
            "action": "build",
            "worker_ids": [worker.id],
            "structure_type": structure_type.value,
            "position": list(position),
        })
        self._ordered_unit_ids.add(worker.id)
        self._planned_structure_counts[structure_type] = (
            self._planned_structure_counts.get(structure_type, 0) + 1
        )
        self._planned_structure_positions.add(position)
        return True

    def order_harvest(self, worker: Unit, extractor: Structure) -> bool:
        state, _ = self._context()
        if (
            worker.is_dead
            or worker.unit_type != UnitType.WORKER
            or worker.current_order is not None
            or worker.id in self._ordered_unit_ids
            or worker.carrying > 0
        ):
            return False
        if extractor.is_dead or not extractor.is_complete:
            return False
        if extractor.structure_type != StructureType.EXTRACTOR:
            return False
        node = state.get_resource_node(extractor.position)
        if node is None or node.reserve <= 0:
            return False

        self._orders.append({
            "action": "harvest",
            "worker_ids": [worker.id],
            "extractor_id": extractor.id,
        })
        self._ordered_unit_ids.add(worker.id)
        return True

    def order_repair(self, worker: Unit, target: Structure) -> bool:
        if (
            worker.is_dead
            or worker.unit_type != UnitType.WORKER
            or worker.current_order is not None
            or worker.id in self._ordered_unit_ids
            or target.is_dead
            or not target.is_complete
            or target.hp >= target.max_hp
        ):
            return False
        self._orders.append({
            "action": "repair",
            "worker_ids": [worker.id],
            "target_id": target.id,
        })
        self._ordered_unit_ids.add(worker.id)
        return True

    def order_move(
        self,
        units: Iterable[Unit],
        target: Position,
        *,
        require_idle: bool = False,
    ) -> bool:
        state, _ = self._context()
        valid_units = []
        for unit in units:
            if unit.is_dead or unit.id in self._ordered_unit_ids:
                continue
            if require_idle and unit.current_order is not None:
                continue
            if a_star(state.map, unit.position, target):
                valid_units.append(unit)

        if not valid_units:
            return False

        self._orders.append({
            "action": "move",
            "unit_ids": [u.id for u in valid_units],
            "target": list(target),
        })
        self._ordered_unit_ids.update(u.id for u in valid_units)
        return True

    def order_attack(
        self,
        units: Iterable[Unit],
        target: Any,
        *,
        require_idle: bool = False,
    ) -> bool:
        state, player = self._context()
        valid_units = []
        for unit in units:
            if (
                unit.is_dead
                or unit.id in self._ordered_unit_ids
                or not UNIT_STATS[unit.unit_type].can_attack
            ):
                continue
            if require_idle and unit.current_order is not None:
                continue
            if not is_enemy(state, player.id, getattr(target, "owner", player.id)):
                continue
            in_range = chebyshev_distance(unit.position, target.position) <= (
                UNIT_STATS[unit.unit_type].range
            )
            if in_range or a_star(state.map, unit.position, target.position):
                valid_units.append(unit)

        if not valid_units:
            return False

        self._orders.append({
            "action": "attack",
            "unit_ids": [u.id for u in valid_units],
            "target_id": target.id,
        })
        self._ordered_unit_ids.update(u.id for u in valid_units)
        return True

    def order_hold(
        self,
        units: Iterable[Unit],
        *,
        require_idle: bool = False,
    ) -> bool:
        valid_units = []
        for unit in units:
            if unit.is_dead or unit.id in self._ordered_unit_ids:
                continue
            if require_idle and unit.current_order is not None:
                continue
            valid_units.append(unit)

        if not valid_units:
            return False

        self._orders.append({
            "action": "hold",
            "unit_ids": [u.id for u in valid_units],
        })
        self._ordered_unit_ids.update(u.id for u in valid_units)
        return True

    def order_set_rally(self, structure: Structure, position: Position) -> bool:
        if structure.is_dead or not structure.is_complete:
            return False
        if structure.rally_point == position:
            return False
        self._orders.append({
            "action": "set_rally",
            "structure_id": structure.id,
            "position": list(position),
        })
        return True

    def order_launch_strike(self, structure: Structure, position: Position) -> bool:
        if (
            structure.is_dead
            or not structure.is_complete
            or structure.structure_type != StructureType.WEAPONS_LAB
            or (structure.cooldown is not None and structure.cooldown > 0)
        ):
            return False
        if not self._reserve_resources(ORBITAL_STRIKE_COST):
            return False
        self._orders.append({
            "action": "launch_strike",
            "structure_id": structure.id,
            "target": list(position),
        })
        return True

    # ------------------------------------------------------------------
    # Higher-level macro helpers
    # ------------------------------------------------------------------

    def train_workers_until(self, target_workers: int) -> bool:
        made_order = False
        if self.unit_count(UnitType.WORKER) >= target_workers:
            return made_order
        for cc in self.completed_structures(StructureType.COMMAND_CENTER):
            if self.unit_count(UnitType.WORKER) >= target_workers:
                break
            made_order = self.order_produce(cc, UnitType.WORKER) or made_order
        return made_order

    def ensure_extractor_count(self, target_extractors: int) -> bool:
        made_order = False
        while self.structure_count(StructureType.EXTRACTOR) < target_extractors:
            workers = self.idle_workers()
            if not workers:
                break
            worker = workers[0]
            position = self.find_build_position(worker, StructureType.EXTRACTOR)
            if position is None:
                break
            if not self.order_build(worker, StructureType.EXTRACTOR, position):
                break
            made_order = True
        return made_order

    def ensure_structure(
        self,
        structure_type: StructureType,
        target_count: int = 1,
        *,
        anchor: Optional[Position] = None,
        max_radius: int = 6,
        allow_harvest_pull: bool = False,
    ) -> bool:
        made_order = False
        while self.structure_count(structure_type) < target_count:
            workers = self.workers_for_build(allow_harvest_pull=allow_harvest_pull)
            if not workers:
                break
            worker = workers[0]
            position = self.find_build_position(
                worker,
                structure_type,
                anchor=anchor,
                max_radius=max_radius,
            )
            if position is None:
                break
            if not self.order_build(
                worker,
                structure_type,
                position,
                allow_harvest_pull=allow_harvest_pull,
            ):
                break
            made_order = True
        return made_order

    def ensure_expansion_command_center(
        self,
        target_cc_count: int,
        *,
        allow_harvest_pull: bool = False,
    ) -> bool:
        if self.structure_count(StructureType.COMMAND_CENTER) >= target_cc_count:
            return False
        workers = self.workers_for_build(allow_harvest_pull=allow_harvest_pull)
        if not workers:
            return False
        worker = workers[0]
        for node in self.expansion_resource_nodes():
            position = self.find_build_position(
                worker,
                StructureType.COMMAND_CENTER,
                anchor=node.position,
                max_radius=4,
            )
            if position and self.order_build(
                worker,
                StructureType.COMMAND_CENTER,
                position,
                allow_harvest_pull=allow_harvest_pull,
            ):
                return True
        return False

    def assign_idle_workers_to_harvest(
        self,
        *,
        max_total_workers: Optional[int] = None,
        reserve_idle_workers: int = 0,
    ) -> bool:
        extractors = self.available_extractors()
        if not extractors:
            return False

        made_order = False
        assigned_counts = {
            ext.id: len(self.harvesting_workers(ext.id))
            for ext in extractors
        }
        total_assigned = sum(assigned_counts.values())
        idle_workers = self.idle_workers()
        if reserve_idle_workers > 0:
            idle_workers = idle_workers[:max(0, len(idle_workers) - reserve_idle_workers)]

        for worker in idle_workers:
            if max_total_workers is not None and total_assigned >= max_total_workers:
                break
            extractor = min(
                extractors,
                key=lambda ext: (
                    assigned_counts[ext.id],
                    chebyshev_distance(worker.position, ext.position),
                    ext.id,
                ),
            )
            if self.order_harvest(worker, extractor):
                assigned_counts[extractor.id] += 1
                total_assigned += 1
                made_order = True
        return made_order

    def produce_combat_units(self, priority: Sequence[UnitType]) -> bool:
        made_order = False
        for structure in self.own_structures(completed=True):
            for unit_type in priority:
                if self.order_produce(structure, unit_type):
                    made_order = True
                    break
        return made_order

    def repair_damaged_structures(self, max_workers: int = 1) -> bool:
        made_order = False
        workers_used = 0
        for structure in self.damaged_structures():
            if workers_used >= max_workers:
                break
            workers = self.idle_workers()
            if not workers:
                break
            if self.order_repair(workers[0], structure):
                workers_used += 1
                made_order = True
        return made_order

    def gather_or_hold_combat(self, position: Position) -> bool:
        idle_combat = [
            u for u in self.combat_units()
            if u.id not in self._ordered_unit_ids
            and (
                u.current_order is None
                or (
                    isinstance(u.current_order, AttackOrder)
                    and not self._has_live_attack_order(u)
                )
            )
        ]
        far_units = [
            u for u in idle_combat
            if chebyshev_distance(u.position, position) > 1
        ]
        near_units = [
            u for u in idle_combat
            if chebyshev_distance(u.position, position) <= 1
        ]
        moved = self.order_move(far_units, position)
        held = self.order_hold(near_units)
        return moved or held

    def pressure_with_combat(
        self,
        position: Position,
        *,
        min_units: int = 1,
    ) -> bool:
        units = [
            u for u in self.combat_units()
            if u.id not in self._ordered_unit_ids
            and not self._has_live_attack_order(u)
        ]
        if len(units) < min_units:
            return False

        target = self.nearest_passable_to(position, reachable_from=units[0].position)
        return self.order_move(units, target)

    def attack_with_available_combat(self, target: Any) -> bool:
        units = [
            u for u in self.combat_units()
            if not self._has_live_attack_order(u)
        ]
        return self.order_attack(units, target)
