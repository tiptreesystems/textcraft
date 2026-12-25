"""Reference community ScriptedBot submission."""

from __future__ import annotations

from textcraft.agents.scripted.base_bot import ScriptedBot
from textcraft.config.game_config import StructureType, UnitType
from textcraft.engine.entities import GameState, Player
from textcraft.engine.map import chebyshev_distance


class FlankPressureBot(ScriptedBot):
    """Saturates an extractor to 6 workers, then pressures with marauders and soldiers."""

    name = "example_flank_bot"
    worker_target = 6
    attack_size = 5

    def plan_orders(self, game_state: GameState, player: Player) -> None:
        self.ensure_extractor_count(1)
        self.train_workers_until(self.worker_target)
        self.ensure_structure(
            StructureType.BARRACKS,
            1,
            max_radius=5,
            allow_harvest_pull=True,
        )
        if self.available_resources >= 180:
            self.ensure_structure(StructureType.BARRACKS, 2, max_radius=6)

        if self.structure_count(StructureType.BARRACKS) == 0:
            self.assign_idle_workers_to_harvest(reserve_idle_workers=1)
        else:
            self.assign_idle_workers_to_harvest()

        rally = self.forward_rally_position()
        for barracks in self.completed_structures(StructureType.BARRACKS):
            self.order_set_rally(barracks, rally)

        self.produce_combat_units([UnitType.MARAUDER, UnitType.SOLDIER, UnitType.SCOUT])

        combat_units = self.combat_units()
        target = self.primary_enemy_target()
        if target and len(combat_units) >= 3:
            self.attack_with_available_combat(target)
            return

        if len(combat_units) >= self.attack_size:
            if self.pressure_with_combat(self.primary_scout_position(), min_units=self.attack_size):
                return

        idle_attackers = self.combat_units(idle_only=True)
        if idle_attackers:
            if any(chebyshev_distance(u.position, rally) > 1 for u in idle_attackers):
                self.order_move(idle_attackers, rally, require_idle=True)
            else:
                self.order_hold(idle_attackers, require_idle=True)
