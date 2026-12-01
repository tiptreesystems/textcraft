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
| `hold` | `unit_ids` | Stop current orders |
| `build` | `worker_ids`, `structure_type`, `position` | Start or resume construction |
| `harvest` | `worker_ids`, `extractor_id` | Shuttle from an owned extractor to an owned command center |
| `repair` | `worker_ids`, `target_id` | Repair a completed owned structure |
| `produce` | `structure_id`, `unit_type` | Append a unit to a production queue |
| `research` | `structure_id`, `upgrade` | Queue research at the appropriate structure |
| `set_rally` | `structure_id`, `position` | Set the preferred spawn position for new units within the 5×5 area centered on their producer |
| `cancel` | `structure_id` | Cancel construction or the first queued item |
| `launch_strike` | `structure_id`, `target` | Launch a weapons-lab strike |
| `group` | `unit_ids`, `name` | Assign a group; supported by the engine, omitted from the base LLM prompt |
| `surrender` | None | Eliminate the issuing player |

The LLM wrapper also handles scratchpad updates and `team_message` actions when
enabled. Use `update_scratchpad` to replace the private scratchpad. The schemas are in the
[scratchpad prompt](../textcraft/agents/system_prompt_scratchpad.md) and
[chat prompt](../textcraft/agents/system_prompt_2v2_team_chat.md).
These update agent context, not army movement or the shared game economy.

## Validation

New `build` orders require a visible tile and new `attack` orders require a visible enemy. A teammate’s vision counts when shared ally observations are enabled. The `ORDER_FAILED` alert gives the reason when validation fails, such as insufficient resources or an invisible attack target.
