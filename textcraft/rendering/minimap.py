"""ASCII minimap renderer with fog of war."""

from __future__ import annotations

from typing import Set, Tuple

from textcraft.config.game_config import TerrainType
from textcraft.engine.entities import GameState


# Terrain symbol mapping
_TERRAIN_CHAR = {
    TerrainType.OPEN: ".",
    TerrainType.HIGH_GROUND: "^",
    TerrainType.RAMP: "/",
    TerrainType.IMPASSABLE: "#",
    TerrainType.RESOURCE_LOW: "r",
    TerrainType.RESOURCE_HIGH: "R",
}


def render_minimap(
    game_state: GameState,
    player_id: int,
    visible_cells: Set[Tuple[int, int]],
    explored_cells: Set[str],
) -> str:
    """
    Render an ASCII terrain minimap with fog of war.

    Units and structures are omitted — use the text listings for entity positions.
    """
    gm = game_state.map
    grid = []

    for y in range(gm.height):
        row = []
        for x in range(gm.width):
            key = f"{x},{y}"
            cell = (x, y)

            if cell not in visible_cells and key not in explored_cells:
                row.append("?")
            else:
                row.append(_TERRAIN_CHAR.get(gm.terrain[y][x], "."))
        grid.append("".join(row))

    return "\n".join(grid)
