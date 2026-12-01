"""Game configuration: enums, unit/structure stats, tech tree, constants."""

from __future__ import annotations

from enum import Enum
from typing import Dict, FrozenSet, Set, Tuple

from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class UnitType(str, Enum):
    WORKER = "worker"
    SCOUT = "scout"
    SOLDIER = "soldier"
    MARAUDER = "marauder"
    STRIKER = "striker"
    ENFORCER = "enforcer"
    TANK = "tank"


class StructureType(str, Enum):
    COMMAND_CENTER = "command_center"
    EXTRACTOR = "extractor"
    BARRACKS = "barracks"
    TECH_LAB = "tech_lab"
    MACHINE_SHOP = "machine_shop"
    WEAPONS_LAB = "weapons_lab"


class TerrainType(str, Enum):
    OPEN = "open"
    HIGH_GROUND = "high_ground"
    RAMP = "ramp"
    IMPASSABLE = "impassable"
    RESOURCE_LOW = "resource_low"
    RESOURCE_HIGH = "resource_high"


class UpgradeType(str, Enum):
    OPTICS = "optics"
    PLATING = "plating"
    BOOSTERS = "boosters"
    ORDNANCE = "ordnance"


class AlertType(str, Enum):
    UNITS_UNDER_ATTACK = "units_under_attack"
    STRUCTURE_UNDER_ATTACK = "structure_under_attack"
    UNIT_LOST = "unit_lost"
    STRUCTURE_LOST = "structure_lost"
    UNIT_DESTROYED = "unit_destroyed"
    STRUCTURE_DESTROYED = "structure_destroyed"
    # Legacy replay values retained for backward compatibility.
    ENEMY_KILLED = "enemy_killed"
    ENEMY_STRUCTURE_DESTROYED = "enemy_structure_destroyed"
    CONSTRUCTION_COMPLETE = "construction_complete"
    PRODUCTION_COMPLETE = "production_complete"
    RESEARCH_COMPLETE = "research_complete"
    ENEMY_SPOTTED = "enemy_spotted"
    ENEMY_STRUCTURE_SPOTTED = "enemy_structure_spotted"
    ORBITAL_STRIKE_DETECTED = "orbital_strike_detected"
    ORBITAL_STRIKE_IMPACT = "orbital_strike_impact"
    EXPANSION_UNDER_THREAT = "expansion_under_threat"
    ORDER_FAILED = "order_failed"
    REPAIR_STALLED_NO_RESOURCES = "repair_stalled_no_resources"
    ATTACK_TARGET_UNREACHABLE = "attack_target_unreachable"
    RESOURCE_DEPLETED = "resource_depleted"


# ---------------------------------------------------------------------------
# Stat models
# ---------------------------------------------------------------------------

class UnitStats(BaseModel):
    hp: int
    damage: int
    range: int
    speed: int
    vision: int
    cost: int
    build_time: int
    tier: int
    attack_cooldown: int = 0  # ticks between attacks
    is_area_damage: bool = False
    min_range: int = 0
    can_attack: bool = True


class StructureStats(BaseModel):
    hp: int
    cost: int
    build_time: int
    vision: int
    prerequisites: FrozenSet[StructureType] = frozenset()


# ---------------------------------------------------------------------------
# Terrain char mapping
# ---------------------------------------------------------------------------

TERRAIN_CHARS: Dict[str, TerrainType] = {
    ".": TerrainType.OPEN,
    "^": TerrainType.HIGH_GROUND,
    "/": TerrainType.RAMP,
    "#": TerrainType.IMPASSABLE,
    "r": TerrainType.RESOURCE_LOW,
    "R": TerrainType.RESOURCE_HIGH,
}


# ---------------------------------------------------------------------------
# Unit stats table
# ---------------------------------------------------------------------------

