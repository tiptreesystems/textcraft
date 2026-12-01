# Game engine and rules

[Documentation index](README.md)

The unit, structure, upgrade and economy settings are in
[game_config.py](../textcraft/config/game_config.py).

## Game loop and tick order

[`TurnManager`](../textcraft/engine/turn_manager.py) renders the current state,
collects one set of orders from each active player concurrently, then advances
[`GameEngine`](../textcraft/engine/game.py). The initial observation is tick 0.
Orders based on state at tick t are applied during the transition to tick t+1.
Simulation ticks are not wall-clock seconds: a slow API call delays the next tick.

Each engine step runs the following phases in order:

1. Increment the tick and reset transient alerts/events.
2. Advance existing construction, production queues, research and lab cooldowns.
   Builders must already be adjacent and must not have moved in the previous
   non-attack movement phase. Newly completed structures are usable this step.
3. Validate and assign submitted orders. Existing standing orders continue unless
   replaced. Resource-consuming orders deduct their cost when accepted.
4. Resolve non-attack movement, then attack pursuit, then adjacent worker repair.
5. Decrement attack cooldowns and resolve combat simultaneously.
6. Resolve worker resource pickup and deposit.
7. Advance orbital strikes and apply impacts.
8. Remove dead entities, apply surrenders, then apply team-player CC-loss elimination.
9. Recompute vision and memory, then check the win condition and tick limit.

Non-attack movement prevents that unit from also attacking or harvesting in the
same step. Attack pursuit may move and fire at the ordered target in one step.
There is no automatic firing by idle units. Simultaneous damage permits mutual
kills. An unreachable attack remains active: movement attempts to stage toward
the target and emits an `ATTACK_TARGET_UNREACHABLE` alert. New attacks require a
currently visible target. After contact is lost, pursuit uses the last-known location
when available, but combat can still hit the hidden target if it is in weapon range.

Movement uses an eight-connected grid, Chebyshev ranges and A* pathfinding with
occupancy checks. Elevation transitions require ramps. Units path around occupied and impassable cells.

## State model

[`entities.py`](../textcraft/engine/entities.py) defines the state models. Entity IDs are strings (normally eight hexadecimal characters),
while player/team IDs are integers. Coordinates are `(x, y)` pairs.

| Model | Main contents |
| --- | --- |
| `Unit` | Owner, type, HP, position, persistent typed order, carried resources, attack cooldown |
| `Structure` | Owner, type, HP, position, remaining construction progress, production queue, rally point |
| `Player` | Resources, lists of units/structures, upgrades, visibility, explored cells, memory, alerts |
| `GameMap` | Terrain, resource nodes, starts, optional starting armies and win condition |
| `GameState` | Tick, map, players, per-tick actions and kill attribution, strikes, events and outcome |

The engine consumes structured orders; text rendering and LLM parsing are
separate layers. See [orders](orders.md) and [observations](observations.md).

## Unit Stats

| Unit     | HP  | Damage | Range | Speed | Vision | Cooldown | Cost | Build Time | Tier |
|----------|-----|--------|-------|-------|--------|----------|------|------------|------|
| Worker   | 25  | 0      | 0     | 2     | 2      | 0        | 25   | 2 ticks    | 0    |
| Scout    | 20  | 3      | 1     | 4     | 6      | 2        | 25   | 2 ticks    | 1    |
| Soldier  | 40  | 10     | 2     | 2     | 3      | 2        | 50   | 3 ticks    | 1    |
| Marauder | 30  | 15     | 4     | 2     | 4      | 2        | 60   | 3 ticks    | 1    |
| Striker | 35  | 8      | 1     | 3     | 3      | 2        | 40   | 2 ticks    | 1    |
| Enforcer   | 80  | 15     | 1     | 1     | 3      | 3        | 100  | 4 ticks    | 2    |
| Tank     | 45  | 12     | 6     | 1     | 5      | 4        | 150  | 5 ticks    | 2    |

**Tank:** Always deals 3×3 area damage centered on the ordered target (unit or structure). Has minimum range of 3 (cannot fire at adjacent targets).

**Damage variance:** Each attack deals `damage ± 25%` (uniform random, integer-rounded).

**High ground bonus:** +25% damage when attacking from high ground to low ground (**enemy units only**; structures are unaffected).

**Unit matchups:** Soldier, striker, and marauder form a rock-paper-scissors triangle. After variance (and high ground) are applied to outgoing damage, multiply final rolled damage vs enemy units by:

| Attacker | Advantage | Disadvantage |
|----------|-----------|--------------|
| Soldier  | +30% vs striker | −40% vs marauder |
| Striker | +20% vs marauder | −30% vs soldier |
| Marauder | +40% vs soldier | −20% vs striker |

No matchup modifier vs other unit types or structures.


## Structure Stats

| Structure      | HP  | Cost | Build Time | Vision | Prerequisite            |
|----------------|-----|------|------------|--------|-------------------------|
| Command Center | 500 | 400  | 20 ticks   | 4      | —                       |
| Extractor      | 150 | 100  | 5 ticks    | 2      | —                       |
| Barracks       | 200 | 150  | 8 ticks    | 3      | —                       |
| Tech Lab       | 180 | 200  | 10 ticks   | 2      | Barracks                |
| Machine Shop   | 180 | 200  | 10 ticks   | 2      | Barracks                |
| Weapons Lab    | 200 | 500  | 15 ticks   | 2      | Tech Lab + Machine Shop |

