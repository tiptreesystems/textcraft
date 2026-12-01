"""Defensive bot: stable economy, repairs, and home-position control."""

from __future__ import annotations

from textcraft.agents.scripted.base_bot import ScriptedBot
from textcraft.config.game_config import (
    STRUCTURE_STATS,
    UNIT_STATS,
    StructureType,
    UnitType,
)
from textcraft.engine.entities import GameState, Player, Structure
from textcraft.engine.map import chebyshev_distance


class DefensiveBot(ScriptedBot):
    """Builds a modest economy and keeps combat units near home."""

    name = "defensive"
    worker_target = 6
    expanded_worker_target = 9
    threat_radius = 8
    visible_cc_attack_radius = 12
    visible_cc_attack_size = 5
    expansion_army_threshold = 4
    expansion_cc_count = 2
    counterattack_army_size = 8
    safe_pressure_army_size = 5
    desperation_attack_size = 4
    economy_threat_radius = 8

    def plan_orders(self, game_state: GameState, player: Player) -> None:
        self._run_macro_plan()
        saving_for_economy = self._should_save_for_extractor()
        self._run_conservative_expansion()
        saving_for_expansion = self._should_save_for_expansion()
        if not saving_for_economy and not saving_for_expansion:
            self._run_tech_and_production()
        else:
            self._set_defensive_rally()
        self._assign_economy_workers()
        self._run_defense_plan(player)

    def _run_macro_plan(self) -> None:
        self.ensure_extractor_count(1)
        self.train_workers_until(self._worker_target())
        self.ensure_structure(
            StructureType.BARRACKS,
            1,
            max_radius=5,
            allow_harvest_pull=True,
        )
        if (
            self.structure_count(StructureType.BARRACKS) > 0
            and self.unit_count(UnitType.WORKER) >= 5
        ):
            self.ensure_extractor_count(2)

        self.repair_damaged_structures(max_workers=2)

    def _assign_economy_workers(self) -> None:
        if self.structure_count(StructureType.BARRACKS) == 0:
            self.assign_idle_workers_to_harvest(reserve_idle_workers=1)
        else:
            self.assign_idle_workers_to_harvest()

    def _run_tech_and_production(self) -> None:
        if (
            self.structure_count(StructureType.BARRACKS, include_incomplete=False)
            and len(self.combat_units()) >= 3
            and self.structure_count(StructureType.EXTRACTOR) >= 2
        ):
            self.ensure_structure(StructureType.TECH_LAB, 1, max_radius=6)

        self._set_defensive_rally()

        if self.structure_count(StructureType.TECH_LAB, include_incomplete=False):
            self.produce_combat_units([
                UnitType.MARAUDER,
                UnitType.SOLDIER,
                UnitType.ENFORCER,
            ])
        else:
            self.produce_combat_units([UnitType.SOLDIER, UnitType.ENFORCER])

    def _set_defensive_rally(self) -> None:
        defensive_pos = self.defensive_position()
        for barracks in self.completed_structures(StructureType.BARRACKS):
            self.order_set_rally(barracks, defensive_pos)

    def _run_conservative_expansion(self) -> None:
        if len(self.combat_units()) < self.expansion_army_threshold:
            return

        self.ensure_expansion_command_center(
            self.expansion_cc_count,
            allow_harvest_pull=self.local_income_stalled(),
        )

    def _run_defense_plan(self, player: Player) -> None:
        defensive_pos = self.defensive_position()
        economy_threats = self.visible_threats_near_economy(
            self.economy_threat_radius
        )
        if economy_threats and self.combat_units():
            self.order_attack(self.combat_units(), economy_threats[0])
            return

        defensive_target = self._favored_defensive_target()
        if defensive_target is not None:
            self.order_attack(
                self.combat_units(),
                defensive_target,
            )
            return

        nearby_cc = self._nearby_visible_enemy_command_center(player, defensive_pos)
        if nearby_cc is not None and len(self.combat_units()) >= self.visible_cc_attack_size:
            self.order_attack(self.combat_units(), nearby_cc)
            return

        if len(self.combat_units()) >= self.counterattack_army_size:
            if self.pressure_with_combat(
                self.primary_scout_position(),
                min_units=self.counterattack_army_size,
            ):
                return

        if len(self.combat_units()) >= self.safe_pressure_army_size:
            if self.pressure_with_combat(
                self.primary_scout_position(),
                min_units=self.safe_pressure_army_size,
            ):
                return

        if (
            self._is_economy_exhausted()
            and len(self.combat_units()) >= self.desperation_attack_size
        ):
            if self.pressure_with_combat(
                self.primary_scout_position(),
                min_units=self.desperation_attack_size,
            ):
                return

        self.gather_or_hold_combat(defensive_pos)

    def _worker_target(self) -> int:
        if self.structure_count(StructureType.COMMAND_CENTER) >= 2:
            return self.expanded_worker_target
        return self.worker_target

    def _should_save_for_extractor(self) -> bool:
        if self.structure_count(StructureType.EXTRACTOR) >= 2:
            return False
        if self.structure_count(StructureType.BARRACKS) == 0:
            return False
        if self.unit_count(UnitType.WORKER) < 5:
            return False
        return self.available_resources < STRUCTURE_STATS[StructureType.EXTRACTOR].cost

    def _should_save_for_expansion(self) -> bool:
        if self.structure_count(StructureType.COMMAND_CENTER) >= self.expansion_cc_count:
            return False
        if len(self.combat_units()) < self.expansion_army_threshold:
            return False
        if self.structure_count(StructureType.EXTRACTOR, include_incomplete=False) < 2:
            return False
        return self.available_resources < STRUCTURE_STATS[StructureType.COMMAND_CENTER].cost

    def _is_economy_exhausted(self) -> bool:
        if self.own_units(UnitType.WORKER):
            return False
        if self.available_resources >= STRUCTURE_STATS[StructureType.COMMAND_CENTER].cost:
            return False
        return True

    def _favored_defensive_target(self):
        threats = self.enemy_targets_near(self.home_position(), self.threat_radius)
        if not threats:
            return None

        own_combat = self.combat_units()
        if not own_combat:
            return None

        enemy_combat_near_home = [
            unit for unit in self.visible_enemy_targets()
            if hasattr(unit, "unit_type")
            and UNIT_STATS[unit.unit_type].can_attack
            and chebyshev_distance(unit.position, self.home_position()) <= self.threat_radius
        ]
        if len(own_combat) < len(enemy_combat_near_home) + 1:
            return None

        return min(
            threats,
            key=lambda target: (
                -self._target_damage_per_tick(target),
                chebyshev_distance(self.home_position(), target.position),
            ),
        )

    def _nearby_visible_enemy_command_center(
        self,
        player: Player,
        defensive_pos,
    ) -> Structure | None:
        enemy_player = self.enemy_player()
        if enemy_player is None:
            return None

        visible_enemy_ccs = [
            structure for structure in enemy_player.structures
            if not structure.is_dead
            and structure.id in player.visible_enemy_struct_ids
            and structure.structure_type == StructureType.COMMAND_CENTER
            and chebyshev_distance(
                structure.position,
                defensive_pos,
            ) <= self.visible_cc_attack_radius
        ]
        if not visible_enemy_ccs:
            return None
        return min(
            visible_enemy_ccs,
            key=lambda structure: chebyshev_distance(defensive_pos, structure.position),
        )

    def _target_damage_per_tick(self, target) -> int:
        if hasattr(target, "unit_type"):
            return UNIT_STATS[target.unit_type].damage
        if hasattr(target, "structure_type"):
            return 0
        return 0
