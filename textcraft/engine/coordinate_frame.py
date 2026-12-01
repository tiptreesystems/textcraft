"""Player-relative coordinate frames.

Optionally presents each player's observation in a frame where its own base
sits in the low-coordinate (top-left) region: player 1 keeps the identity
frame, player 2 sees the map rotated 180 degrees. The engine always operates
in world coordinates; frames only translate the text interface in and out.

The 180-degree rotation is an involution (its own inverse), so the same
mapping converts world -> view and view -> world.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Sequence, Tuple

from textcraft.engine.entities import GameMap

Point = Tuple[int, int]

# Order actions whose payload carries map coordinates, and the key holding
# them. Every other order references entity IDs and is frame-invariant.
COORD_ORDER_KEYS: Dict[str, str] = {
    "move": "target",
    "launch_strike": "target",
    "build": "position",
    "set_rally": "position",
}


class CoordinateFrame:
    """Identity frame: world and view coordinates coincide."""

    def to_view(self, pos: Point) -> Point:
        return (pos[0], pos[1])

    def to_world(self, pos: Point) -> Point:
        return (pos[0], pos[1])

    def transform_minimap(self, text: str) -> str:
        return text

    def orders_to_world(self, orders: List[Any]) -> List[Any]:
        return list(orders)


class IdentityFrame(CoordinateFrame):
    pass


class Rot180Frame(CoordinateFrame):
    """View = world rotated 180 degrees: (x, y) -> (W-1-x, H-1-y)."""

    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height

    def to_view(self, pos: Point) -> Point:
        return (self.width - 1 - pos[0], self.height - 1 - pos[1])

    def to_world(self, pos: Point) -> Point:
        return self.to_view(pos)

    def transform_minimap(self, text: str) -> str:
        return "\n".join(line[::-1] for line in text.split("\n")[::-1])

    def orders_to_world(self, orders: List[Any]) -> List[Any]:
        converted: List[Any] = []
        for order in orders:
            if not isinstance(order, dict):
                converted.append(order)
                continue
            key = COORD_ORDER_KEYS.get(order.get("action"))
            if key is None or not _is_point(order.get(key)):
                converted.append(order)
                continue
            # Copy so the agent's own references stay in its view frame;
            # malformed payloads pass through for normal engine rejection.
            new_order = copy.deepcopy(order)
            x, y = self.to_world((int(order[key][0]), int(order[key][1])))
            new_order[key] = [x, y]
            converted.append(new_order)
        return converted


def _is_point(value: Any) -> bool:
    # Integral floats count as coordinates: the engine accepts them by numeric
    # equality, so skipping them here would silently leave a P2 order in the
    # view frame (executing at the point-mirrored world position).
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and all(_is_integral(v) for v in value)
    )


def _is_integral(v: Any) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    return isinstance(v, float) and v.is_integer()


def frames_for_players(
    game_map: GameMap, player_ids: Sequence[int], enabled: bool
) -> Dict[int, CoordinateFrame]:
    """Frame per player: identity for the first id, rot-180 for the second.

    When disabled, every player gets the identity frame. Only 2-player games
    are supported when enabled (4P corner starts are not 180-mappable).
    """
    if not enabled:
        return {pid: IdentityFrame() for pid in player_ids}
    if len(player_ids) != 2:
        raise ValueError(
            "player_relative_coordinates requires exactly 2 players, "
            f"got {len(player_ids)}"
        )
    first, second = player_ids
    return {
        first: IdentityFrame(),
        second: Rot180Frame(game_map.width, game_map.height),
    }
