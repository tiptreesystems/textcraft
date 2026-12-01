"""Scripted bots for the solo (v1) seat in 2v1 — one player owns two CCs."""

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
from textcraft.engine.entities import GameState, Player, Structure
from textcraft.engine.map import chebyshev_distance, is_passable


class TwoVOneBot(ScriptedBot):
    """Shared dual-CC adaptations for the solo 2v1 seat.

    Uses the centroid of both command centers as the strategic home so
    defense, scouting, and rallies cover both bases rather than only the
    first CC in list order.
    """

    name = "2v1"

    def home_position(self):
        ccs = self.command_centers(completed=True)
        if len(ccs) >= 2:
            return self.home_centroid()
        return super().home_position()

    def defensive_position(self):
        # Slightly closer to home than 1v1 — must cover two bases.
        return self.point_toward(self.home_position(), self.enemy_start_position(), 0.12)

    def economy_guard_position(self):
        ccs = self.command_centers(completed=True)
        if len(ccs) >= 2:
            return self.home_centroid()
        return super().economy_guard_position()


class TwoVOneRandomBot(TwoVOneBot):
    """Random legal-ish actions, biased to use both command centers."""

    name = "2v1_random"

    def plan_orders(self, game_state: GameState, player: Player) -> None:
        self._try_produce_random_units()
        self._try_build_random_structure()
        self.assign_idle_workers_to_harvest()
        self._try_move_idle_workers(game_state)
        self._try_order_random_combat_units(game_state)

    def _try_produce_random_units(self) -> None:
        _, player = self._context()
        completed_types = player.completed_structure_types()
        # Prefer CCs first so both bases keep training.
        structures = (
            self.command_centers(completed=True)
            + [
                s
                for s in self.own_structures(completed=True)
                if s.structure_type != StructureType.COMMAND_CENTER
            ]
        )
        for structure in structures:
            if structure.production_queue or self.rng.random() >= 0.5:
                continue
            producible = [
                unit_type
                for unit_type in UNIT_STATS
                if unit_type in PRODUCTION_MAP.get(structure.structure_type, set())
                and UNIT_PREREQUISITES.get(unit_type, frozenset()).issubset(
                    completed_types
                )
                and UNIT_STATS[unit_type].cost <= self.available_resources
            ]
            if producible:
                self.order_produce(structure, self.rng.choice(producible))

    def _try_build_random_structure(self) -> None:
        if self.rng.random() >= 0.3:
            return
        workers = self.idle_workers()
        if not workers:
            return
        _, player = self._context()
        completed_types = player.completed_structure_types()
        buildable = [
            structure_type
            for structure_type, stats in STRUCTURE_STATS.items()
            if stats.prerequisites.issubset(completed_types)
            and stats.cost <= self.available_resources
            # Solo already has two CCs — avoid third unless map needs it.
            and (
                structure_type != StructureType.COMMAND_CENTER
                or self.structure_count(StructureType.COMMAND_CENTER) < 2
            )
        ]
        if not buildable:
            return
        worker = self.rng.choice(workers)
        anchor_cc = self.nearest_command_center(worker.position)
        anchor = anchor_cc.position if anchor_cc else None
        self.rng.shuffle(buildable)
        for structure_type in buildable:
            position = self.find_build_position(
                worker, structure_type, anchor=anchor
            )
            if position and self.order_build(worker, structure_type, position):
                return

    def _try_move_idle_workers(self, game_state: GameState) -> None:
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


