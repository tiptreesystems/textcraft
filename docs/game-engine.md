# Game engine and rules

[Documentation index](README.md)

The default unit, structure, upgrade and economy settings are in
[balance.yaml](../textcraft/config/balance.yaml).

## Game loop and tick order

[`TurnManager`](../textcraft/engine/turn_manager.py) renders the current state,
collects one set of orders from each active player concurrently, then advances
[`GameEngine`](../textcraft/engine/game.py). The initial observation is tick 0.
Orders based on state at tick t are applied during the transition to tick t+1.
Simulation ticks are not wall-clock seconds: a slow API call delays the next tick.

Each engine step runs the following phases in order:

1. Increment the tick and reset transient alerts/events.
2. Advance production queues, research and lab cooldowns.
3. Validate and assign submitted orders. Existing standing orders continue unless
   replaced. A new build order reserves its full cost on acceptance; pending sites left
   with no assigned worker are refunded before construction runs.
4. Advance construction with workers already adjacent, then resolve non-attack
   movement (including foundation placement on arrival), attack pursuit and repair.
   Newly completed buildings accept production/harvest orders on the following tick.
5. Decrement attack cooldowns and resolve combat simultaneously.
6. Resolve worker resource pickup and deposit.
7. Advance orbital strikes: cancel any whose designating scout is dead (checked for all strikes
   before any impact), then apply impacts.
8. Remove dead entities, apply surrenders, then apply team-player CC-loss elimination.
9. Recompute vision and memory, then check the win condition and tick limit.

Non-attack movement prevents that unit from also attacking or harvesting in the
same step. Attack pursuit may move and fire at the ordered target in one step.
Builders may move and place a foundation in one step, but cannot make construction
progress until the following tick. Cancellation/reassignment precedes construction work.
**Automatic fire:** soldiers, marauders, strikers, enforcers and tanks that did not
move this step and are idle (no order) or
holding with fire allowed (`hold` defaults to `fire: true`) fire at a visible enemy
unit already within range: army units before workers, then the nearest (Euclidean),
then lowest HP. Exact ties break along `spawn_axis_bias` anchored at the shooter, so mirrored
seats pick mirrored targets. They do not move or target structures; `move` orders never fire, and
workers and scouts fire only on attack orders (`combat._auto_fire_target`). A current
attack order is not treated as idle when its target disappears. Simultaneous damage
permits mutual kills.

**Attack pursuit:** A new attack requires a currently visible enemy unit or structure.
Firing also requires current visibility, checked after movement. Visible targets
are pursued into weapon range. When a target becomes hidden, its last observed
position becomes a search destination, not a firing position. The unit approaches
that tile, or the closest reachable tile, without tracking the hidden target's real
location. Reacquisition resumes normal pursuit. The order remembers its sighting
even if the observation's cell memory is later cleared.

An observed target death clears the order and retains the usual death alert. An
unobserved death does not end the search. Reaching the search destination without
finding the target clears the order and emits `ATTACK_TARGET_LOST` once. A visible
target with no reachable firing position instead retains its attack order and
emits `ATTACK_TARGET_UNREACHABLE`. Shared ally vision counts only when enabled.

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
| Worker   | 25  | 2      | 1     | 2     | 2      | 3        | 25   | 2 ticks    | 0    |
| Scout    | 20  | 3      | 2     | 4     | 6      | 2        | 25   | 2 ticks    | 1    |
| Soldier  | 40  | 10     | 2     | 2     | 3      | 2        | 50   | 3 ticks    | 1    |
| Marauder | 30  | 14     | 3     | 2     | 4      | 2        | 60   | 3 ticks    | 1    |
| Striker | 35  | 8      | 1     | 3     | 3      | 2        | 40   | 2 ticks    | 1    |
| Enforcer   | 75  | 11     | 1     | 2     | 3      | 3        | 60   | 4 ticks    | 2    |
| Tank     | 45  | 9      | 6     | 1     | 5      | 4        | 75   | 7 ticks    | 2    |

**Tank:** Always deals 3×3 area damage centered on its target (unit or structure). Has minimum range of 3 (cannot fire at adjacent targets). Damage to structures is doubled (`structure_damage_multiplier` 2.0, after the roll).

**Enforcer:** Takes 20% less damage from enemy unit attacks with range 3 or more (marauders, tanks, including splash), applied with the matchup multiplier (`long_range_damage_reduction`, `LONG_RANGE_ATTACK_MIN_RANGE`). The Command Center gun and orbital strikes are unaffected.

**Damage variance:** Each attack deals `damage ± 25%` (uniform random, integer-rounded).

