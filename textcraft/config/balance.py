"""Validated balance files. One resolved profile is loaded per Python process."""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from textcraft.config.types import UnitType, StructureType, UpgradeType, UnitStats, StructureStats

Nonnegative = Annotated[int, Field(strict=True, ge=0)]
Positive = Annotated[int, Field(strict=True, gt=0)]
Multiplier = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
Fraction = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]


class Constants(BaseModel):
    model_config = ConfigDict(extra='forbid')
    optics_vision_bonus: Nonnegative
    plating_hp_multiplier: Annotated[float, Field(strict=True, ge=1, allow_inf_nan=False)]
    long_range_attack_min_range: Nonnegative
    construction_refund_ratio: Fraction
    queue_refund_ratio: Fraction
    starting_resources: Nonnegative
    orbital_strike_cost: Positive
    orbital_strike_countdown: Positive
    orbital_strike_damage: Nonnegative
    orbital_strike_cooldown: Nonnegative
    orbital_strike_radius: Nonnegative
    orbital_strike_cc_min_hp: Nonnegative
    orbital_strike_designator_range: Nonnegative
    damage_variance: Fraction
    high_ground_damage_bonus: Multiplier
    uphill_damage_penalty: Fraction
    worker_repair_rate: Positive
    worker_repair_cost_per_tick: Nonnegative
    worker_carry_capacity: Positive
    income_window_ticks: Positive
    max_ticks: Positive
    expansion_threat_radius: Nonnegative
    ordnance_damage_multiplier: Annotated[float, Field(strict=True, ge=1, allow_inf_nan=False)]
    boosters_speed_bonus: Nonnegative
    unit_splash_radius: Nonnegative
    workers_per_command_center: Nonnegative
    rally_radius: Nonnegative


class BalanceConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    units: dict[UnitType, UnitStats]
    structures: dict[StructureType, StructureStats]
    matchups: dict[UnitType, dict[UnitType, Multiplier]]
    production: dict[StructureType, list[UnitType]]
    unit_prerequisites: dict[UnitType, list[StructureType]]
    upgrade_structure: dict[UpgradeType, StructureType]
    upgrade_cost: dict[UpgradeType, Positive]
    upgrade_time: dict[UpgradeType, Positive]
    boosters_unit_types: list[UnitType]
    constants: Constants

    @model_validator(mode='after')
    def complete_tables(self):
        for name, enum in [('units', UnitType), ('structures', StructureType),
                           ('unit_prerequisites', UnitType), ('upgrade_structure', UpgradeType),
                           ('upgrade_cost', UpgradeType), ('upgrade_time', UpgradeType)]:
            if set(getattr(self, name)) != set(enum):
                raise ValueError(f'{name} must contain every {enum.__name__}')
        produced = {u for units in self.production.values() for u in units}
        if produced != set(UnitType):
            raise ValueError('production must provide a producer for every unit')
        def visit(node, stack):
            if node in stack:
                raise ValueError('structure prerequisites contain a cycle')
            for parent in self.structures[node].prerequisites:
                visit(parent, stack | {node})
        for node in self.structures:
            visit(node, set())
        return self


class _UniqueLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node, deep=False):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise ValueError(f'duplicate balance key: {key}')
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def _read(path):
    data = yaml.load(Path(path).read_text(encoding='utf-8'), Loader=_UniqueLoader)
    if not isinstance(data, dict):
        raise ValueError(f'{path}: balance file must be a mapping')
    return data


def _merge(base, override):
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def load_balance(path: str | Path | None = None) -> BalanceConfig:
    """Read and validate a profile without changing the running game's balance."""
    default = Path(__file__).with_name('balance.yaml')
    try:
        base = _read(default)
        data = _merge(base, _read(path)) if path is not None else base
        return BalanceConfig.model_validate(data)
    except (ValueError, OSError, yaml.YAMLError) as exc:
        raise ValueError(f'Invalid balance config {path or default}: {exc}') from exc


@lru_cache(maxsize=1)
def active_balance() -> BalanceConfig:
    return load_balance(os.environ.get('TEXTCRAFT_BALANCE_CONFIG') or None)


def resolved_balance() -> dict:
    """JSON-compatible effective values, including legacy in-process stat patches."""
    from textcraft.config import game_config as gc
    data = active_balance().model_dump(mode='json')
    data['units'] = {k.value: v.model_dump(mode='json') for k, v in gc.UNIT_STATS.items()}
    data['structures'] = {k.value: v.model_dump(mode='json') for k, v in gc.STRUCTURE_STATS.items()}
    # Sets need deterministic ordering for stable hashes and saved metadata.
    for stats in data['structures'].values():
        stats['prerequisites'] = sorted(stats['prerequisites'])
    data['production'] = {k.value: sorted(u.value for u in v) for k, v in gc.PRODUCTION_MAP.items()}
    data['unit_prerequisites'] = {k.value: sorted(s.value for s in v) for k, v in gc.UNIT_PREREQUISITES.items()}
    for name in ('upgrade_structure', 'upgrade_cost', 'upgrade_time'):
        data[name] = {k.value: getattr(v, 'value', v) for k, v in getattr(gc, name.upper()).items()}
    data['boosters_unit_types'] = sorted(u.value for u in gc.BOOSTERS_UNIT_TYPES)
    data['matchups'] = {}
    for (a, b), value in gc.UNIT_MATCHUP_DAMAGE_MULTIPLIER.items():
        data['matchups'].setdefault(a.value, {})[b.value] = value
    data['constants'] = {k: getattr(gc, k.upper()) for k in data['constants']}
    return data


def balance_hash() -> str:
    return hashlib.sha256(json.dumps(resolved_balance(), sort_keys=True, separators=(',', ':')).encode()).hexdigest()