class TwoVOneRushBot(TwoVOneBot):
    """Fast dual-base rush: extractor → harvest → barracks/soldiers + workers.

    Opening mistakes to avoid (seen in 2v2 logs): spending the whole bank on
    two extractors, reserving idle workers for a barracks that never gets
    funded, and producing no army until mid-game. This bot builds one
    extractor immediately, keeps every worker harvesting, prioritizes the
    first barracks, then trains workers and soldiers in parallel.
    """

    name = "2v1_rush"
    opening_worker_target = 8  # ~4 per CC
    followup_worker_target = 12
    attack_size = 5
    opening_extractor_count = 1
    followup_extractor_count = 2
    barracks_per_cc = 1

    def __init__(self, seed: int = 0):
        super().__init__(seed)
        self._pressure_started = False
        self._game_state_marker: int | None = None

    def plan_orders(self, game_state: GameState, player: Player) -> None:
        self._reset_for_new_game(game_state)

        # 1) First extractor immediately — do not bankrupt on a second one yet.
        self.ensure_extractor_count(self.opening_extractor_count)

        # 2) Every idle worker harvests; never reserve idlers for construction
        #    (builds pull from harvest via allow_harvest_pull).
        self.assign_idle_workers_to_harvest()

        has_barracks = self.structure_count(StructureType.BARRACKS) > 0
        saving_for_barracks = (
            not has_barracks
            and self.structure_count(StructureType.EXTRACTOR) > 0
        )

        # 3) Opening: bank hard for the first barracks (no worker spend yet).
        if saving_for_barracks:
            self.ensure_structure(
                StructureType.BARRACKS,
                1,
                max_radius=5,
                allow_harvest_pull=True,
            )
        else:
            # Soldiers first so worker training cannot starve the rush.
            rally = self.forward_rally_position()
            for barracks in self.completed_structures(StructureType.BARRACKS):
                self.order_set_rally(barracks, rally)
            self.produce_combat_units([UnitType.SOLDIER])

            # Then keep CCs training workers with whatever is left.
            self.train_workers_until(self._current_worker_target())

            # Expand only after production has had a chance at the bank.
            if (
                self.unit_count(UnitType.SOLDIER) >= 2
                or self.available_resources
                >= STRUCTURE_STATS[StructureType.BARRACKS].cost
            ):
                self.ensure_structures_near_each_cc(
                    StructureType.BARRACKS,
                    self.barracks_per_cc,
                    max_radius=5,
                    allow_harvest_pull=True,
                )
            if has_barracks and (
                self.unit_count(UnitType.SOLDIER) >= 1
                or self.unit_count(UnitType.WORKER) >= self.opening_worker_target
            ):
                self.ensure_extractor_count(self.followup_extractor_count)

        # Re-assign anyone left idle after build pulls.
        self.assign_idle_workers_to_harvest()

        rally = self.forward_rally_position()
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