**Elevation:** +25% damage when attacking from high ground down to low ground, and −25% when attacking from low ground up to high ground (**enemy units only**; structures are unaffected; ramps are neutral).

High-ground mineral tiles (`R`, `resource_high`) have high elevation for visibility
and damage calculations but remain impassable. Their extractors inherit that
elevation as vision sources. Scouts have longer vision, not an exemption from
cliff visibility. Tank unit-splash elevation uses the blast center, including when
the selected target is an extractor on `R`; structure siege damage is unchanged.

**Unit matchups:** Soldier, striker, and marauder form a rock-paper-scissors triangle. After variance (and high ground) are applied to outgoing damage, multiply final rolled damage vs enemy units by:

| Attacker | Advantage | Disadvantage |
|----------|-----------|--------------|
| Soldier  | +30% vs striker | −35% vs marauder |
| Striker | +35% vs marauder | −30% vs soldier |
| Marauder | +35% vs soldier | −35% vs striker |

No matchup modifier vs other unit types or structures.

## Structure Stats

**Automatic Command Center defense:** Each completed CC fires at one visible enemy
unit within Chebyshev radius 4 (a 9×9 square), for base damage 3 with a 1-tick
cooldown: it can fire every tick, including while producing workers. After movement,
the engine selects the nearest target by squared Euclidean distance, then lowest
current HP, then position along `spawn_axis_bias` anchored at the CC (seat-neutral: mirrored
CCs pick mirrored targets). Targets are selected before simultaneous
combat damage. Normal vision rules apply, including the shared/private ally-vision
setting. Attacks use normal variance and terrain modifiers, but no unit upgrades
or unit-matchup bonuses. CCs never target structures or allies, and incomplete CCs
do not fire. Model actions cannot direct, disable, or retarget CC attacks; no CC
attack order exists. The weapon cooldown is independent of orbital-strike cooldowns.
Other structures have no automatic weapon.

| Structure      | HP  | Cost | Build Time | Vision | Prerequisite            |
|----------------|-----|------|------------|--------|-------------------------|
| Command Center | 500 | 250  | 20 ticks   | 4      | —                       |
| Extractor      | 150 | 100  | 5 ticks    | 2      | —                       |
| Barracks       | 200 | 150  | 8 ticks    | 3      | —                       |
| Tech Lab       | 180 | 100  | 10 ticks   | 2      | Barracks                |
| Machine Shop   | 180 | 100  | 10 ticks   | 2      | Barracks                |
| Weapons Lab    | 200 | 100  | 15 ticks   | 2      | Machine Shop            |

**Orbital Strike:** Cost 100 per launch. 5-tick countdown. 3x3 blast zone deals 200 damage to all units/structures in area, friend or foe, including Command Centers, which strikes can destroy. Cooldown of 30 ticks after firing.
A launch needs one of the launcher's own living scouts within Chebyshev distance 6
(`ORBITAL_STRIKE_DESIGNATOR_RANGE`) of the target that is not already designating a strike;
teammates' scouts do not count. The engine picks the nearest such scout (ties: Euclidean
distance, then the lab's seat-symmetric axis bias). It becomes the designating scout: its order
is cleared, and move/attack/hold orders naming it are rejected per unit with `ORDER_FAILED`
until the strike lands or is cancelled. The scout is not revealed; enemies see it only through
normal vision. If it is dead or gone when strikes resolve (phase 7, after combat, including on
the impact tick or after its owner is eliminated), the strike is cancelled: no damage, no
refund, the lab cooldown continues, and every player gets an `ORBITAL_STRIKE_CANCELLED` alert.
Designators are checked before any impact, so strikes landing on the same tick all land.
All players receive the launcher ID and countdown each tick through impact. Only the launcher
and teammates receive target coordinates and the designating scout, including with private ally
observations. Enemy alerts never disclose the target position or the scout, even if visible.
The target must be inside the map. An out-of-bounds target produces `ORDER_FAILED`
without spending resources or starting the lab cooldown. A target on the map edge
is valid even if part of its blast extends outside the map.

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
- **Displayed income:** The observation and replay show the resources deposited per tick over the last ten ticks (or the ticks elapsed so far).
- **Capacity and depletion:** Each worker carries up to 8 resources. There is no worker limit per extractor. When the reserve runs out, workers carrying a load finish their delivery and other assigned workers idle. Resources carried by a worker are lost on death.

