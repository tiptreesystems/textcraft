"""Enums and stat models shared by balance validation and gameplay."""

from __future__ import annotations

from enum import Enum
from typing import FrozenSet

from pydantic import BaseModel, ConfigDict, Field, model_validator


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
    ORBITAL_STRIKE_CANCELLED = "orbital_strike_cancelled"
    BUILD_CANCELLED = "build_cancelled"
    EXPANSION_UNDER_THREAT = "expansion_under_threat"
    ORDER_FAILED = "order_failed"
    REPAIR_STALLED_NO_RESOURCES = "repair_stalled_no_resources"
    ATTACK_TARGET_UNREACHABLE = "attack_target_unreachable"
    ATTACK_TARGET_LOST = "attack_target_lost"
    RESOURCE_DEPLETED = "resource_depleted"


# ---------------------------------------------------------------------------
# Stat models
# ---------------------------------------------------------------------------

class UnitStats(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hp: int = Field(gt=0, strict=True)
    damage: int = Field(ge=0, strict=True)
    range: int = Field(ge=0, strict=True)
    speed: int = Field(ge=0, strict=True)
    vision: int = Field(ge=0, strict=True)
    cost: int = Field(gt=0, strict=True)
    build_time: int = Field(gt=0, strict=True)
    tier: int = Field(ge=0, strict=True)
    attack_cooldown: int = Field(default=0, ge=0, strict=True)  # ticks between attacks
    is_area_damage: bool = Field(default=False, strict=True)
    min_range: int = Field(default=0, ge=0, strict=True)
    can_attack: bool = Field(default=True, strict=True)
    # Idle or holding units fire at an enemy unit in range without being ordered (see combat.py).
    auto_fire: bool = Field(default=False, strict=True)
    # Damage dealt to structures is multiplied by this (tanks: siege).
    structure_damage_multiplier: float = Field(default=1.0, ge=0, strict=True, allow_inf_nan=False)
    # Fraction of damage ignored from enemy unit attacks with range >= LONG_RANGE_ATTACK_MIN_RANGE.
    long_range_damage_reduction: float = Field(default=0.0, ge=0, le=1, strict=True, allow_inf_nan=False)

    @model_validator(mode="after")
    def valid_range(self):
        if self.min_range > self.range:
            raise ValueError("min_range cannot exceed range")
        return self


class StructureStats(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hp: int = Field(gt=0, strict=True)
    cost: int = Field(gt=0, strict=True)
    build_time: int = Field(gt=0, strict=True)
    vision: int = Field(ge=0, strict=True)
    damage: int = Field(default=0, ge=0, strict=True)
    range: int = Field(default=0, ge=0, strict=True)
    attack_cooldown: int = Field(default=0, ge=0, strict=True)  # ticks between automatic attacks
    prerequisites: FrozenSet[StructureType] = frozenset()