class TwoVOneDefensiveBot(TwoVOneBot):
    """Stable dual-base economy with home-centroid defense."""

    name = "2v1_defensive"
    worker_target = 10
    expanded_worker_target = 14
    threat_radius = 10
    visible_cc_attack_radius = 14
    visible_cc_attack_size = 6
    counterattack_army_size = 10
    safe_pressure_army_size = 7
    desperation_attack_size = 5
    economy_threat_radius = 10
    barracks_per_cc = 1
    extractor_target = 3

    def plan_orders(self, game_state: GameState, player: Player) -> None:
        self._run_macro_plan()
        saving_for_economy = self._should_save_for_extractor()
        if not saving_for_economy:
            self._run_tech_and_production()
        else:
            self._set_defensive_rally()
        self._assign_economy_workers()
        self._run_defense_plan(player)

    def _run_macro_plan(self) -> None:
        self.ensure_extractor_count(2)
        self.train_workers_until(self._worker_target())
        self.ensure_structures_near_each_cc(
            StructureType.BARRACKS,
            self.barracks_per_cc,
            max_radius=5,
            allow_harvest_pull=True,
        )
        if (
            self.structure_count(StructureType.BARRACKS) > 0
            and self.unit_count(UnitType.WORKER) >= 8
        ):
            self.ensure_extractor_count(self.extractor_target)
        self.repair_damaged_structures(max_workers=3)

    def _assign_economy_workers(self) -> None:
        if self.structure_count(StructureType.BARRACKS) == 0:
            self.assign_idle_workers_to_harvest(reserve_idle_workers=1)
        else:
            self.assign_idle_workers_to_harvest()

    def _run_tech_and_production(self) -> None:
        if (
            self.structure_count(StructureType.BARRACKS, include_incomplete=False)
            and len(self.combat_units()) >= 4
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
            self.order_attack(self.combat_units(), defensive_target)
            return

        nearby_cc = self._nearby_visible_enemy_command_center(player, defensive_pos)
        if (
            nearby_cc is not None
            and len(self.combat_units()) >= self.visible_cc_attack_size
        ):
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
        if self.structure_count(StructureType.EXTRACTOR) >= self.extractor_target:
            return self.expanded_worker_target
        return self.worker_target

    def _should_save_for_extractor(self) -> bool:
        if self.structure_count(StructureType.EXTRACTOR) >= self.extractor_target:
            return False
        if self.structure_count(StructureType.BARRACKS) == 0:
            return False
        if self.unit_count(UnitType.WORKER) < 8:
            return False
        return self.available_resources < STRUCTURE_STATS[StructureType.EXTRACTOR].cost

    def _is_economy_exhausted(self) -> bool:
        if self.own_units(UnitType.WORKER):
            return False
        if self.available_resources >= STRUCTURE_STATS[StructureType.BARRACKS].cost:
            return False
        return True

    def _favored_defensive_target(self):
        threats = self.enemy_targets_near(self.home_position(), self.threat_radius)
        # Also react to threats near either CC.
        for cc in self.command_centers(completed=True):
            threats.extend(
                self.enemy_targets_near(cc.position, self.threat_radius)
            )
        # Dedupe by id
        seen: set[str] = set()
        unique = []
        for t in threats:
            tid = getattr(t, "id", None)
            if tid is not None and tid in seen:
                continue
            if tid is not None:
                seen.add(tid)
            unique.append(t)
        threats = unique
        if not threats:
            return None

        own_combat = self.combat_units()
        if not own_combat:
            return None

        enemy_combat_near_home = [
            unit
            for unit in self.visible_enemy_targets()
            if hasattr(unit, "unit_type")
            and UNIT_STATS[unit.unit_type].can_attack
            and chebyshev_distance(unit.position, self.home_position())
            <= self.threat_radius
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
        visible_enemy_ccs: List[Structure] = []
        for enemy in self.enemy_players():
            for structure in enemy.structures:
                if (
                    not structure.is_dead
                    and structure.id in player.visible_enemy_struct_ids
                    and structure.structure_type == StructureType.COMMAND_CENTER
                    and chebyshev_distance(structure.position, defensive_pos)
                    <= self.visible_cc_attack_radius
                ):
                    visible_enemy_ccs.append(structure)
        if not visible_enemy_ccs:
            return None
        return min(
            visible_enemy_ccs,
            key=lambda structure: chebyshev_distance(
                defensive_pos, structure.position
            ),
        )

    def _target_damage_per_tick(self, target) -> int:
        if hasattr(target, "unit_type"):
            return UNIT_STATS[target.unit_type].damage
        return 0


class TwoVOneEconomyBot(TwoVOneBot):
    """Max dual-base income, then a larger delayed army (no third CC)."""

    name = "2v1_economy"
    opening_worker_target = 12
    late_worker_target = 16
    attack_size = 10
    barracks_worker_threshold = 8
    extractor_target = 4
    barracks_per_cc = 1
    post_macro_barracks_count = 3
    economy_threat_radius = 10

    def plan_orders(self, game_state: GameState, player: Player) -> None:
        self._run_opening_macro()
        self._run_army_plan()
        self._run_late_macro()
        self._assign_economy_workers()
        self._run_combat_plan()

    def _run_opening_macro(self) -> None:
        self.ensure_extractor_count(2)
        self.train_workers_until(self._worker_target())
        if self.unit_count(UnitType.WORKER) >= self.barracks_worker_threshold:
            self.ensure_structures_near_each_cc(
                StructureType.BARRACKS,
                self.barracks_per_cc,
                max_radius=6,
                allow_harvest_pull=True,
            )
        if (
            self.structure_count(StructureType.BARRACKS) > 0
            and self.unit_count(UnitType.WORKER) >= self.barracks_worker_threshold
        ):
            self.ensure_extractor_count(self.extractor_target)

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

    def _run_late_macro(self) -> None:
        if self.structure_count(StructureType.EXTRACTOR) < 3:
            return
        self.ensure_structure(
            StructureType.BARRACKS,
            self.post_macro_barracks_count,
            max_radius=7,
        )
        combat_units = self.combat_units()
        if (
            self.structure_count(StructureType.BARRACKS, include_incomplete=False)
            and len(combat_units) >= 5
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
        if self.structure_count(StructureType.EXTRACTOR) >= 3:
            return self.late_worker_target
        return self.opening_worker_target
