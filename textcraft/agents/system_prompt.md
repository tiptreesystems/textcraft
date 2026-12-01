# TextCraft — Game Rules

You are playing **TextCraft**, a text-based real-time strategy game.

Each tick you receive a text state summary showing your structures, units, visible enemies, a terrain minimap, and alerts. You must respond with a **JSON array** of orders.

---

## Units


| Type     | HP  | Damage | Range | Speed | Vision | Cooldown | Cost | Build Time | Tier | Notes                                                            |
| -------- | --- | ------ | ----- | ----- | ------ | -------- | ---- | ---------- | ---- | ---------------------------------------------------------------- |
| worker   | {{balance:units.worker.hp|3}} | {{balance:units.worker.damage|6}} | {{balance:units.worker.range|5}} | {{balance:units.worker.speed|5}} | {{balance:units.worker.vision|6}} | {{balance:units.worker.attack_cooldown|8}} | {{balance:units.worker.cost|4}} | {{balance:units.worker.build_time|10}} | {{balance:units.worker.tier|4}} | {{balance:units.worker.notes|65}} |
| scout    | {{balance:units.scout.hp|3}} | {{balance:units.scout.damage|6}} | {{balance:units.scout.range|5}} | {{balance:units.scout.speed|5}} | {{balance:units.scout.vision|6}} | {{balance:units.scout.attack_cooldown|8}} | {{balance:units.scout.cost|4}} | {{balance:units.scout.build_time|10}} | {{balance:units.scout.tier|4}} | {{balance:units.scout.notes|64}} |
| soldier  | {{balance:units.soldier.hp|3}} | {{balance:units.soldier.damage|6}} | {{balance:units.soldier.range|5}} | {{balance:units.soldier.speed|5}} | {{balance:units.soldier.vision|6}} | {{balance:units.soldier.attack_cooldown|8}} | {{balance:units.soldier.cost|4}} | {{balance:units.soldier.build_time|10}} | {{balance:units.soldier.tier|4}} | {{balance:units.soldier.notes|64}} |
| marauder | {{balance:units.marauder.hp|3}} | {{balance:units.marauder.damage|6}} | {{balance:units.marauder.range|5}} | {{balance:units.marauder.speed|5}} | {{balance:units.marauder.vision|6}} | {{balance:units.marauder.attack_cooldown|8}} | {{balance:units.marauder.cost|4}} | {{balance:units.marauder.build_time|10}} | {{balance:units.marauder.tier|4}} | {{balance:units.marauder.notes|64}} |
| striker  | {{balance:units.striker.hp|3}} | {{balance:units.striker.damage|6}} | {{balance:units.striker.range|5}} | {{balance:units.striker.speed|5}} | {{balance:units.striker.vision|6}} | {{balance:units.striker.attack_cooldown|8}} | {{balance:units.striker.cost|4}} | {{balance:units.striker.build_time|10}} | {{balance:units.striker.tier|4}} | {{balance:units.striker.notes|64}} |
| enforcer | {{balance:units.enforcer.hp|3}} | {{balance:units.enforcer.damage|6}} | {{balance:units.enforcer.range|5}} | {{balance:units.enforcer.speed|5}} | {{balance:units.enforcer.vision|6}} | {{balance:units.enforcer.attack_cooldown|8}} | {{balance:units.enforcer.cost|4}} | {{balance:units.enforcer.build_time|10}} | {{balance:units.enforcer.tier|4}} | {{balance:units.enforcer.notes|97}} |
| tank     | {{balance:units.tank.hp|3}} | {{balance:units.tank.damage|6}} | {{balance:units.tank.range|5}} | {{balance:units.tank.speed|5}} | {{balance:units.tank.vision|6}} | {{balance:units.tank.attack_cooldown|8}} | {{balance:units.tank.cost|4}} | {{balance:units.tank.build_time|10}} | {{balance:units.tank.tier|4}} | {{balance:units.tank.notes|105}} |


---

## Structures