**Orbital Strike:** Cost 300 per launch. 5-tick countdown. 3x3 blast zone deals 200 damage to all units/structures in area. Cooldown of 30 ticks after firing.

## Economy

- **Worker harvesting:** Extractors do not generate passive income. Workers must shuttle resources between **that player's own** extractors and **that player's own** Command Centers. To pick up at an extractor, a worker must stand on **matching elevation** (low ground for `r` nodes, high ground for `R` nodes) and be **adjacent** to the extractor — workers cannot stand on the extractor tile or on the wrong elevation.
  1. Worker receives a one-time `harvest` order targeting an extractor
  2. Worker walks to a passable tile adjacent to the extractor on matching elevation
  3. Worker picks up resources (up to `WORKER_CARRY_CAPACITY`, limited by remaining node reserve)
  4. Worker walks to the nearest completed Command Center
  5. Worker deposits carried resources (added to player's resource pool)
  6. Worker walks back to the extractor
  7. Repeat until the node is depleted, the extractor is destroyed, or the order is replaced

- **Income:** Workers spend separate ticks picking up and depositing. They can deposit on an adjacent tile. Longer routes and congestion lower realized income.
- **Displayed income:** The observation estimates income from assigned harvesters, base worker speed and the distance between each extractor and its nearest completed Command Center. Actual deposits depend on travel, pickup, drop-off and congestion.
- **Capacity and depletion:** Each worker carries up to 8 resources. There is no worker limit per extractor. When the reserve runs out, workers carrying a load finish their delivery and other assigned workers idle. Resources carried by a worker are lost on death.

- Resources are a single currency.
- Costs are deducted immediately when an order is given (build, train, research, launch strike).
- Cancellation refunds **75%** of the cost for structures **still under construction** or the **first item** in a production queue. Completed structures cannot be refunded; combat destruction loses invested resources.
- Workers are produced from Command Centers (cost 25, build time 2 ticks). Workers build structures (must be **adjacent** to the build site, not on it), repair (restore 5 HP/tick to an adjacent **completed** structure with `hp < max_hp`; **costs 1 resource per repairing worker per tick**), and harvest resources. Workers cannot attack. Repair orders on structures **under construction** are rejected (`ORDER_FAILED`). If the player has 0 resources, repairs do not apply and a `REPAIR_STALLED_NO_RESOURCES` alert is generated.
- **Structure construction:** Build orders require a **currently visible** cell (fog-of-war applies — memory or minimap history is not enough). For a **new** build, the cell must be **empty** and passable (extractors may target resource tiles). **Resuming** an interrupted build: issue `build` at the same position with the same structure type and any worker — the existing incomplete friendly structure continues with **no additional resource cost** (not rejected as occupied). The structure starts at **1 HP** and gains `max_hp / build_time` HP per worker per tick while `build_progress` counts down. Multiple adjacent workers speed both HP gain and build-time countdown **additively** (each worker contributes one tick of progress per game tick). Enemy attacks can damage structures under construction; at **0 HP** the structure is destroyed and resources are lost. Damage taken during construction **persists** — a completed structure's HP reflects damage suffered while building.

## Tech Tree

```
Command Center ──→ Workers
      │
      ├──→ Extractor (resource pickup by workers)
      │
      └──→ Barracks ──→ Scout, Soldier, Marauder, Striker
              │
              ├──→ Tech Lab
              │       ├── Optics (vision +2 units and structures)
              │       └── Plating (+15% max HP for newly produced units)
              │
              ├──→ Machine Shop ──→ unlocks Enforcer, Tank (from Barracks)
              │       ├── Boosters (speed +1 all units)
              │       └── Ordnance (damage +15% all units)
              │
              └──→ Weapons Lab (requires Tech Lab AND Machine Shop)
                      └── Orbital Strike ability
```

## Research and game end

| Upgrade | Research structure | Cost | Ticks | Effect |
| --- | --- | ---: | ---: | --- |
| Optics | Tech lab | 100 | 10 | +2 unit and structure vision |
| Plating | Tech lab | 150 | 12 | +15% HP for newly produced units |
| Boosters | Machine shop | 100 | 10 | +1 unit speed |
| Ordnance | Machine shop | 150 | 12 | +15% base unit damage |

Upgraded HP/base damage and cancellation refunds are truncated to integers.
Damage rolls use integer rounding. The downhill bonus applies against enemy
units, not structures. There is currently no corresponding uphill damage penalty.

Normal games start with 200 resources and two workers per command center unless
the map overrides the setup. Destroying the opposing command centers wins normal
games. Custom maps can instead require elimination of all enemy units.
Team command-center games continue while a teammate retains a command center.
With the shipped rules, the engine declares a draw if play is still unresolved
at tick 500. A runner can set an earlier limit with `--max-ticks`.
See [maps](maps.md) for map-specific initial conditions.
