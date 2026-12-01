"""Core entity models for the game engine."""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Literal, Optional, Set, Tuple, Union

from pydantic import BaseModel, Field

from textcraft.config.game_config import (
    AlertType,
    StructureType,
    TerrainType,
    UnitType,
    UpgradeType,
)


# ---------------------------------------------------------------------------
# Resource nodes (map feature)
# ---------------------------------------------------------------------------

class ResourceNode(BaseModel):
    position: Tuple[int, int]
    reserve: int
    max_reserve: int
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])


# ---------------------------------------------------------------------------
# Production queue item
# ---------------------------------------------------------------------------

class ProductionItem(BaseModel):
    """An item in a structure's production queue (unit or upgrade)."""
    unit_type: Optional[UnitType] = None
    upgrade: Optional[UpgradeType] = None
    ticks_remaining: int
    cost: int = 0  # stored for cancellation refund


# ---------------------------------------------------------------------------
# Per-unit orders (stored on Unit.current_order)
# ---------------------------------------------------------------------------

class MoveOrder(BaseModel):
    action: Literal["move"] = "move"
    target: Tuple[int, int]
    path: List[Tuple[int, int]] = Field(default_factory=list)


class AttackOrder(BaseModel):
    action: Literal["attack"] = "attack"
    target_id: str
    # Pursuit knowledge belongs to the order, not the replaceable cell memory.
    last_seen_position: Optional[Tuple[int, int]] = None
    searching: bool = False


class HoldOrder(BaseModel):
    action: Literal["hold"] = "hold"
    fire: bool = True  # False: hold fire (no auto-fire while holding)


class BuildOrder(BaseModel):
    action: Literal["build"] = "build"
    structure_type: StructureType
    position: Tuple[int, int]
    structure_id: Optional[str] = None  # set once structure is placed


class RepairOrder(BaseModel):
    action: Literal["repair"] = "repair"
    target_id: str


class HarvestOrder(BaseModel):
    action: Literal["harvest"] = "harvest"
    extractor_id: str
    returning: bool = False  # True = carrying resources, heading to CC


UnitOrder = Union[MoveOrder, AttackOrder, HoldOrder, BuildOrder, RepairOrder, HarvestOrder]


# ---------------------------------------------------------------------------
# Memory / fog-of-war snapshot
# ---------------------------------------------------------------------------

class EntitySnapshot(BaseModel):
    entity_type: str  # "unit", "structure", or "resource"
    id: str
    owner: int
    position: Tuple[int, int]
    unit_type: Optional[UnitType] = None
    structure_type: Optional[StructureType] = None
    hp: int = 0
    max_hp: int = 0
    reserve: Optional[int] = None
    max_reserve: Optional[int] = None


class MemoryEntry(BaseModel):
    tick_observed: int
    contents: List[EntitySnapshot] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