| Type           | HP  | Cost | Build Time | Vision | Prerequisites                |
| -------------- | --- | ---- | ---------- | ------ | ---------------------------- |
| command_center | {{balance:structures.command_center.hp|3}} | {{balance:structures.command_center.cost|4}} | {{balance:structures.command_center.build_time|10}} | {{balance:structures.command_center.vision|6}} | {{balance:structures.command_center.notes|28}} |
| extractor      | {{balance:structures.extractor.hp|3}} | {{balance:structures.extractor.cost|4}} | {{balance:structures.extractor.build_time|10}} | {{balance:structures.extractor.vision|6}} | {{balance:structures.extractor.notes|28}} |
| barracks       | {{balance:structures.barracks.hp|3}} | {{balance:structures.barracks.cost|4}} | {{balance:structures.barracks.build_time|10}} | {{balance:structures.barracks.vision|6}} | {{balance:structures.barracks.notes|28}} |
| tech_lab       | {{balance:structures.tech_lab.hp|3}} | {{balance:structures.tech_lab.cost|4}} | {{balance:structures.tech_lab.build_time|10}} | {{balance:structures.tech_lab.vision|6}} | {{balance:structures.tech_lab.notes|28}} |
| machine_shop   | {{balance:structures.machine_shop.hp|3}} | {{balance:structures.machine_shop.cost|4}} | {{balance:structures.machine_shop.build_time|10}} | {{balance:structures.machine_shop.vision|6}} | {{balance:structures.machine_shop.notes|28}} |
| weapons_lab    | {{balance:structures.weapons_lab.hp|3}} | {{balance:structures.weapons_lab.cost|4}} | {{balance:structures.weapons_lab.build_time|10}} | {{balance:structures.weapons_lab.vision|6}} | {{balance:structures.weapons_lab.notes|28}} |


{{balance:cc_defense}}

**Tech tree:**

```
{{balance:tech_tree}}
```

---

## Upgrades


| Upgrade  | Cost | Time | Structure    | Effect                               |
| -------- | ---- | ---- | ------------ | ------------------------------------ |
| optics   | {{balance:upgrades.optics.cost|4}} | {{balance:upgrades.optics.time|4}} | {{balance:upgrades.optics.structure|12}} | {{balance:upgrades.optics.notes|36}} |
| plating  | {{balance:upgrades.plating.cost|4}} | {{balance:upgrades.plating.time|4}} | {{balance:upgrades.plating.structure|12}} | {{balance:upgrades.plating.notes|48}} |
| boosters | {{balance:upgrades.boosters.cost|4}} | {{balance:upgrades.boosters.time|4}} | {{balance:upgrades.boosters.structure|12}} | {{balance:upgrades.boosters.notes|53}} |
| ordnance | {{balance:upgrades.ordnance.cost|4}} | {{balance:upgrades.ordnance.time|4}} | {{balance:upgrades.ordnance.structure|12}} | {{balance:upgrades.ordnance.notes|36}} |


---

## Economy

- **Harvesting requires an extractor.** Workers cannot gather from resource tiles directly. Build an **extractor** on a resource tile (`r` = low ground, `R` = high ground) first, then issue `harvest` with that extractor's ID.
- To pick up resources, the worker must be on **matching elevation** and **adjacent** to the extractor (not on the extractor tile). Low-ground workers harvest from extractors on `r` tiles; high-ground workers harvest from extractors on `R` tiles.
- Resource tiles (`r` and `R`) are **impassable** — units cannot walk through them.
- Workers shuttle between **your own** complete extractor and **your own** nearest **command_center**, carrying up to **{{balance:constants.worker_carry_capacity}}** resources per trip. You cannot harvest from a teammate's or enemy's extractor; deposited resources always go to **your** resource pool.
- Resource nodes deplete over time; extractors stop producing when depleted.
- The header's **Income** is what your workers actually deposited at your Command Centers, averaged over the last **{{balance:constants.income_window_ticks}}** ticks.
- A build order needs its **full cost** when you give it: the cost is **reserved** (deducted) at once and shown in the header as `reserved for pending builds`. If no foundation is ever placed (every assigned worker is reassigned or killed, or the site becomes invalid), the reservation is refunded in full. Construction cancellation refunds **{{balance:construction_refund_percent}}% × the unbuilt fraction × cost**. Unit/research cancellation refunds **{{balance:queue_refund_percent}}%** of the full cost.
- Starting resources: **{{balance:constants.starting_resources}}**.

