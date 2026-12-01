"""Economy bot: workers, extractors, expansions, then a delayed army."""

from __future__ import annotations

from textcraft.agents.scripted.base_bot import ScriptedBot
from textcraft.config.game_config import StructureType, UnitType
from textcraft.engine.entities import GameState, Player


class EconomyBot(ScriptedBot):
    """Prioritizes income and expansion before committing to attacks."""

    name = "economy"
    opening_worker_target = 8
    expanded_worker_target = 12
    attack_size = 8
    barracks_worker_threshold = 5
    expansion_worker_threshold = 6
    expansion_army_threshold = 2
    post_expansion_barracks_count = 2
    economy_threat_radius = 8

    def plan_orders(self, game_state: GameState, player: Player) -> None:
        self._run_opening_macro()
        self._run_army_plan()
        self._run_expansion_plan()
        self._run_post_expansion_plan()
        self._assign_economy_workers()
        self._run_combat_plan()

    def _run_opening_macro(self) -> None:
        self.ensure_extractor_count(1)
        self.train_workers_until(self._worker_target())
        if self.unit_count(UnitType.WORKER) >= self.barracks_worker_threshold:
            self.ensure_structure(
                StructureType.BARRACKS,
                1,
                max_radius=6,
                allow_harvest_pull=True,
            )
        if (
            self.structure_count(StructureType.BARRACKS) > 0
            and self.unit_count(UnitType.WORKER) >= self.barracks_worker_threshold
        ):
            self.ensure_extractor_count(2)

    def _assign_economy_workers(self) -> None:
        if self.structure_count(StructureType.BARRACKS) == 0:
            self.assign_idle_workers_to_harvest(reserve_idle_workers=1)
        else:
            self.assign_idle_workers_to_harvest()

    def _run_army_plan(self) -> None:
        rally = self.defensive_position()
        for barracks in self.completed_structures(StructureType.BARRACKS):
            self.order_set_rally(barracks, rally)
        self.produce_combat_units([
            UnitType.MARAUDER,
            UnitType.SOLDIER,
            UnitType.TANK,
            UnitType.ENFORCER,
        ])

    def _run_expansion_plan(self) -> None:
        combat_units = self.combat_units()
        if (
            self.unit_count(UnitType.WORKER) >= self.expansion_worker_threshold
            and len(combat_units) >= self.expansion_army_threshold
            and self.structure_count(
                StructureType.EXTRACTOR,
                include_incomplete=False,
            ) >= 1
        ):
            self.ensure_expansion_command_center(
                2,
                allow_harvest_pull=self.local_income_stalled(),
            )

    def _run_post_expansion_plan(self) -> None:
        if self.structure_count(StructureType.COMMAND_CENTER) < 2:
            return

        self.ensure_structure(
            StructureType.BARRACKS,
            self.post_expansion_barracks_count,
            max_radius=7,
        )
        combat_units = self.combat_units()
        if (
            self.structure_count(StructureType.BARRACKS, include_incomplete=False)
            and len(combat_units) >= 4
        ):
            if self.available_resources >= 225:
                self.ensure_structure(StructureType.TECH_LAB, 1, max_radius=7)
            if self.available_resources >= 225:
                self.ensure_structure(StructureType.MACHINE_SHOP, 1, max_radius=7)

    def _run_combat_plan(self) -> None:
        guard_position = self.economy_guard_position()
        combat_units = self.combat_units()
        economy_threats = self.visible_threats_near_economy(
            self.economy_threat_radius
        )
        if economy_threats and combat_units:
            self.attack_with_available_combat(economy_threats[0])
            return

        target = self.primary_enemy_target()
        if target and len(combat_units) >= self.attack_size:
            self.attack_with_available_combat(target)
        elif len(combat_units) >= self.attack_size:
            self.pressure_with_combat(
                self.primary_scout_position(),
                min_units=self.attack_size,
            )
        else:
            self.gather_or_hold_combat(guard_position)

    def _worker_target(self) -> int:
        if self.structure_count(StructureType.COMMAND_CENTER) >= 2:
            return self.expanded_worker_target
        return self.opening_worker_target