UNIT_STATS: Dict[UnitType, UnitStats] = {
    UnitType.WORKER: UnitStats(
        hp=25, damage=0, range=0, speed=2, vision=2,
        cost=25, build_time=2, tier=0, can_attack=False,
    ),
    UnitType.SCOUT: UnitStats(
        hp=20, damage=3, range=1, speed=4, vision=6,
        cost=25, build_time=2, tier=1,
        attack_cooldown=2,
    ),
    UnitType.SOLDIER: UnitStats(
        hp=40, damage=10, range=2, speed=2, vision=3,
        cost=50, build_time=3, tier=1,
        attack_cooldown=2,
    ),
    UnitType.MARAUDER: UnitStats(
        hp=30, damage=15, range=4, speed=2, vision=4,
        cost=60, build_time=3, tier=1,
        attack_cooldown=2,
    ),
    UnitType.STRIKER: UnitStats(
        hp=35, damage=8, range=1, speed=3, vision=3,
        cost=40, build_time=2, tier=1,
        attack_cooldown=2,
    ),
    UnitType.ENFORCER: UnitStats(
        hp=80, damage=15, range=1, speed=1, vision=3,
        cost=100, build_time=4, tier=2,
        attack_cooldown=3,
    ),
    UnitType.TANK: UnitStats(
        hp=45, damage=12, range=6, speed=1, vision=5,
        cost=150, build_time=5, tier=2,
        attack_cooldown=4,
        is_area_damage=True, min_range=3,
    ),
}


# ---------------------------------------------------------------------------
# Unit matchup damage (soldier / striker / marauder triangle)
# Applied to final rolled outgoing damage vs enemy units.
# ---------------------------------------------------------------------------

MATCHUP_DAMAGE_BONUS: float = 0.20
MATCHUP_DAMAGE_PENALTY: float = 0.20
SOLDIER_VS_STRIKER_BONUS: float = 0.30
STRIKER_VS_SOLDIER_PENALTY: float = 0.30
SOLDIER_VS_MARAUDER_PENALTY: float = 0.40
MARAUDER_VS_SOLDIER_BONUS: float = 0.40
STRIKER_VS_MARAUDER_BONUS: float = 0.20
MARAUDER_VS_STRIKER_PENALTY: float = 0.20

UNIT_MATCHUP_DAMAGE_MULTIPLIER: Dict[Tuple[UnitType, UnitType], float] = {
    (UnitType.SOLDIER, UnitType.STRIKER): 1.0 + SOLDIER_VS_STRIKER_BONUS,
    (UnitType.SOLDIER, UnitType.MARAUDER): 1.0 - SOLDIER_VS_MARAUDER_PENALTY,
    (UnitType.STRIKER, UnitType.MARAUDER): 1.0 + STRIKER_VS_MARAUDER_BONUS,
    (UnitType.STRIKER, UnitType.SOLDIER): 1.0 - STRIKER_VS_SOLDIER_PENALTY,
    (UnitType.MARAUDER, UnitType.SOLDIER): 1.0 + MARAUDER_VS_SOLDIER_BONUS,
    (UnitType.MARAUDER, UnitType.STRIKER): 1.0 - MARAUDER_VS_STRIKER_PENALTY,
}


def unit_matchup_damage_multiplier(attacker: UnitType, target: UnitType) -> float:
    """Return outgoing damage multiplier for attacker vs target (1.0 if no matchup)."""
    return UNIT_MATCHUP_DAMAGE_MULTIPLIER.get((attacker, target), 1.0)


# ---------------------------------------------------------------------------
# Structure stats table
# ---------------------------------------------------------------------------

