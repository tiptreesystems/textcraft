# Observations, fog of war, and alerts

[Documentation index](README.md)

## Vision computation

Each tick, after cleanup and player elimination:

1. Collect all vision sources for each player (units + structures).
2. For each source, mark all cells within vision radius as **visible**.
3. A low-ground source can see high-ground cells only when adjacent to a ramp. High-ground resource tiles (`R`) count as high ground.
4. Cells currently visible are updated with exact entity information.
5. Cells not visible but previously seen retain their **memory** snapshot with a tick timestamp.
6. Cells never seen are **unknown**.

The implementation is [vision.py](../textcraft/engine/vision.py). Optics adds one
tile to the vision radius of all units, including workers, but not structures.
Shared ally vision is a per-team setting, independent of whether team chat is enabled.

## State rendering

Each tick, each player receives a text state package. The state renderer converts the full game state into a player-specific view respecting fog of war.

**State structure:**

```
=== TICK {n} | Resources: {r}[ ({x} reserved for pending builds)] | Income: ~{i}/tick (last 10 ticks) ===

RESOURCES:
  {visible resource nodes: <id> at (x,y) reserve P/Q}

YOUR STRUCTURES:
  {per player P{n}; grouped by type; one line each: <id> at (x,y) [HP%] + status}
  {extractors show: workers assigned, distance to nearest CC}

YOUR UNITS:
  {per player P{n}; grouped by type; one line each: <id> at (x,y) [HP%] + activity}
  {activity includes `holding`, `holding (fire off)` and `firing` (automatic fire this tick)}

ALLY STRUCTURES / ALLY UNITS (team games with shared vision):
  {grouped by allied player and type}

LIVE INTEL:
  {per visible player P{n}; Units/Structures grouped by type; one line each: <id> at (x,y) [HP%]}
  {most activity omitted; `attacking <id>` (attack order) or `firing` (automatic fire) only if that unit fired this tick}

MEMORY:
  {resources / own fogged entities under Tick N: (outside P); other players' units/structures under P{n} → Tick N: by type with positions}

ALERTS:
  {grouped by alert type; messages listed under each type subheading}

UNKNOWN:
  {percentage of map unscouted}

MINIMAP:
  {ASCII terrain grid with fog of war — units/structures omitted}
```

With private team observations, visible allied units and structures appear in LIVE INTEL alongside visible enemies. With shared vision, allies have their own sections.

**Minimap legend (terrain only):**

| Symbol | Meaning              |
|--------|----------------------|
| `.`    | Open ground (scouted)|
| `^`    | High ground (scouted)|
| `/`    | Ramp (scouted)       |
| `#`    | Impassable (scouted) |
| `r`    | Low-ground resource  |
| `R`    | High-ground resource |
| `?`    | Unscouted / unknown  |

Entity positions come from the text listings; use coordinates with the minimap to determine elevation and terrain.

The initial observation is tick 0; it requests orders for the first simulation
step.
Disabling `enable_memory` omits the MEMORY text and associated prompt guidance,
not fog of war or the engine's internal last-seen tracking. In 1v1, the optional
player-relative coordinate frame rotates the second seat's observations/orders
consistently. Team observations use the shared world-coordinate frame.

## Information interface

The standard benchmark interface is **one player turn per tick**. That turn may require multiple sequential LiteLLM attempts under the shared retry budget. Visible enemy unit and structure IDs are included directly in LIVE INTEL; a new `attack` order is rejected unless the target is currently visible.

## Alerts

The engine generates alerts automatically. These are the headings shown in the observation.

| Alert                          | Trigger                                        |
|--------------------------------|------------------------------------------------|
| `UNITS_UNDER_ATTACK`           | One or more of your units took combat damage         |
| `STRUCTURE_UNDER_ATTACK`       | An owned structure took combat damage              |
| `UNIT_LOST`                    | A unit died; rendered as `P{owner} UNIT_LOST:` with `P{killer} killed …` (own losses always; others only if visible) |
| `STRUCTURE_DESTROYED`          | A structure died; rendered as `P{owner} STRUCTURE_DESTROYED:` with `P{killer} destroyed …` (own losses always; others only if visible) |
| `CONSTRUCTION_COMPLETE`        | A structure finished building                   |
| `PRODUCTION_COMPLETE`          | A unit finished training                        |
| `RESEARCH_COMPLETE`            | An upgrade finished                             |
| `ENEMY_SPOTTED`                | New enemy unit(s) entered your vision           |
| `ENEMY_STRUCTURE_SPOTTED`      | New enemy structure entered your vision         |
| `ORBITAL_STRIKE`      | Every player receives `P{n} launched an orbital strike! Countdown N!` each tick through Countdown 0. Only the launcher and teammates also receive `at (x, y) designated by scout <id> at (sx, sy)` before `!`. |
| `BUILD_CANCELLED`              | A pending build site lost all its assigned workers before a foundation was placed: `Pending <type> at (x, y) cancelled before placement (no assigned worker) — N refunded`. |
| `ORBITAL_STRIKE_CANCELLED`     | The designating scout died before impact. Launcher and teammates: `P{n} orbital strike at (x, y) cancelled — designating scout <id> lost at (sx, sy); no damage, no refund.` Enemies: `P{n} orbital strike cancelled — its designating scout was lost.` |
| `EXPANSION_UNDER_THREAT`       | Enemy units near one of your extractors         |
| `ATTACK_TARGET_UNREACHABLE`    | Unit has an attack order but no path into attack range (order stays active; unit stages toward the target via reachable congestion pathing) |
| `ATTACK_TARGET_LOST`           | Search reached the last-seen tile or closest reachable tile without reacquiring the target; the attack order is cleared. This is lost contact, not a death notification. |
| `RESOURCE_DEPLETED` | A depleted node leaves an assigned worker idle |
| `REPAIR_STALLED_NO_RESOURCES` | A worker has reached the damaged structure but cannot pay for the repair |
| `ORDER_FAILED`                 | The alert explains why the order failed validation |

Own units pursuing a hidden enemy show `searching for <id> near (x, y)` using the
saved last-seen position. Visible pursuit shows `attacking <id>`. Search completion
or an observed target death clears that status. An unseen death does not.

**Orbital target privacy:** Target and designating-scout coordinates are included for the
launcher and teammates even when shared ally observations are disabled. Enemy alerts omit both
from the message and from structured positions, regardless of visibility. The designating scout
appears in an enemy observation only through normal vision (LIVE INTEL). The owner's unit list
shows it as `designating strike at (x, y) T-n`. Full spectator replay state still retains strike
targets and designators (`designator_id`, `designator_pos`, `cancelled`, `designator_visible_to`)
for rendering and analysis.

**Kill attribution and visibility:** Attribution is computed only on the death tick. For simultaneous combat, each attacking unit or Command Center that dealt damage to the dying entity contributes one candidate; the engine selects one candidate uniformly, so a player contributing four attackers against another player's one receives the kill with probability 4/5. Prior-tick damage is not tracked. Orbital-strike deaths are credited to the launching player. A player always receives alerts for their own losses. Deaths of other players' entities are reported only when the death cell was visible to the observer at the time of death (including shared ally vision). Surrender/defeat and other `NOTICE` lines are global and are not vision-gated.