- Resources are a single currency.
- Train, research and strike costs are paid when ordered. A new build order also needs and reserves its full cost when accepted (`Player.build_reservations`, one per pending site); the site itself is not reserved. The foundation is placed with no further charge. If no foundation is ever placed, the reservation is refunded in full: on placement failure, or when no living worker is still assigned to the pending site (checked each tick after orders; `BUILD_CANCELLED` alert).
- Incomplete construction cancellation refunds `floor(0.75 × original cost × remaining build ticks / total build ticks)`. At foundation placement this is 75% of cost; halfway built it is 37.5%; three-quarters built it is 18.75%. Remaining work, not current HP, determines the refund. Completed or destroyed buildings cannot be refunded.
- Unit/research cancellation refunds `floor(0.90 × original cost)` regardless of progress. Specify `unit_type` or `upgrade`; one last matching queue item is removed per order. Repeated cancellations in a turn remove successive matching items. An unqualified `cancel` never cancels a completed structure's queue.
- Workers are produced from Command Centers (cost 25, build time 2 ticks). Workers build structures (must be **adjacent** to the build site, not on it), repair (restore 5 HP/tick to an adjacent **completed** structure with `hp < max_hp`; **costs 1 resource per repairing worker per tick**), and harvest resources. Workers also accept ordinary `attack` orders (damage 2, melee range 1, cooldown 3 ticks). Attacking replaces their work order; workers do not attack automatically while idle, harvesting, building, or repairing. Repair orders on structures **under construction** are rejected (`ORDER_FAILED`). If the player has 0 resources, repairs do not apply and a `REPAIR_STALLED_NO_RESOURCES` alert is generated.
- **Structure construction:** Build orders require a currently visible, empty, passable cell (extractors require a resource tile). Workers path to the closest reachable unoccupied adjacent cell, including diagonals, not onto the site. The order is rejected if the cost cannot be reserved. The first arrival rechecks occupancy and prerequisites and places the 1-HP foundation on that tick using the reservation. Failure produces `ORDER_FAILED`, refunds the reservation and clears the pending project. Other workers assigned to the same site/type share that foundation and reservation, even across separate orders.
- **Construction progress:** Placement itself consumes a separate tick; no worker advances a foundation on its placement tick. From the next tick, adjacent workers continue automatically. Each worker contributes one remaining build tick and the corresponding HP gain, capped at the remaining work. Arriving workers contribute starting on the tick after arrival. Reissuing `build` on the same incomplete friendly structure resumes it without another charge. Damage does not add build work and persists at completion. Destruction or cancellation stops all assigned builders; there is no automatic replacement foundation. After completion, adjacent builders idle, but travelling builders finish their approach before idling.

## Tech Tree

```
Command Center ──→ Workers
      │
      ├──→ Extractor (resource pickup by workers)
      │
      └──→ Barracks ──→ Scout, Soldier, Marauder, Striker (+ Enforcer, Tank with a Machine Shop)
              │
              ├──→ Tech Lab
              │       ├── Optics (vision +1 units only)
              │       └── Plating (+15% max HP, existing and new units)
              │
              └──→ Machine Shop ──→ unlocks Enforcer, Tank (trained at the Barracks)
                      ├── Boosters (speed +1 scouts, soldiers, marauders, strikers)
                      ├── Ordnance (damage +15% all units)
                      └──→ Weapons Lab
                              └── Orbital Strike ability (needs a designating scout)
```

## Research and game end

| Upgrade | Research structure | Cost | Ticks | Effect |
| --- | --- | ---: | ---: | --- |
| Optics | Tech lab | 50 | 10 | +1 vision for all units; no structure bonus |
| Plating | Tech lab | 75 | 12 | +15% max HP for every unit; living units also gain the bonus (current HP rises by the same amount) |
| Boosters | Machine shop | 75 | 10 | +1 speed for scouts, soldiers, marauders and strikers |
| Ordnance | Machine shop | 75 | 12 | +15% base unit damage |

Upgraded HP/base damage and cancellation refunds are truncated to integers.
Damage rolls use integer rounding. Elevation modifiers (downhill +25%, uphill −25%)
apply against enemy units, not structures; they scale base damage before the roll
and are truncated to integers.

Normal games start with 200 resources and two workers per command center unless
the map overrides the setup. Destroying the opposing command centers wins normal
games. Custom maps can instead require elimination of all enemy units.
Team command-center games continue while a teammate retains a command center.
With the shipped rules, the engine declares a draw if play is still unresolved
at tick 500. A runner can set an earlier limit with `--max-ticks`.

**Early draws.** In command-center games, the tournament runner also estimates the
maximum damage each side could deal before its tick limit, allowing for future
production and orbital strikes. If no side could lose all its command centers,
the runner ends the game with `end_reason: "no_win_possible"` in the replay.
This check is enabled by default through `MatchConfig.end_when_no_win_possible`.
See [maps](maps.md) for map-specific initial conditions.