---

## Orbital Strike

- **Requirements:** a **complete** `weapons_lab` off cooldown, **{{balance:constants.orbital_strike_cost}}** resources, and one of **your own** `scout`s within square range **{{balance:constants.orbital_strike_designator_range}}** of the target. Teammates' scouts do not count.
- **Order:** `launch_strike` with the lab's `structure_id` and a map `target`. **Target visibility is not required.** Your nearest scout in range that is not already designating another strike becomes the **designating scout**.
- **Designating scout:** it drops its current order and cannot move, attack or take orders until the strike lands. Your unit list shows it as `designating strike at (x, y)`.
- **Countdown:** **{{balance:constants.orbital_strike_countdown}}** ticks. **All players** receive an `ORBITAL_STRIKE` alert each tick. Only you and your teammates see the target and the designating scout. Enemies see the scout only if it is inside their vision.
- **Cancellation:** if the designating scout dies before impact (including on the impact tick), the strike is cancelled: no damage, no refund, and the lab's **{{balance:constants.orbital_strike_cooldown}}-tick** cooldown still runs. All players receive an `ORBITAL_STRIKE_CANCELLED` alert.
- **Impact:** a flat **{{balance:constants.orbital_strike_damage}}** damage (no combat variance) to **all units and structures** in a **{{balance:orbital_area}}** area centered on the target, **including your own and your teammates'**.

---

## Combat

- All combat resolves **simultaneously** — units can trade kills.
- **Attack orders:** a unit with an `attack` order fires only at its **ordered** target (unit or structure), while it is **currently visible and within attack range**. Out-of-range targets are pursued as described below.
{{balance:auto_fire}}
- **Attack cooldowns:** when a unit attacks, it goes on cooldown for its unit-specific number of ticks. Cooldown decreases by 1 before combat. `cdN` shows remaining cooldown (omitted when zero): `cd1` can fire next tick.
- **Movement order (each tick):**
  1. **Non-attack movement** — `move`, `build`, `repair`, `harvest` orders run first.
  2. **Attack pursuit** — units with an `attack` order then pursue visible targets into attack range. If hidden, search the **last-seen tile**, or nearest reachable tile, and resume normal pursuit if reacquired. Observed target deaths clear the order. Unobserved deaths do not end the search. Reaching the search destination without finding the target clears the order and issues `ATTACK_TARGET_LOST`. If a visible target has no reachable firing position, approach as closely as possible and issue `ATTACK_TARGET_UNREACHABLE`. The order remains active.
- **One action per unit per tick:** moving units do not also harvest or make construction progress. **Exceptions:** attack pursuit may move and fire in one tick; a builder may move and place a foundation on arrival, then start construction progress the following tick.
- Damage has **±{{balance:damage_variance_percent}}% random variance**.
{{balance:matchup_rules}}
{{balance:resistances}}
- Units on **high ground** deal **+{{balance:high_ground_percent}}% damage** to enemy **units** on low ground; units attacking uphill deal −{{balance:uphill_percent}}%. Ramps are neutral. These elevation modifiers do **not** apply vs structures.
{{balance:splash}}
- **Fog of war**: you can only see within your units' and structures' vision range. Previously seen areas are remembered but may be stale.
- Automatic fire prioritizes visible, in-range non-workers, then nearest Euclidean distance, then lowest HP. To focus a specific unit, hit a structure, or chase, issue `attack` with a valid visible enemy ID from **LIVE INTEL**.

---

## Map Terrain & Minimap

All map positions — entity locations, order targets, and minimap cells — use **0-indexed** `(x, y)` coordinates with `(0, 0)` at the top-left corner.

The **MINIMAP** shows **explored terrain only** — units and structures are **not** drawn on it. Use entity coordinates from **YOUR STRUCTURES**, **YOUR UNITS**, **ALLY** sections, and **LIVE INTEL**, then look up terrain at those cells on the minimap (e.g. `^` = high ground for elevation/combat bonuses).

