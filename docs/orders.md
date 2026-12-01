# Orders and validation

[Documentation index](README.md)

## Response format

All orders are JSON objects submitted as a list per tick. IDs are strings copied
from the observation. For example (replace these illustrative IDs):

```json
[
  {"action": "produce", "structure_id": "barracks_a", "unit_type": "soldier"},
  {"action": "move", "unit_ids": ["soldier_a", "soldier_b"], "target": [14, 18]}
]
```

**Surrender:** `{"action": "surrender"}` marks the issuing player for elimination at end of tick (before the win check). All of that player's units and structures are destroyed — the same wipe as CC-loss elimination in team games. Other orders in the same response are ignored. In **1v1**, the opponent wins. In **2v2**, only the surrendering seat is wiped; the teammate continues until their CCs fall or they surrender.

**Order persistence:** Orders persist until completed, countermanded, or the unit dies. A unit moving to (14, 18) will continue moving there on subsequent ticks without re-issuing the order. The state description includes each unit's current order so the LLM knows what's already in motion. `[]` is a valid response issuing no new orders, not necessarily a failed call. `hold` explicitly replaces a standing order.

## Action reference

The authoritative validation is in [orders.py](../textcraft/engine/orders.py).

| Action | Fields besides `action` | Purpose |
| --- | --- | --- |
| `move` | `unit_ids`, `target: [x,y]` | Move selected units |
| `attack` | `unit_ids`, `target_id` | Pursue and attack one visible enemy entity |
| `hold` | `unit_ids`, optional `fire` (default `true`) | Stop current orders and stay in place. Soldiers, marauders, strikers, enforcers and tanks automatically fire at visible enemy units in range. Use `"fire": false` to hold fire. A non-boolean `fire` fails as malformed |
| `build` | `worker_ids`, `structure_type`, `position` | Start or resume construction |
| `harvest` | `worker_ids`, `extractor_id` | Shuttle from an owned extractor to an owned command center |
| `repair` | `worker_ids`, `target_id` | Repair a completed owned structure |
| `produce` | `structure_id`, `unit_type` | Append a unit to a production queue |
| `research` | `structure_id`, `upgrade` | Queue research at the appropriate structure |
| `set_rally` | `structure_id`, `position` | Set the preferred spawn position for new units within the 5×5 area centered on their producer |
| `cancel` | `structure_id`; `unit_type` or `upgrade` for a queued item | Cancel unfinished construction or the last matching queue item |
| `launch_strike` | `structure_id`, `target` | Launch a weapons-lab strike, designated by your nearest free scout within square range 6 of the target |
| `group` | `unit_ids`, `name` | Assign a group; supported by the engine, omitted from the base LLM prompt |
| `surrender` | None | Eliminate the issuing player |

The LLM wrapper also handles scratchpad updates and `team_message` actions when
enabled. Use `update_scratchpad` to replace the private scratchpad. The schemas are in the
[scratchpad prompt](../textcraft/agents/system_prompt_scratchpad.md) and
[chat prompt](../textcraft/agents/system_prompt_2v2_team_chat.md).
These update agent context, not army movement or the shared game economy.

## Construction and cancellation

A new build order needs its full cost and reserves
it when accepted (otherwise `ORDER_FAILED`, insufficient resources). Workers approach
the site, then place one shared 1-HP foundation on arrival with no further charge. The
following tick begins automatic progress. Workers cannot stand on the site. A pending
build has no structure ID yet; stop it by replacing the workers' orders with `hold` or
another order, which refunds the reservation in full once no worker is assigned. Construction completed this tick becomes available to new orders next tick.

```json
[
  {"action": "cancel", "structure_id": "unfinished_barracks"},
  {"action": "cancel", "structure_id": "barracks_a", "unit_type": "soldier"},
  {"action": "cancel", "structure_id": "tech_lab_a", "upgrade": "optics"}
]
```

Construction refunds 75% of the unbuilt fraction of cost, based on remaining work,
not HP. Unit/research refunds are 90% of the full original cost regardless of
progress. Refunds round down. Each explicit queue cancellation removes one last
matching item, so repeated orders can cancel multiple soldiers. Missing matches,
both selectors together, destroyed structures, and unqualified cancellation of a
completed building produce `ORDER_FAILED`. Combat destruction yields no refund.

Optics and Plating are researched at the Tech Lab, Boosters and Ordnance at the
Machine Shop. All military units are produced at the Barracks; enforcers and tanks
also require a completed Machine Shop. Set `structure_id` to the producer’s ID.

## Validation

Workers can receive ordinary unit `attack` orders, replacing harvesting, building,
or repair. Command Centers cannot: their defensive fire and target selection are
automatic engine behavior, independent of model orders and production/rally settings.
See [structure rules](game-engine.md#structure-stats) for range and targeting.

`launch_strike` requires `0 <= x < map.width` and `0 <= y < map.height`.
Out-of-bounds targets produce `ORDER_FAILED` without spending resources, starting
the lab cooldown, or creating a strike. In-bounds edge targets remain valid even
when part of the 3×3 blast lies outside the map. It also needs one of your own scouts
within Chebyshev distance 6 of the target that is not already designating a strike;
otherwise it fails with `ORDER_FAILED` (naming the reason: no scouts, all busy, or the
nearest free scout's distance), again without side effects. Checks run in order: lab,
cooldown, bounds, resources, designator. Several labs in one order list are assigned
scouts greedily in list order and need distinct scouts. The designating scout drops its
order; `move`, `attack` and `hold` orders naming it fail per unit with one `ORDER_FAILED`
alert while the other units in the order proceed, until the strike lands or is cancelled.
Target visibility is not required: an eligible scout can designate a strike into fog.

Accepted `attack` orders follow visible targets into firing range. If contact is
lost, the unit searches the last-seen tile (or the closest reachable tile) and cannot
fire at the hidden target. Reacquisition resumes pursuit. Observed target deaths
clear the order; unseen deaths do not. An unsuccessful completed search clears the
order and emits `ATTACK_TARGET_LOST`.

New `build` orders require a visible tile and new `attack` orders require a visible enemy. A teammate’s vision counts when shared ally observations are enabled. The `ORDER_FAILED` alert gives the reason when validation fails, such as insufficient resources or an invisible attack target.
