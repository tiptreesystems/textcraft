# Maps and terrain

[Documentation index](README.md)

## Coordinates and terrain

Maps are rectangular, zero-indexed grids. `(0, 0)` is the top-left cell, x
increases to the right, and y increases downward. Movement is eight-connected.
Range/adjacency uses Chebyshev distance `max(abs(dx), abs(dy))`. Path distance may
be longer because of terrain, buildings and unit occupancy.

| Character | Terrain | Important behavior |
| --- | --- | --- |
| `.` | Low/open ground | Ordinary traversable ground |
| `^` | High ground | Elevation and vision rules apply |
| `/` | Ramp | Connects low and high ground |
| `#` | Impassable | Blocks movement |
| `r` | Low resource node | Extractor site, not a traversable unit tile |
| `R` | High resource node | High-elevation extractor site |

Ramps are required to change elevation in either direction. Workers harvest from
an adjacent tile at the node's elevation. A resource symbol in terrain must be
accompanied by the matching node definition. Resource reserves are finite.

## Checked-in pool

The canonical files are in [maps/pool](../textcraft/maps/pool/). All maps
below are 32 × 32. A name such as “king of the hill” describes terrain, not a
capture-score victory condition.

| Map ID | Players | Nodes | Total reserve |
| --- | ---: | ---: | ---: |
| `simple_2p` | 2 | 2 | 4,000 |
| `simple_map_control_2p` | 2 | 6 | 4,000 |
| `bottleneck_2p` | 2 | 6 | 6,400 |
| `simple_mounds_2p` | 2 | 2 | 4,000 |
| `king_of_the_hill_2p` | 2 | 6 | 4,000 |
| `simple_4p` | 4 | 4 | 8,000 |
| `simple_map_control_4p` | 4 | 8 | 5,600 |
| `king_of_the_hill_4p` | 4 | 8 | 5,600 |

The default 1v1 pool contains the five 2p maps and the default team pool the three
4p maps. See [tournament/config.py](../textcraft/tournament/config.py) for exact lists.

## JSON schema and loading

[load_map_from_dict](../textcraft/engine/map.py) consumes:

| Field | Meaning |
| --- | --- |
| `name` | Human-readable label |
| `size` | `[width, height]` |
| `terrain` | `height` strings of exactly `width` terrain characters |
| `resource_nodes` | Objects with `position: [x,y]`, `reserve`, optional `id` and `max_reserve` |
| `start_positions` | Ordered command-center start cells |
| `win_condition` | `command_center_destruction`, `team_command_center_destruction`, or `kill_all_enemy_units` |
| `starting_resources` | Optional override of normal starting resources |
| `starting_units` | Optional player-ID keys with lists of `{ "type": "soldier", "pos": [x,y] }` |
| `teams` | Optional lists of allied player IDs, e.g. `[[1,2],[3,4]]` |

Use [simple_2p.json](../textcraft/maps/pool/simple_2p.json) or
[simple_4p.json](../textcraft/maps/pool/simple_4p.json) as a complete template.
Check spawn cells, node positions and ramp connectivity when testing a custom map with scripted bots.

Commands take map IDs. Swapping sides changes which entrants occupy the map’s seats.