class Alert(BaseModel):
    alert_type: AlertType
    message: str
    # World-frame coordinate relevant to this alert. Every coordinate
    # interpolated into `message` must be recorded here (or in `positions`)
    # as an int tuple so player-relative rendering can remap it per viewer.
    position: Optional[Tuple[int, int]] = None
    source_player_id: Optional[int] = None
    target_player_id: Optional[int] = None
    # Additional world-frame coordinates embedded in `message` beyond
    # `position` (e.g. a move target alongside the unit's location).
    positions: List[Tuple[int, int]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Core entities
# ---------------------------------------------------------------------------

class Unit(BaseModel):
    id: str
    owner: int
    unit_type: UnitType
    hp: int
    max_hp: int
    position: Tuple[int, int]
    current_order: Optional[UnitOrder] = Field(default=None, discriminator="action")
    group: Optional[str] = None
    carrying: int = 0
    is_dead: bool = False
    attack_cooldown_remaining: int = 0


class Structure(BaseModel):
    id: str
    owner: int
    structure_type: StructureType
    hp: int
    max_hp: int
    position: Tuple[int, int]
    build_progress: Optional[int] = None  # set while under construction; None = complete
    construction_carry: int = 0  # remainder accumulator for HP-based construction
    rally_point: Optional[Tuple[int, int]] = None
    production_queue: List[ProductionItem] = Field(default_factory=list)
    cooldown: Optional[int] = None  # Weapons Lab strike cooldown
    attack_cooldown_remaining: int = 0  # independent automatic-defense cooldown
    builder_id: Optional[str] = None  # worker currently building this
    is_dead: bool = False

    @property
    def is_complete(self) -> bool:
        return self.build_progress is None


class OrbitalStrike(BaseModel):
    owner: int
    target: Tuple[int, int]
    ticks_remaining: int
    weapons_lab_id: str
    # Skip the first resolve tick so launch-tick observations show the full
    # countdown (impact when the displayed value reaches 0).
    just_launched: bool = True
    impact_resolved: bool = False
    # Scout that designates the strike (None: no designator check, e.g. hand-built test
    # states). It is locked until impact; if it dies first the strike is cancelled.
    designator_id: Optional[str] = None
    designator_pos: Optional[Tuple[int, int]] = None
    cancelled: bool = False


# ---------------------------------------------------------------------------
# Player
# ---------------------------------------------------------------------------

class Player(BaseModel):
    id: int
    team_id: int = 0
    defeated: bool = False
    defeated_at_tick: Optional[int] = None
    pending_surrender: bool = False
    surrendered: bool = False  # True when elimination was via surrender order
    resources: int = 200
    units: List[Unit] = Field(default_factory=list)
    structures: List[Structure] = Field(default_factory=list)
    groups: Dict[str, List[str]] = Field(default_factory=dict)
    # Cost reserved by accepted build orders whose foundation is not placed yet,
    # keyed "structure_type@x,y" (one reservation per pending site).
    build_reservations: Dict[str, int] = Field(default_factory=dict)
    # Resources deposited at Command Centers, keyed by tick (last INCOME_WINDOW_TICKS ticks only).
    deposits: Dict[int, int] = Field(default_factory=dict)
    memory: Dict[str, MemoryEntry] = Field(default_factory=dict)  # "x,y" key
    upgrades: Set[UpgradeType] = Field(default_factory=set)
    alerts: List[Alert] = Field(default_factory=list)
    explored: Set[str] = Field(default_factory=set)  # "x,y" keys of all ever-seen cells
    visible_enemy_ids: Set[str] = Field(default_factory=set)  # enemy unit IDs visible last tick
    visible_enemy_struct_ids: Set[str] = Field(default_factory=set)  # enemy structure IDs visible last tick

    def completed_structure_types(self) -> Set[StructureType]:
        """Return the set of structure types this player has completed."""
        return {
            s.structure_type
            for s in self.structures
            if s.is_complete and not s.is_dead
        }


# ---------------------------------------------------------------------------
# Map
# ---------------------------------------------------------------------------

class GameMap(BaseModel):
    name: str = "unnamed"
    width: int
    height: int
    terrain: List[List[TerrainType]]
    resource_nodes: List[ResourceNode] = Field(default_factory=list)
    start_positions: List[Tuple[int, int]] = Field(default_factory=list)
    # Win condition string from the map JSON, e.g.:
    # - \"command_center_destruction\" (default)
    # - \"kill_all_enemy_units\"
    win_condition: str = "command_center_destruction"
    # Optional map-level starting resources override. If absent, falls back to
    # engine defaults or explicit initialize_game() argument.
    starting_resources: Optional[int] = None
    # Optional explicit starting units for skirmish-style maps that do not use
    # the standard CC + worker setup. Keys are player ids (1, 2, ...).
    # Example JSON:
    #   \"starting_units\": {\"1\": [{\"type\": \"enforcer\", \"pos\": [2, 2]}], ...}
    starting_units: Dict[int, List[Dict[str, Any]]] = Field(default_factory=dict)
    # Optional team assignments, e.g. [[1, 2], [3, 4]] for 2v2.
    teams: List[List[int]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Top-level game state
# ---------------------------------------------------------------------------

class GameState(BaseModel):
    tick: int = 0
    map: GameMap
    players: List[Player] = Field(default_factory=list)
    orbital_strikes: List[OrbitalStrike] = Field(default_factory=list)
    replay_events: List[dict] = Field(default_factory=list)
    # Per-tick action guard: if a unit id is in this set, it has already taken a
    # non-attack action this tick (move/build/repair/harvest movement or economy)
    # and must not attack or perform other actions again.
    acted_unit_ids: Set[str] = Field(default_factory=set)
    # Units that actually fired (dealt damage) this tick.
    fired_unit_ids: Set[str] = Field(default_factory=set)
    # Entity id -> player credited with its kill this tick. Combat credits one
    # randomly selected attacking unit; other lethal effects credit their owner.
    kill_attributions: Dict[str, int] = Field(default_factory=dict)
    # Units that already acted (moved/repaired/attacked) in the previous tick.
    # Retained for state consumers; construction no longer requires an extra
    # stationary tick after arrival.
    acted_unit_ids_prev: Set[str] = Field(default_factory=set)
    game_over: bool = False
    winner: Optional[int] = None
    winning_team: Optional[int] = None
    # Why the game ended early without a winner (e.g. "no_win_possible"); None otherwise.
    end_reason: Optional[str] = None
    # Per team_id: whether allies share vision / explored / ally observation sections.
    # Missing keys default to True (shared).
    shared_ally_observations: Dict[int, bool] = Field(default_factory=dict)

    def team_shares_ally_observations(self, team_id: int) -> bool:
        """Return whether *team_id* shares ally vision/observations (default True)."""
        if team_id <= 0:
            return True
        return self.shared_ally_observations.get(team_id, True)

    def _live_entity_ids(self) -> Set[str]:
        """IDs of living units/structures and all resource nodes."""
        ids: Set[str] = set()
        for player in self.players:
            for unit in player.units:
                if not unit.is_dead:
                    ids.add(unit.id)
            for structure in player.structures:
                if not structure.is_dead:
                    ids.add(structure.id)
        for node in self.map.resource_nodes:
            ids.add(node.id)
        return ids

    def new_id(self) -> str:
        """Return an 8-character hex ID unused by any live entity."""
        taken = self._live_entity_ids()
        for _ in range(64):
            candidate = uuid.uuid4().hex[:8]
            if candidate not in taken:
                return candidate
        raise RuntimeError("Failed to allocate a unique entity ID")

    def get_player(self, player_id: int) -> Player:
        for p in self.players:
            if p.id == player_id:
                return p
        raise ValueError(f"No player with id {player_id}")

    def get_unit(self, unit_id: str) -> Optional[Unit]:
        for p in self.players:
            for u in p.units:
                if u.id == unit_id:
                    return u
        return None

    def get_structure(self, structure_id: str) -> Optional[Structure]:
        for p in self.players:
            for s in p.structures:
                if s.id == structure_id:
                    return s
        return None

    def get_resource_node(self, position: Tuple[int, int]) -> Optional[ResourceNode]:
        for rn in self.map.resource_nodes:
            if rn.position == position:
                return rn
        return None
