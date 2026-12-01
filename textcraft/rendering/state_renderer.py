"""Full state renderer for LLM agents."""

from __future__ import annotations

from typing import Dict, List, Set, Tuple

from textcraft.config.game_config import (
    INCOME_WINDOW_TICKS,
    WORKER_CARRY_CAPACITY,
    StructureType,
    UnitType,
)
from textcraft.engine.coordinate_frame import CoordinateFrame, IdentityFrame
from textcraft.engine.economy import measured_income
from textcraft.engine.entities import (
    AttackOrder,
    BuildOrder,
    GameState,
    HarvestOrder,
    HoldOrder,
    MoveOrder,
    RepairOrder,
    Unit,
)
from textcraft.engine.map import chebyshev_distance
from textcraft.engine.vision import compute_visible_cells
from textcraft.engine.teams import ally_player_ids, is_enemy
from textcraft.rendering.alerts import render_alerts
from textcraft.rendering.minimap import render_minimap


class StateRenderer:
    """Renders the full text state package for a single player.

    All game-state lookups (terrain, visibility, distances) stay in world
    coordinates; *frame* only translates coordinates at display time.
    """

    def __init__(
        self,
        game_state: GameState,
        player_id: int,
        show_enemy_unit_ids: bool = True,
        include_memory: bool = True,
        frame: CoordinateFrame | None = None,
    ):
        self.state = game_state
        self.player_id = player_id
        self.player = game_state.get_player(player_id)
        self.show_enemy_unit_ids = show_enemy_unit_ids
        self.include_memory = include_memory
        self.frame = frame or IdentityFrame()
        self.visible = compute_visible_cells(self.player, game_state.map, game_state)

    def _pt(self, pos) -> Tuple[int, int]:
        """World position -> displayed position in the viewer's frame."""
        return self.frame.to_view((pos[0], pos[1]))

    def render(self) -> str:
        """Produce the full text state view for this player."""
        sections = [
            self._render_header(),
            self._render_resources(),
            self._render_structures(),
            self._render_units(),
            self._render_ally_structures(),
            self._render_ally_units(),
            self._render_live_intel(),
            self._render_memory() if self.include_memory else "",
            self._render_alerts(),
            self._render_unknown(),
            self._render_minimap_section(),
            self._render_defeat_notices(),
        ]
        # Drop empty sections so ally/etc. blanks don't stack into many \n\n.
        return "\n\n".join(s for s in sections if s)

    # ------------------------------------------------------------------
    # Header
    # ------------------------------------------------------------------

    def _render_header(self) -> str:
        income = self._compute_income()
        reserved = sum(self.player.build_reservations.values())
        note = f" ({reserved} reserved for pending builds)" if reserved else ""
        return f"=== TICK {self.state.tick} | Resources: {self.player.resources}{note} | Income: {income} ==="

    def _compute_income(self) -> str:
        """Resources actually deposited per tick over the last INCOME_WINDOW_TICKS ticks."""
        income = measured_income(self.player, self.state.tick)
        return f"~{income:.1f}/tick (last {INCOME_WINDOW_TICKS} ticks)"

    def _nearest_cc_for_income(self, position):
        """Find the nearest completed CC for income estimation."""
        best = None
        best_dist = float("inf")
        for s in self.player.structures:
            if (
                not s.is_dead
                and s.is_complete
                and s.structure_type == StructureType.COMMAND_CENTER
            ):
                dist = chebyshev_distance(position, s.position)
                if dist < best_dist:
                    best_dist = dist
                    best = s
        return best

    # ------------------------------------------------------------------
    # Resources
    # ------------------------------------------------------------------

    def _render_resources(self) -> str:
        lines = ["RESOURCES:"]
        visible_nodes = [
            node
            for node in self.state.map.resource_nodes
            if tuple(node.position) in self.visible
        ]
        if not visible_nodes:
            lines.append("  (none)")
            return "\n".join(lines)

        for node in sorted(visible_nodes, key=lambda n: (n.position[1], n.position[0], n.id)):
            pos = self._pt(node.position)
            lines.append(
                f"  {node.id} at {pos} reserve {node.reserve}/{node.max_reserve}"
            )
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Structures
    # ------------------------------------------------------------------

    def _render_structures(self) -> str:
        lines = ["YOUR STRUCTURES:", f"  P{self.player_id}:"]
        living = [s for s in self.player.structures if not s.is_dead]
        if not living:
            lines.append("    (none)")
            return "\n".join(lines)
        lines.extend(self._format_structures_by_type(living, indent=4, own=True))
        return "\n".join(lines)

    def _format_structures_by_type(
        self,
        structures: List,
        indent: int = 4,
        *,
        own: bool = False,
        include_activity: bool = True,
    ) -> List[str]:
        """Render structures under per-type subheadings, one line each."""
        prefix = " " * indent
        by_type: Dict[StructureType, List] = {}
        for s in structures:
            by_type.setdefault(s.structure_type, []).append(s)

        lines: List[str] = []
        for stype, group in sorted(by_type.items(), key=lambda x: x[0].value):
            lines.append(f"{prefix}{stype.value}:")
            for s in sorted(group, key=lambda struct: struct.id):
                lines.append(
                    self._format_structure_line(
                        s,
                        indent=indent + 2,
                        own=own,
                        include_activity=include_activity,
                    )
                )
        return lines

    def _format_structure_line(
        self,
        structure,
        indent: int = 6,
        *,
        own: bool = False,
        include_activity: bool = True,
    ) -> str:
        """One structure line matching the unit listing style."""
        prefix = " " * indent
        hp_pct = int(structure.hp / structure.max_hp * 100) if structure.max_hp else 0
        pos = self._pt(structure.position)
        chunks = [f"{prefix}{structure.id} at {pos}"]

        chunks.append(f"[{hp_pct}% HP]")

        if include_activity:
            status = self._structure_activity_status(structure, own=own)
            if status:
                chunks.append(status)

        return " ".join(chunks)

    def _structure_activity_status(self, structure, *, own: bool = False) -> str:
        """Activity / economy suffix for a structure line."""
        parts: List[str] = []

        if structure.build_progress is not None:
            stalled = own and not self._has_builder(structure)
            label = "building stalled" if stalled else "building"
            parts.append(f"{label} {structure.build_progress}t")
        elif structure.is_complete and own:
            if structure.structure_type == StructureType.EXTRACTOR:
                worker_count = sum(
                    1 for u in self.player.units
                    if not u.is_dead
                    and isinstance(u.current_order, HarvestOrder)
                    and u.current_order.extractor_id == structure.id
                )
                cc = self._nearest_cc_for_income(structure.position)
                dist_str = (
                    f"~{chebyshev_distance(structure.position, cc.position)} dist to CC"
                    if cc
                    else "no CC"
                )
                parts.append(f"{worker_count} workers, {dist_str}")

            for item in structure.production_queue:
                if item.unit_type:
                    parts.append(
                        f"producing {item.unit_type.value} {item.ticks_remaining}t"
                    )
                elif item.upgrade:
                    parts.append(
                        f"researching {item.upgrade.value} {item.ticks_remaining}t"
                    )

        return ", ".join(parts)

    def _has_builder(self, structure) -> bool:
        """Check if any worker is adjacent and assigned to build this structure."""
        from textcraft.engine.map import chebyshev_distance

        struct_pos = tuple(structure.position)
        for unit in self.player.units:
            if unit.is_dead:
                continue
            if isinstance(unit.current_order, BuildOrder):
                if unit.current_order.structure_id != structure.id:
                    continue
                pos = tuple(unit.position)
                if pos == struct_pos:
                    continue
                if chebyshev_distance(pos, struct_pos) <= 1:
                    return True
        return False

    # ------------------------------------------------------------------
    # Units
    # ------------------------------------------------------------------

    def _render_units(self) -> str:
        lines = ["YOUR UNITS:", f"  P{self.player_id}:"]

        living_units = [u for u in self.player.units if not u.is_dead]
        if not living_units:
            lines.append("    (none)")
            return "\n".join(lines)

        lines.extend(self._format_units_by_type(living_units, indent=4))
        return "\n".join(lines)

    def _format_units_by_type(
        self,
        units: List[Unit],
        indent: int = 4,
        *,
        include_activity: bool = True,
        include_cooldown: bool = True,
        attack_activity_only: bool = False,
        show_ids: bool = True,
    ) -> List[str]:
        """Render units under per-type subheadings, one line per unit."""
        prefix = " " * indent
        by_type: Dict[UnitType, List[Unit]] = {}
        for u in units:
            by_type.setdefault(u.unit_type, []).append(u)

        lines: List[str] = []
        for utype, group in sorted(by_type.items(), key=lambda x: x[0].value):
            lines.append(f"{prefix}{utype.value}:")
            for u in sorted(group, key=lambda unit: unit.id):
                lines.append(
                    self._format_unit_line(
                        u,
                        indent=indent + 2,
                        include_activity=include_activity,
                        include_cooldown=include_cooldown,
                        attack_activity_only=attack_activity_only,
                        show_id=show_ids,
                    )
                )
        return lines

    def _format_unit_line(
        self,
        unit: Unit,
        indent: int = 6,
        *,
        include_activity: bool = True,
        include_cooldown: bool = True,
        attack_activity_only: bool = False,
        show_id: bool = True,
    ) -> str:
        """One unit line: id at (x,y) [HP%] [optional status]."""
        prefix = " " * indent
        hp_pct = int(unit.hp / unit.max_hp * 100)
        pos = self._pt(unit.position)
        if show_id:
            chunks = [f"{prefix}{unit.id} at {pos}"]
        else:
            chunks = [f"{prefix}at {pos}"]

        chunks.append(f"[{hp_pct}% HP]")

        if include_cooldown and unit.attack_cooldown_remaining > 0:
            chunks.append(f"cd{unit.attack_cooldown_remaining}")

        if attack_activity_only:
            # ALLY / LIVE INTEL: show attacking only when the unit actually fired this tick.
            if unit.id in self.state.fired_unit_ids:
                if isinstance(unit.current_order, AttackOrder):
                    chunks.append(f"attacking {unit.current_order.target_id}")
                else:
                    chunks.append("firing")  # auto-fire: idle or holding unit shot something in range
        elif include_activity:
            status = self._unit_activity_status(unit)
            if status:
                chunks.append(status)
            elif unit.unit_type == UnitType.WORKER and unit.carrying > 0:
                # Loaded but not currently on a harvest order.
                chunks.append(f"carrying {unit.carrying}/{WORKER_CARRY_CAPACITY}")

        return " ".join(chunks)

    def _unit_activity_status(self, unit: Unit) -> str:
        """Activity suffix; empty when the unit has no current order."""
        for strike in self.state.orbital_strikes:
            if (
                strike.designator_id == unit.id
                and not strike.impact_resolved
                and not strike.cancelled
            ):
                return f"designating strike at {self._pt(strike.target)} T-{strike.ticks_remaining}"

        order = unit.current_order
        fired = unit.id in self.state.fired_unit_ids
        if order is None:
            return "firing" if fired else ""  # auto-fire at an enemy in range

        if isinstance(order, HarvestOrder):
            if unit.carrying > 0:
                return (
                    f"harvesting {unit.carrying}/{WORKER_CARRY_CAPACITY} "
                    f"{order.extractor_id}"
                )
            return f"harvesting {order.extractor_id}"

        if isinstance(order, BuildOrder):
            struct_name = order.structure_type.value.replace("_", " ").title()
            if order.structure_id:
                return f"building {struct_name} {order.structure_id}"
            return f"building {struct_name} at {self._pt(order.position)}"

        if isinstance(order, RepairOrder):
            target = self.state.get_structure(order.target_id)
            if target is not None:
                struct_name = target.structure_type.value.replace("_", " ").title()
                return f"repairing {struct_name} {target.id}"
            return f"repairing {order.target_id}"

        if isinstance(order, MoveOrder):
            return f"moving to {self._pt(order.target)}"

        if isinstance(order, AttackOrder):
            if order.searching and order.last_seen_position is not None:
                return f"searching for {order.target_id} near {self._pt(order.last_seen_position)}"
            return f"attacking {order.target_id}"

        if isinstance(order, HoldOrder):
            if not order.fire:
                return "holding (fire off)"
            return "holding, firing" if fired else "holding"

        return order.action

    def _shares_ally_observations(self) -> bool:
        return self.state.team_shares_ally_observations(self.player.team_id)

    def _render_ally_structures(self) -> str:
        if not self._shares_ally_observations():
            return ""
        ally_ids = ally_player_ids(self.state, self.player_id)
        if not ally_ids:
            return ""

        lines = ["ALLY STRUCTURES:"]
        found = False
        for ally_id in ally_ids:
            ally = self.state.get_player(ally_id)
            living = [s for s in ally.structures if not s.is_dead]
            if not living:
                continue
            found = True
            lines.append(f"  P{ally_id}:")
            lines.extend(
                self._format_structures_by_type(
                    living, indent=4, own=False, include_activity=False
                )
            )
        if not found:
            lines.append("  (none)")
        return "\n".join(lines)

    def _render_ally_units(self) -> str:
        if not self._shares_ally_observations():
            return ""
        ally_ids = ally_player_ids(self.state, self.player_id)
        if not ally_ids:
            return ""

        lines = ["ALLY UNITS:"]
        found = False
        for ally_id in ally_ids:
            ally = self.state.get_player(ally_id)
            living = [u for u in ally.units if not u.is_dead]
            if not living:
                continue
            found = True
            lines.append(f"  P{ally_id}:")
            lines.extend(
                self._format_units_by_type(
                    living,
                    indent=4,
                    include_activity=False,
                    include_cooldown=False,
                    attack_activity_only=True,
                )
            )
        if not found:
            lines.append("  (none)")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Live Intel
    # ------------------------------------------------------------------

    def _render_live_intel(self) -> str:
        lines = ["LIVE INTEL:"]
        found_any = False
        share = self._shares_ally_observations()

        for p in self.state.players:
            if p.id == self.player_id:
                continue
            # Shared vision: only enemies. Private: any non-self (allies + enemies).
            if share and not is_enemy(self.state, self.player_id, p.id):
                continue

            visible_units = [
                u for u in p.units
                if not u.is_dead and u.position in self.visible
            ]
            visible_structs = [
                s for s in p.structures
                if not s.is_dead and s.position in self.visible
            ]
            if not visible_units and not visible_structs:
                continue

            found_any = True
            lines.append(f"  P{p.id}:")
            if visible_units:
                lines.append("    Units:")
                lines.extend(
                    self._format_units_by_type(
                        visible_units,
                        indent=6,
                        include_activity=False,
                        include_cooldown=False,
                        attack_activity_only=True,
                        show_ids=self.show_enemy_unit_ids,
                    )
                )
            if visible_structs:
                lines.append("    Structures:")
                lines.extend(
                    self._format_structures_by_type(
                        visible_structs,
                        indent=6,
                        own=False,
                        include_activity=False,
                    )
                )

        if not found_any:
            lines.append("  (nothing visible)")

        return "\n".join(lines)
    # ------------------------------------------------------------------
    # Memory
    # ------------------------------------------------------------------

    def _render_memory(self) -> str:
        lines = ["MEMORY:"]

        # Filter to stale entries (cells NOT currently visible)
        stale_entries = []
        for key, entry in self.player.memory.items():
            parts = key.split(",")
            cell = (int(parts[0]), int(parts[1]))
            if cell not in self.visible:
                stale_entries.append((key, entry))

        if not stale_entries:
            lines.append("  (nothing remembered)")
            return "\n".join(lines)

        # Resources and own entities: tick -> ...
        resources_by_tick: Dict[int, List[Tuple[Tuple[int, int], str]]] = {}
        own_by_tick: Dict[int, Dict[str, List[Tuple[int, int]]]] = {}
        # Other players: owner -> tick -> type -> positions
        other_by_owner_tick: Dict[
            int, Dict[int, Dict[str, List[Tuple[int, int]]]]
        ] = {}
        share_ally = self._shares_ally_observations()
        ally_ids = set(ally_player_ids(self.state, self.player_id)) if share_ally else set()

        for key, entry in stale_entries:
            pos_parts = key.split(",")
            pos = (int(pos_parts[0]), int(pos_parts[1]))
            shown_pos = self._pt(pos)
            tick = entry.tick_observed
            for snap in entry.contents:
                if snap.entity_type == "resource":
                    reserve = snap.reserve if snap.reserve is not None else 0
                    max_reserve = (
                        snap.max_reserve
                        if snap.max_reserve is not None
                        else reserve
                    )
                    resources_by_tick.setdefault(tick, []).append(
                        (
                            pos,
                            f"    resource at {shown_pos} "
                            f"reserve {reserve}/{max_reserve}",
                        )
                    )
                elif snap.entity_type == "unit" and snap.unit_type is not None:
                    name = snap.unit_type.value
                    if snap.owner == self.player_id:
                        own_by_tick.setdefault(tick, {}).setdefault(
                            name, []
                        ).append(shown_pos)
                    elif share_ally and snap.owner in ally_ids:
                        # Shared vision: allies never appear in MEMORY.
                        continue
                    else:
                        other_by_owner_tick.setdefault(snap.owner, {}).setdefault(
                            tick, {}
                        ).setdefault(name, []).append(shown_pos)
                elif (
                    snap.entity_type == "structure"
                    and snap.structure_type is not None
                ):
                    name = snap.structure_type.value
                    if snap.owner == self.player_id:
                        own_by_tick.setdefault(tick, {}).setdefault(
                            name, []
                        ).append(shown_pos)
                    elif share_ally and snap.owner in ally_ids:
                        continue
                    else:
                        other_by_owner_tick.setdefault(snap.owner, {}).setdefault(
                            tick, {}
                        ).setdefault(name, []).append(shown_pos)

        def _append_type_lines(
            positions_by_type: Dict[str, List[Tuple[int, int]]],
            indent: str,
        ) -> None:
            for name in sorted(positions_by_type.keys()):
                positions = sorted(set(positions_by_type[name]))
                pos_str = " ".join(f"({x}, {y})" for x, y in positions)
                lines.append(f"{indent}{name} at {pos_str}")

        # Resources + own fogged entities: Tick outer (outside all P{n}).
        top_ticks = sorted(
            set(resources_by_tick.keys()) | set(own_by_tick.keys()),
            reverse=True,
        )
        for tick in top_ticks:
            lines.append(f"  Tick {tick}:")
            for _, line in sorted(
                resources_by_tick.get(tick, []), key=lambda item: item[0]
            ):
                lines.append(line)
            if tick in own_by_tick:
                _append_type_lines(own_by_tick[tick], "    ")

        # Other players: P{n} outer, Tick{n} inner.
        for owner in sorted(other_by_owner_tick.keys()):
            lines.append(f"  P{owner}:")
            by_tick = other_by_owner_tick[owner]
            for tick in sorted(by_tick.keys(), reverse=True):
                lines.append(f"    Tick {tick}:")
                _append_type_lines(by_tick[tick], "      ")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Unknown
    # ------------------------------------------------------------------

    def _render_unknown(self) -> str:
        total_cells = self.state.map.width * self.state.map.height
        explored_count = len(self.player.explored)
        unscouted = total_cells - explored_count
        pct = int(unscouted / total_cells * 100)
        return f"UNKNOWN:\n  {pct}% of map unscouted"

    # ------------------------------------------------------------------
    # Alerts
    # ------------------------------------------------------------------

    def _render_alerts(self) -> str:
        return f"ALERTS:\n{render_alerts(self.player, self.frame)}"

    # ------------------------------------------------------------------
    # Minimap
    # ------------------------------------------------------------------

    def _render_minimap_section(self) -> str:
        minimap = render_minimap(
            self.state,
            self.player_id,
            self.visible,
            self._team_explored(),
        )
        return f"MINIMAP:\n{self.frame.transform_minimap(minimap)}"

    def _render_defeat_notices(self) -> str:
        """One-tick broadcast when any player was eliminated this tick."""
        lines = []
        for p in sorted(self.state.players, key=lambda x: x.id):
            if p.defeated and p.defeated_at_tick == self.state.tick:
                if p.surrendered:
                    lines.append(f"NOTICE: P{p.id} has surrendered.")
                else:
                    lines.append(f"NOTICE: P{p.id} has been defeated.")
        return "\n".join(lines)

    def _team_explored(self) -> Set[str]:
        explored = set(self.player.explored)
        if self._shares_ally_observations():
            for ally_id in ally_player_ids(self.state, self.player_id):
                explored.update(self.state.get_player(ally_id).explored)
        return explored


def render_state(
    game_state: GameState,
    player_id: int,
    show_enemy_unit_ids: bool = True,
    include_memory: bool = True,
    frame: CoordinateFrame | None = None,
) -> str:
    """Top-level convenience: render the full state for a player."""
    renderer = StateRenderer(
        game_state,
        player_id,
        show_enemy_unit_ids=show_enemy_unit_ids,
        include_memory=include_memory,
        frame=frame,
    )
    return renderer.render()