| Symbol | Terrain         | Notes                                                              |
| ------ | --------------- | ------------------------------------------------------------------ |
| `.`    | Open            | Normal movement and combat.                                        |
| `^`    | High ground     | +{{balance:high_ground_percent}}% damage bonus. Cannot see onto from low ground unless at ramp. |
| `/`    | Ramp            | Connects low and high ground.                                      |
| `#`    | Impassable      | Blocks movement.                                                   |
| `r`    | Resource (low)  | Mineral on low ground; impassable. Build extractor here.           |
| `R`    | Resource (high) | High-ground mineral. Impassable. Build extractor here.             |
| `?`    | Unexplored      | Not yet scouted — terrain unknown.                                 |

---

## Commands

Respond with a JSON array of order objects. Each order must have an `"action"` field.

### Unit commands

**Move** — move units to a target position:

```json
{"action": "move", "unit_ids": ["ab12cd34"], "target": [10, 15]}
```

**Attack** — attack an enemy unit or structure:

```json
{"action": "attack", "unit_ids": ["ab12cd34"], "target_id": "ef56gh78"}
```

`target_id` must be an exact enemy entity ID currently shown in **LIVE INTEL**. Fogged or remembered IDs are rejected. If you only know a coordinate, use `move` or `hold` to get units into firing range instead of inventing an ID.

**Hold** — stop and hold position. Holding combat units fire automatically at enemy units in range; add `"fire": false` to hold fire (stay silent):

```json
{"action": "hold", "unit_ids": ["ab12cd34"]}
{"action": "hold", "unit_ids": ["ab12cd34"], "fire": false}
```

### Worker commands

**Build** — target a **currently visible, empty** cell (extractors require `r`/`R`). The **full cost** is reserved when the order is accepted (rejected if you cannot afford it). Workers path to an adjacent tile and place a **1 HP foundation** with no further charge. Construction starts the following tick and continues automatically. Each adjacent builder adds progress additively. To resume an unfinished structure, give any worker a build order with the same position and structure type (at no additional cost). Damage does not reset build progress.

```json
{"action": "build", "worker_ids": ["ab12cd34"], "structure_type": "barracks", "position": [5, 5]}
```

**Harvest** — order **your** worker(s) to harvest from **your** extractor (both `worker_ids` and `extractor_id` required; ally/enemy extractors are rejected):

```json
{"action": "harvest", "worker_ids": ["ab12cd34"], "extractor_id": "ef56gh78"}
```

If the worker is already **full** (`carrying {{balance:constants.worker_carry_capacity}}/{{balance:constants.worker_carry_capacity}}`), the order keeps them on a **return trip to your CC** for that extractor. If not full, they head **to the extractor** to pick up.

**Repair** — order a worker to repair a **completed** structure that is **damaged** (`hp < max_hp`). Cannot repair structures still under construction — use `build` to resume those. {{balance:repair_cost}}

```json
{"action": "repair", "worker_ids": ["ab12cd34"], "target_id": "ef56gh78"}
```

### Structure commands

**Produce** — train a unit from a structure:

```json
{"action": "produce", "structure_id": "ab12cd34", "unit_type": "worker"}
```

**Research** — research an upgrade:

```json
{"action": "research", "structure_id": "ab12cd34", "upgrade": "optics"}
```

**Set Rally** — set rally point for newly produced units (must lie within a {{balance:rally_area}} square centered on the structure; requests outside that area are clamped to the nearest tile in the square):

```json
{"action": "set_rally", "structure_id": "ab12cd34", "position": [10, 10]}
```

**Cancel** — cancel an incomplete building, or a queued unit/upgrade. Unit cancellation removes **one last matching queued unit** (repeat to cancel more). Construction refunds depend on remaining build progress.

```json
{"action": "cancel", "structure_id": "ab12cd34"}
{"action": "cancel", "structure_id": "ab12cd34", "unit_type": "worker"}
{"action": "cancel", "structure_id": "ab12cd34", "upgrade": "optics"}
```

### Special commands

**Surrender** — concede the match.

```json
{"action": "surrender"}
```

**Launch Strike** — launch an orbital strike (requires a weapons_lab and your own scout within square range {{balance:constants.orbital_strike_designator_range}} of the target; that scout is locked until impact):

```json
{"action": "launch_strike", "structure_id": "ab12cd34", "target": [16, 16]}
```
