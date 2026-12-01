# TextCraft — Game Rules

You are playing **TextCraft**, a text-based real-time strategy game.

Each tick you receive a text state summary showing your structures, units, visible enemies, a terrain minimap, and alerts. You must respond with a **JSON array** of orders.

---

## Units


| Type     | HP  | Damage | Range | Speed | Vision | Cooldown | Cost | Build Time | Tier | Notes                                                            |
| -------- | --- | ------ | ----- | ----- | ------ | -------- | ---- | ---------- | ---- | ---------------------------------------------------------------- |
| worker   | 25  | 0      | 0     | 2     | 2      | —        | 25   | 2          | 0    | Cannot attack. Builds, repairs, harvests.                        |
| scout    | 20  | 3      | 1     | 4     | 6      | 2        | 25   | 2          | 1    | Fast, high vision, fragile.                                      |
| soldier  | 40  | 10     | 2     | 2     | 3      | 2        | 50   | 3          | 1    | General-purpose ranged.                                          |
| marauder | 30  | 15     | 4     | 2     | 4      | 2        | 60   | 3          | 1    | Long-range, fragile.                                             |
| striker  | 35  | 8      | 1     | 3     | 3      | 2        | 40   | 2          | 1    | Fast melee unit.                                                 |
| enforcer | 80  | 15     | 1     | 1     | 3      | 3        | 100  | 4          | 2    | Slow melee bruiser. Requires: barracks + machine_shop.           |
| tank     | 45  | 12     | 6     | 1     | 5      | 4        | 150  | 5          | 2    | Always 3×3 splash on target; min range 3. Requires: barracks + machine_shop. |


---

## Structures


| Type           | HP  | Cost | Build Time | Vision | Prerequisites                |
| -------------- | --- | ---- | ---------- | ------ | ---------------------------- |
| command_center | 500 | 400  | 20         | 4      | —                            |
| extractor      | 150 | 100  | 5          | 2      | — (must be on resource tile) |
| barracks       | 200 | 150  | 8          | 3      | —                            |
| tech_lab       | 180 | 200  | 10         | 2      | barracks                     |
| machine_shop   | 180 | 200  | 10         | 2      | barracks                     |
| weapons_lab    | 200 | 500  | 15         | 2      | tech_lab + machine_shop      |


**Tech tree:**

```
Command Center → worker
Extractor (on resource tile)
Barracks → scout, soldier, marauder, striker
  Tech Lab → optics, plating
  Machine Shop → enforcer, tank (produce at Barracks); boosters, ordnance
  Weapons Lab (Tech Lab + Machine Shop) → orbital strike
```

---

## Upgrades


| Upgrade  | Cost | Time | Structure    | Effect                               |
| -------- | ---- | ---- | ------------ | ------------------------------------ |
| optics   | 100  | 10   | tech_lab     | +2 vision for all units              |
| plating  | 150  | 12   | tech_lab     | +15% max HP for newly produced units |
| boosters | 100  | 10   | machine_shop | +1 speed for all units               |
| ordnance | 150  | 12   | machine_shop | +15% damage for all units            |


---

## Economy

- **Harvesting requires an extractor.** Workers cannot gather from resource tiles directly. Build an **extractor** on a resource tile (`r` = low ground, `R` = high ground) first, then issue `harvest` with that extractor's ID.
- To pick up resources, the worker must be on **matching elevation** and **adjacent** to the extractor (not on the extractor tile). Low-ground workers harvest from extractors on `r` tiles; high-ground workers harvest from extractors on `R` tiles.
- Resource tiles (`r` and `R`) are **impassable** — units cannot walk through them.
- Workers shuttle between **your own** complete extractor and **your own** nearest **command_center**, carrying up to **8** resources per trip. You cannot harvest from a teammate's or enemy's extractor; deposited resources always go to **your** resource pool.
- Resource nodes deplete over time; extractors stop producing when depleted.
- Costs are deducted when an order is issued. Cancelling returns **75%** of the cost.
- Starting resources: **200**.

