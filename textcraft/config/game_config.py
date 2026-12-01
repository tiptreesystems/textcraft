"""Compatibility exports backed by the process's validated balance config."""
from typing import Dict

from textcraft.config.types import (
    UnitType, StructureType, TerrainType, UpgradeType,
    AlertType, UnitStats, StructureStats,
)
from textcraft.config.balance import active_balance, balance_hash, resolved_balance

TERRAIN_CHARS: Dict[str, TerrainType] = {
    ".": TerrainType.OPEN,
    "^": TerrainType.HIGH_GROUND,
    "/": TerrainType.RAMP,
    "#": TerrainType.IMPASSABLE,
    "r": TerrainType.RESOURCE_LOW,
    "R": TerrainType.RESOURCE_HIGH,
}


_balance = active_balance()
UNIT_STATS = _balance.units
STRUCTURE_STATS = _balance.structures
PRODUCTION_MAP = {k: set(v) for k, v in _balance.production.items()}
UNIT_PREREQUISITES = {k: frozenset(v) for k, v in _balance.unit_prerequisites.items()}
UPGRADE_STRUCTURE = _balance.upgrade_structure
UPGRADE_COST = _balance.upgrade_cost
UPGRADE_TIME = _balance.upgrade_time
BOOSTERS_UNIT_TYPES = frozenset(_balance.boosters_unit_types)
UNIT_MATCHUP_DAMAGE_MULTIPLIER = {
    (a, b): m for a, targets in _balance.matchups.items() for b, m in targets.items()
}
# Retained compatibility names; the matchup table is authoritative.
# MATCHUP_DAMAGE_BONUS/PENALTY are unused legacy exports, not active rules.
MATCHUP_DAMAGE_BONUS = 0.20
MATCHUP_DAMAGE_PENALTY = 0.20
SOLDIER_VS_STRIKER_BONUS = round(UNIT_MATCHUP_DAMAGE_MULTIPLIER.get((UnitType.SOLDIER, UnitType.STRIKER), 1) - 1, 12)
STRIKER_VS_SOLDIER_PENALTY = round(1 - UNIT_MATCHUP_DAMAGE_MULTIPLIER.get((UnitType.STRIKER, UnitType.SOLDIER), 1), 12)
SOLDIER_VS_MARAUDER_PENALTY = round(1 - UNIT_MATCHUP_DAMAGE_MULTIPLIER.get((UnitType.SOLDIER, UnitType.MARAUDER), 1), 12)
MARAUDER_VS_SOLDIER_BONUS = round(UNIT_MATCHUP_DAMAGE_MULTIPLIER.get((UnitType.MARAUDER, UnitType.SOLDIER), 1) - 1, 12)
STRIKER_VS_MARAUDER_BONUS = round(UNIT_MATCHUP_DAMAGE_MULTIPLIER.get((UnitType.STRIKER, UnitType.MARAUDER), 1) - 1, 12)
MARAUDER_VS_STRIKER_PENALTY = round(1 - UNIT_MATCHUP_DAMAGE_MULTIPLIER.get((UnitType.MARAUDER, UnitType.STRIKER), 1), 12)
# All scalar exports (DAMAGE_VARIANCE, ORBITAL_STRIKE_COST, ...).
globals().update({name.upper(): value for name, value in _balance.constants.model_dump().items()})


def unit_matchup_damage_multiplier(attacker: UnitType, target: UnitType) -> float:
    return UNIT_MATCHUP_DAMAGE_MULTIPLIER.get((attacker, target), 1.0)
