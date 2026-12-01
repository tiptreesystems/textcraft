"""Random bot: issues varied legal-ish actions each tick."""

from __future__ import annotations

from typing import Any, List

from textcraft.agents.scripted.base_bot import ScriptedBot
from textcraft.config.game_config import (
    PRODUCTION_MAP,
    STRUCTURE_STATS,
    UNIT_PREREQUISITES,
    UNIT_STATS,
    StructureType,
    UnitType,
)
from textcraft.engine.entities import GameState, Player
from textcraft.engine.map import is_passable


class RandomBot(ScriptedBot):
    """
    Issues random legal-ish actions each tick.

    Useful as a baseline and for testing that the engine handles varied inputs
    without crashing.
    """

    name = "random"

    def plan_orders(self, game_state: GameState, player: Player) -> None:
        self._try_produce_random_units()
        self._try_build_random_structure()
        self.assign_idle_workers_to_harvest()
        self._try_move_idle_workers(game_state)
        self._try_order_random_combat_units(game_state)

    def _try_produce_random_units(self) -> None:
        _, player = self._context()
        completed_types = player.completed_structure_types()
        for structure in self.own_structures(completed=True):
            if structure.production_queue or self.rng.random() >= 0.5:
                continue
            producible = [
                unit_type for unit_type in UNIT_STATS
                if unit_type in self._producible_from(structure.structure_type)
                and UNIT_PREREQUISITES.get(unit_type, frozenset()).issubset(
                    completed_types
                )
                and UNIT_STATS[unit_type].cost <= self.available_resources
            ]
            if producible:
                self.order_produce(structure, self.rng.choice(producible))

    def _producible_from(self, structure_type: StructureType) -> set[UnitType]:
        return PRODUCTION_MAP.get(structure_type, set())

    def _try_build_random_structure(self) -> None:
        if self.rng.random() >= 0.3:
            return

        workers = self.idle_workers()
        if not workers:
            return

        _, player = self._context()
        completed_types = player.completed_structure_types()
        buildable = [
            structure_type for structure_type, stats in STRUCTURE_STATS.items()
            if stats.prerequisites.issubset(completed_types)
            and stats.cost <= self.available_resources
        ]
        if not buildable:
            return

        worker = self.rng.choice(workers)
        self.rng.shuffle(buildable)
        for structure_type in buildable:
            position = self.find_build_position(worker, structure_type)
            if position and self.order_build(worker, structure_type, position):
                return

    def _try_move_idle_workers(self, game_state: GameState) -> None:
        """Nudge idle workers when they have no extractor work available."""
        if self.available_extractors():
            return
        if self.rng.random() < 0.7:
            return

        workers = self.idle_workers()
        if not workers:
            return

        count = min(len(workers), self.rng.randint(1, 2))
        selected = self.rng.sample(workers, count)

        for _ in range(20):
            target = (
                self.rng.randint(0, game_state.map.width - 1),
                self.rng.randint(0, game_state.map.height - 1),
            )
            if is_passable(game_state.map, target[0], target[1]):
                if self.order_move(selected, target, require_idle=True):
                    return

    def _try_order_random_combat_units(self, game_state: GameState) -> None:
        combat_units = self.combat_units(idle_only=True)
        if not combat_units or self.rng.random() >= 0.5:
            return

        count = self.rng.randint(1, len(combat_units))
        selected = self.rng.sample(combat_units, count)
        targets: List[Any] = self.visible_enemy_targets()
        if targets and self.rng.random() < 0.5:
            self.order_attack(selected, self.rng.choice(targets), require_idle=True)
            return

        for _ in range(20):
            target = (
                self.rng.randint(0, game_state.map.width - 1),
                self.rng.randint(0, game_state.map.height - 1),
            )
            if is_passable(game_state.map, target[0], target[1]):
                if self.order_move(selected, target, require_idle=True):
                    return