**Orbital Strike:** Requires a **complete** `weapons_lab` (build after `tech_lab` + `machine_shop`). Order via `launch_strike` with that lab's `structure_id` and a map `target`. Costs **300** resources; **30-tick** cooldown on that lab before it can strike again. A **5-tick** countdown begins; **all players** receive an `ORBITAL_STRIKE` alert each tick until impact (`P{n} launched an orbital strike at (x, y)! Countdown N!`, with N counting down to 0). On impact, deals a flat **200** damage (no combat variance) to **all units and structures** in a **3×3** area centered on the target.

---

## Combat

- All combat resolves **simultaneously** — units can trade kills.
- **Death alerts:** unit deaths appear as `P{owner} UNIT_LOST:` with lines like `P{killer} killed striker … at (x, y).` Structure deaths use `P{owner} STRUCTURE_DESTROYED:` / `P{killer} destroyed …`. You always see your own losses; other players' deaths only when the death cell is in your vision. Global notices (such as surrender or defeat) are still shown regardless of vision.
- **Attack orders only:** a unit fires only when it has an `attack` order and its **ordered** target (unit or structure) is in range. The engine does not pick alternate targets — idle, hold, and move orders do not attack. Out-of-range attack orders **pursue** the ordered target (see attack pursuit below) and fire once in range.
- **Attack cooldowns:** when a unit attacks, it goes on cooldown for its unit-specific number of ticks. While on cooldown it **cannot attack** (even if in range). Each tick the cooldown decreases by 1 until it reaches 0. In the state, a unit that cannot attack shows `cdN` (e.g. `cd2`); **no `cd` label means it is ready to attack**.
- **Movement order (each tick):**
  1. **Non-attack movement** — `move`, `build`, `repair`, `harvest` orders run first.
  2. **Attack pursuit** — units with an `attack` order then move toward their target at their speed. New `attack` orders require a currently visible target (**LIVE INTEL**). After acceptance: visible target → chase live position; target not visible → chase **last known position** from memory. If no tile within attack range is reachable (blocked by units or terrain), the unit still moves **as close as possible** toward the target. You receive an `ATTACK_TARGET_UNREACHABLE` alert (the order is valid and stays active).
- **One action per unit per tick (with attack exception):** if a unit moves via a non-attack order (`move`, `build`, `repair`, `harvest`), it will **not** attack, harvest, start building, or drop off/pick up resources that same tick. **Exception:** a unit that only moves because of an `attack` order **may attack on the same tick** if its ordered target is in range after that pursuit move.
- Damage has **±25% random variance**.
- **Unit matchups** (applied to final rolled outgoing damage vs enemy units):
  - **Soldier:** +30% vs striker, −40% vs marauder
  - **Striker:** +20% vs marauder, −30% vs soldier
  - **Marauder:** +40% vs soldier, −20% vs striker
- Units on **high ground** deal **+25% damage** to enemy **units** on low ground; units attacking uphill deal −25%. These elevation modifiers do **not** apply vs structures.
- **Tank** units always deal 3×3 area damage centered on their attack target (unit or structure) and cannot fire at targets closer than range 3.
- **Fog of war**: you can only see within your units' and structures' vision range. Previously seen areas are remembered but may be stale.
- **Targeting**: an `attack` order requires the exact visible enemy unit or structure `target_id` shown in **LIVE INTEL**. Targets not currently visible are rejected (`ORDER_FAILED`). Do not invent target IDs from enemy type, location, or remembered fog positions.
- Combat units do **not** auto-attack — you must issue `attack` with a valid visible enemy ID from **LIVE INTEL**, or use `move`/`hold` to position them.

---

## Map Terrain & Minimap

All map positions — entity locations, order targets, and minimap cells — use **0-indexed** `(x, y)` coordinates with `(0, 0)` at the top-left corner.

