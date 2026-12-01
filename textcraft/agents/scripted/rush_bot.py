"""Rush bot: early combat pressure with a macro follow-up."""

from __future__ import annotations

from textcraft.agents.scripted.base_bot import ScriptedBot
from textcraft.config.game_config import STRUCTURE_STATS, StructureType, UnitType
from textcraft.engine.entities import GameState, Player
from textcraft.engine.map import chebyshev_distance


class RushBot(ScriptedBot):
    """Applies early pressure, then transitions into a modest economy."""

    name = "rush"
    opening_worker_target = 4
    followup_worker_target = 7
    attack_size = 3
    followup_extractor_count = 2
    followup_cc_count = 2
    followup_expansion_workers = 6
    followup_expansion_army = 2
    second_barracks_resource_threshold = 200

    def __init__(self, seed: int = 0):
        super().__init__(seed)
        self._pressure_started = False
        self._game_state_marker: int | None = None

    def plan_orders(self, game_state: GameState, player: Player) -> None:
        self._reset_for_new_game(game_state)
        self.ensure_extractor_count(1)
        self.train_workers_until(self._current_worker_target())

        self.ensure_structure(
            StructureType.BARRACKS,
            1,
            max_radius=5,
            allow_harvest_pull=True,
        )
        if self._pressure_started:
            self._run_macro_followup()

        saving_for_expansion = self._should_save_for_expansion()
        if (
            not saving_for_expansion
            and self.available_resources >= self.second_barracks_resource_threshold
        ):
            self.ensure_structure(StructureType.BARRACKS, 2, max_radius=6)

        if self.structure_count(StructureType.BARRACKS) == 0:
            self.assign_idle_workers_to_harvest(reserve_idle_workers=1)
        else:
            self.assign_idle_workers_to_harvest()

        rally = self.forward_rally_position()
        for barracks in self.completed_structures(StructureType.BARRACKS):
            self.order_set_rally(barracks, rally)
        if not saving_for_expansion:
            self.produce_combat_units([UnitType.SOLDIER, UnitType.SCOUT])

        combat_units = self.combat_units()
        target = self.primary_enemy_target()
        if target and len(combat_units) >= self.attack_size:
            self._pressure_started = True
            self.attack_with_available_combat(target)
            return

        if len(combat_units) >= self.attack_size:
            self._pressure_started = True
            if self.pressure_with_combat(
                self.primary_scout_position(),
                min_units=self.attack_size,
            ):
                return

        if self._pressure_started or self.local_income_stalled():
            if self.pressure_with_combat(self.primary_scout_position()):
                return

        idle_attackers = self.combat_units(idle_only=True)
        if idle_attackers:
            if any(
                chebyshev_distance(unit.position, rally) > 1
                for unit in idle_attackers
            ):
                self.order_move(idle_attackers, rally, require_idle=True)
            else:
                self.order_hold(idle_attackers, require_idle=True)

    def _reset_for_new_game(self, game_state: GameState) -> None:
        marker = id(game_state)
        if self._game_state_marker != marker:
            self._pressure_started = False
            self._game_state_marker = marker

    def _current_worker_target(self) -> int:
        if self._pressure_started:
            return self.followup_worker_target
        return self.opening_worker_target

    def _run_macro_followup(self) -> None:
        if self.unit_count(UnitType.WORKER) >= 5:
            self.ensure_extractor_count(self.followup_extractor_count)

        if (
            self.unit_count(UnitType.WORKER) >= self.followup_expansion_workers
            and len(self.combat_units()) >= self.followup_expansion_army
            and self.structure_count(
                StructureType.EXTRACTOR,
                include_incomplete=False,
            ) >= 1
        ):
            self.ensure_expansion_command_center(
                self.followup_cc_count,
                allow_harvest_pull=self.local_income_stalled(),
            )

    def _should_save_for_expansion(self) -> bool:
        if not self._pressure_started:
            return False
        if self.structure_count(StructureType.COMMAND_CENTER) >= self.followup_cc_count:
            return False
        if self.unit_count(UnitType.WORKER) < self.followup_expansion_workers:
            return False
        if len(self.combat_units()) < self.followup_expansion_army:
            return False
        if (
            self.structure_count(StructureType.EXTRACTOR, include_incomplete=False)
            < self.followup_extractor_count
        ):
            return False
        return self.available_resources < STRUCTURE_STATS[StructureType.COMMAND_CENTER].cost
