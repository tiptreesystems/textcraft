"""Per-game metrics collected during match execution."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any, Dict, List, Optional

from textcraft.config.game_config import AlertType, StructureType, UnitType
from textcraft.engine.entities import GameState


class MetricsTracker:
    """Accumulates tournament metrics tick-by-tick."""

    def __init__(self) -> None:
        self.order_failed_p1 = 0
        self.order_failed_p2 = 0
        self.first_blood_tick: Optional[int] = None
        self.tech_lab_tick_p1: Optional[int] = None
        self.tech_lab_tick_p2: Optional[int] = None
        self.machine_shop_tick_p1: Optional[int] = None
        self.machine_shop_tick_p2: Optional[int] = None
        self.weapons_lab_tick_p1: Optional[int] = None
        self.weapons_lab_tick_p2: Optional[int] = None
        self.peak_resources_p1 = 0
        self.peak_resources_p2 = 0
        self.max_resource_deficit_p1 = 0  # how far behind p1 was vs p2
        self.max_resource_deficit_p2 = 0
        self._tick_log: List[Dict[str, Any]] = []

    def record_tick(
        self,
        state: GameState,
        orders: Optional[Dict[int, List[Dict[str, Any]]]] = None,
    ) -> None:
        tick = state.tick
        p1 = state.get_player(1)
        p2 = state.get_player(2)

        self.peak_resources_p1 = max(self.peak_resources_p1, p1.resources)
        self.peak_resources_p2 = max(self.peak_resources_p2, p2.resources)
        deficit_p1 = p2.resources - p1.resources
        deficit_p2 = p1.resources - p2.resources
        self.max_resource_deficit_p1 = max(self.max_resource_deficit_p1, max(0, deficit_p1))
        self.max_resource_deficit_p2 = max(self.max_resource_deficit_p2, max(0, deficit_p2))

        for alert in p1.alerts:
            if alert.alert_type in (
                AlertType.ORDER_FAILED,
                AlertType.REPAIR_STALLED_NO_RESOURCES,
            ):
                self.order_failed_p1 += 1
            if alert.alert_type in (
                AlertType.UNITS_UNDER_ATTACK,
                AlertType.STRUCTURE_UNDER_ATTACK,
            ):
                if self.first_blood_tick is None:
                    self.first_blood_tick = tick
        for alert in p2.alerts:
            if alert.alert_type in (
                AlertType.ORDER_FAILED,
                AlertType.REPAIR_STALLED_NO_RESOURCES,
            ):
                self.order_failed_p2 += 1
            if alert.alert_type in (
                AlertType.UNITS_UNDER_ATTACK,
                AlertType.STRUCTURE_UNDER_ATTACK,
            ):
                if self.first_blood_tick is None:
                    self.first_blood_tick = tick

        self._record_tech_structures(state, tick)

        if orders:
            self._record_orders_for_tech(orders, tick)

        units_1 = sum(1 for u in p1.units if not u.is_dead)
        units_2 = sum(1 for u in p2.units if not u.is_dead)
        self._tick_log.append(
            {
                "tick": tick,
                "p1_resources": p1.resources,
                "p2_resources": p2.resources,
                "p1_units": units_1,
                "p2_units": units_2,
                "game_over": state.game_over,
                "winner": state.winner,
            }
        )

    def _record_tech_structures(self, state: GameState, tick: int) -> None:
        tech_types = {
            StructureType.TECH_LAB: (
                "tech_lab_tick_p1",
                "tech_lab_tick_p2",
            ),
            StructureType.MACHINE_SHOP: (
                "machine_shop_tick_p1",
                "machine_shop_tick_p2",
            ),
            StructureType.WEAPONS_LAB: (
                "weapons_lab_tick_p1",
                "weapons_lab_tick_p2",
            ),
        }
        for player in state.players:
            for struct in player.structures:
                if struct.is_dead or struct.build_progress is not None:
                    continue
                names = tech_types.get(struct.structure_type)
                if not names:
                    continue
                attr = names[0] if player.id == 1 else names[1]
                if getattr(self, attr) is None:
                    setattr(self, attr, tick)

    def _record_orders_for_tech(
        self, orders: Dict[int, List[Dict[str, Any]]], tick: int
    ) -> None:
        build_tech = {
            "tech_lab": ("tech_lab_tick_p1", "tech_lab_tick_p2"),
            "machine_shop": ("machine_shop_tick_p1", "machine_shop_tick_p2"),
            "weapons_lab": ("weapons_lab_tick_p1", "weapons_lab_tick_p2"),
        }
        for pid, plist in orders.items():
            for order in plist:
                if order.get("action") != "build":
                    continue
                stype = order.get("structure_type")
                if stype not in build_tech:
                    continue
                attrs = build_tech[stype]
                attr = attrs[0] if pid == 1 else attrs[1]
                if getattr(self, attr) is None:
                    setattr(self, attr, tick)

    @staticmethod
    def _army_entropy(state: GameState, player_id: int) -> float:
        counts: Counter[str] = Counter()
        for u in state.get_player(player_id).units:
            if u.is_dead or u.unit_type == UnitType.WORKER:
                continue
            counts[u.unit_type.value] += 1
        total = sum(counts.values())
        if total == 0:
            return 0.0
        entropy = 0.0
        for c in counts.values():
            p = c / total
            entropy -= p * math.log2(p)
        return entropy

    def to_dict(
        self,
        state: GameState,
        *,
        model_p1: str,
        model_p2: str,
        winner: Optional[int],
        draw: bool,
        final_tick: int,
        llm_stats: Optional[Dict[int, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Serialize metrics for DB storage and reporting."""
        total_orders_p1 = max(1, self.order_failed_p1 + _count_orders_guess(state, 1))
        total_orders_p2 = max(1, self.order_failed_p2 + _count_orders_guess(state, 2))

        comeback_p1 = winner == 1 and self.max_resource_deficit_p1 > 100
        comeback_p2 = winner == 2 and self.max_resource_deficit_p2 > 100

        out: Dict[str, Any] = {
            "model_p1": model_p1,
            "model_p2": model_p2,
            "final_tick": final_tick,
            "draw": draw,
            "winner": winner,
            "first_blood_tick": self.first_blood_tick,
            "peak_resources_p1": self.peak_resources_p1,
            "peak_resources_p2": self.peak_resources_p2,
            "order_failed_p1": self.order_failed_p1,
            "order_failed_p2": self.order_failed_p2,
            "invalid_order_rate_p1": self.order_failed_p1 / total_orders_p1,
            "invalid_order_rate_p2": self.order_failed_p2 / total_orders_p2,
            "tech_lab_tick_p1": self.tech_lab_tick_p1,
            "tech_lab_tick_p2": self.tech_lab_tick_p2,
            "machine_shop_tick_p1": self.machine_shop_tick_p1,
            "machine_shop_tick_p2": self.machine_shop_tick_p2,
            "weapons_lab_tick_p1": self.weapons_lab_tick_p1,
            "weapons_lab_tick_p2": self.weapons_lab_tick_p2,
            "army_entropy_p1": self._army_entropy(state, 1),
            "army_entropy_p2": self._army_entropy(state, 2),
            "comeback_win_p1": comeback_p1,
            "comeback_win_p2": comeback_p2,
        }
        if llm_stats:
            out["llm_stats"] = llm_stats
        return out

    def tick_log(self) -> List[Dict[str, Any]]:
        return list(self._tick_log)


def _count_orders_guess(state: GameState, player_id: int) -> int:
    """Rough denominator for invalid-order rate when only failures are counted."""
    return max(
        1,
        len([u for u in state.get_player(player_id).units if not u.is_dead]),
    )