STRUCTURE_STATS: Dict[StructureType, StructureStats] = {
    StructureType.COMMAND_CENTER: StructureStats(
        hp=500, cost=400, build_time=20, vision=4,
    ),
    StructureType.EXTRACTOR: StructureStats(
        hp=150, cost=100, build_time=5, vision=2,
    ),
    StructureType.BARRACKS: StructureStats(
        hp=200, cost=150, build_time=8, vision=3,
    ),
    StructureType.TECH_LAB: StructureStats(
        hp=180, cost=200, build_time=10, vision=2,
        prerequisites=frozenset({StructureType.BARRACKS}),
    ),
    StructureType.MACHINE_SHOP: StructureStats(
        hp=180, cost=200, build_time=10, vision=2,
        prerequisites=frozenset({StructureType.BARRACKS}),
    ),
    StructureType.WEAPONS_LAB: StructureStats(
        hp=200, cost=500, build_time=15, vision=2,
        prerequisites=frozenset({StructureType.TECH_LAB, StructureType.MACHINE_SHOP}),
    ),
}


# ---------------------------------------------------------------------------
# Production / tech tree
# ---------------------------------------------------------------------------

# Which structure types can produce which unit types
PRODUCTION_MAP: Dict[StructureType, Set[UnitType]] = {
    StructureType.COMMAND_CENTER: {UnitType.WORKER},
    StructureType.BARRACKS: {
        UnitType.SCOUT,
        UnitType.SOLDIER,
        UnitType.MARAUDER,
        UnitType.STRIKER,
        UnitType.ENFORCER,
        UnitType.TANK,
    },
}

# Which completed structures the player needs to unlock each unit type
UNIT_PREREQUISITES: Dict[UnitType, FrozenSet[StructureType]] = {
    UnitType.WORKER: frozenset(),
    UnitType.SCOUT: frozenset({StructureType.BARRACKS}),
    UnitType.SOLDIER: frozenset({StructureType.BARRACKS}),
    UnitType.MARAUDER: frozenset({StructureType.BARRACKS}),
    UnitType.STRIKER: frozenset({StructureType.BARRACKS}),
    UnitType.ENFORCER: frozenset({StructureType.BARRACKS, StructureType.MACHINE_SHOP}),
    UnitType.TANK: frozenset({StructureType.BARRACKS, StructureType.MACHINE_SHOP}),
}

# Which structure hosts each upgrade's research
UPGRADE_STRUCTURE: Dict[UpgradeType, StructureType] = {
    UpgradeType.OPTICS: StructureType.TECH_LAB,
    UpgradeType.PLATING: StructureType.TECH_LAB,
    UpgradeType.BOOSTERS: StructureType.MACHINE_SHOP,
    UpgradeType.ORDNANCE: StructureType.MACHINE_SHOP,
}

# Research cost and time
UPGRADE_COST: Dict[UpgradeType, int] = {
    UpgradeType.OPTICS: 100,
    UpgradeType.PLATING: 150,
    UpgradeType.BOOSTERS: 100,
    UpgradeType.ORDNANCE: 150,
}

UPGRADE_TIME: Dict[UpgradeType, int] = {
    UpgradeType.OPTICS: 10,
    UpgradeType.PLATING: 12,
    UpgradeType.BOOSTERS: 10,
    UpgradeType.ORDNANCE: 12,
}


# ---------------------------------------------------------------------------
# Game constants
# ---------------------------------------------------------------------------

CANCELLATION_REFUND_RATIO: float = 0.75
STARTING_RESOURCES: int = 200

ORBITAL_STRIKE_COST: int = 300
ORBITAL_STRIKE_COUNTDOWN: int = 5
ORBITAL_STRIKE_DAMAGE: int = 200
ORBITAL_STRIKE_COOLDOWN: int = 30
ORBITAL_STRIKE_RADIUS: int = 1  # 3×3 = center ± 1

DAMAGE_VARIANCE: float = 0.25
HIGH_GROUND_DAMAGE_BONUS: float = 0.25
WORKER_REPAIR_RATE: int = 5
WORKER_REPAIR_COST_PER_TICK: int = 1

WORKER_CARRY_CAPACITY: int = 8

MAX_TICKS: int = 500
DETAIL_REQUESTS_PER_TICK: int = 2
EXPANSION_THREAT_RADIUS: int = 5