The **MINIMAP** shows **explored terrain only** — units and structures are **not** drawn on it. Use entity coordinates from **YOUR STRUCTURES**, **YOUR UNITS**, **ALLY** sections, and **LIVE INTEL**, then look up terrain at those cells on the minimap (e.g. `^` = high ground for elevation/combat bonuses).

| Symbol | Terrain         | Notes                                                              |
| ------ | --------------- | ------------------------------------------------------------------ |
| `.`    | Open            | Normal movement and combat.                                        |
| `^`    | High ground     | +25% damage bonus. Cannot see onto from low ground unless at ramp. |
| `/`    | Ramp            | Connects low and high ground.                                      |
| `#`    | Impassable      | Blocks movement.                                                   |
| `r`    | Resource (low)  | Mineral on low ground; impassable. Build extractor here.           |
| `R`    | Resource (high) | Mineral on high ground; impassable. Build extractor here.          |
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

When the target is a structure, the unit attacks that structure (not nearby units) once in range. You must issue `attack` orders for units to fire — they will not auto-attack enemies that wander into range.

**Hold** — stop and hold position:

```json
{"action": "hold", "unit_ids": ["ab12cd34"]}
```

### Worker commands

**Build** — order a worker to construct a structure. The target cell must be **currently visible** (not in fog — explored memory is not enough). For a **new** build, the cell must be **empty** when the order is given (extractors may target `r`/`R` resource tiles). To **resume** an interrupted build, issue `build` at the **same position** with the **same structure type** and any worker — the existing incomplete structure continues with **no additional resource cost** (no `ORDER_FAILED` alert). The worker paths to a tile **adjacent** to the site and builds from there — workers never stand on the structure cell. Construction starts at **1 HP**; each adjacent builder adds HP and speeds the build timer (**multiple workers stack additively**). Structures under construction can be attacked; damage carries over to the completed building.

```json
{"action": "build", "worker_ids": ["ab12cd34"], "structure_type": "barracks", "position": [5, 5]}
```

**Harvest** — order **your** worker(s) to harvest from **your** extractor (both `worker_ids` and `extractor_id` required; ally/enemy extractors are rejected):

```json
{"action": "harvest", "worker_ids": ["ab12cd34"], "extractor_id": "ef56gh78"}
```

If the worker is already **full** (`carrying 8/8`), the order keeps them on a **return trip to your CC** for that extractor. If not full, they head **to the extractor** to pick up.

**Repair** — order a worker to repair a **completed** structure that is **damaged** (`hp < max_hp`). Cannot repair structures still under construction — use `build` to resume those. **Cost:** each repairing worker consumes **1 resource per tick** while it repairs. If you have 0 resources, repair does not apply and you will receive a `REPAIR_STALLED_NO_RESOURCES` alert.

```json
{"action": "repair", "worker_ids": ["ab12cd34"], "target_id": "ef56gh78"}
```

### Structure commands

**Produce** — train a unit from a structure:

```json
{"action": "produce", "structure_id": "ab12cd34", "unit_type": "soldier"}
```

**Research** — research an upgrade:

```json
{"action": "research", "structure_id": "ab12cd34", "upgrade": "optics"}
```

**Set Rally** — set rally point for newly produced units (must lie within a 5×5 square centered on the structure; requests outside that area are clamped to the nearest tile in the square):

```json
{"action": "set_rally", "structure_id": "ab12cd34", "position": [10, 10]}
```

**Cancel** — cancel production or construction (75% refund):

```json
{"action": "cancel", "structure_id": "ab12cd34"}
```

### Special commands

**Surrender** — concede the match.

```json
{"action": "surrender"}
```

**Launch Strike** — launch an orbital strike (requires weapons_lab):

```json
{"action": "launch_strike", "structure_id": "ab12cd34", "target": [16, 16]}
```
