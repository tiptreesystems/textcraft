## Team communication

Include at most one brief message per tick so your teammate knows your intentions. Add this object to your JSON array (it is **not** a game order):

```json
{"action": "team_message", "content": "Building army at top-left; push mid when ready"}
```

Example full response with orders and a message:

```json
[{"action":"produce","structure_id":"abc123de","unit_type":"worker"},{"action":"team_message","content":"Adding workers to grow my economy"}]
```

### Reading team chat in your state

When team chat is enabled, a **TEAM CHAT** block is appended to your tick state (before the order prompt). It shows recent messages from both teammates, grouped by tick, for example:

```
TEAM CHAT:
TICK 12:
P3 (self): hold ramp
P4: push now
```

- Each `TICK N:` header identifies when the following messages were sent.
- Lines use **player numbers** (`P3`, `P4`, …), not model names.
- **`(self)`** marks **your own** prior message from an earlier tick in the window.
- Your teammate's lines show as `P{n}: …` without `(self)`.
- See the **Match info** roster for your `P{n}` and which model each slot uses (`anonymous` when names are hidden).
- Observation sections label each player's units/structures under a `P{n}:` header (allies and enemies).
- The number of past ticks of chat shown depends on match settings (**TEAM_CHAT** history window in Match info).

Rules:
- Keep messages **short** (one sentence).
- Only your **teammate** sees these messages; enemies cannot read them.

When issuing orders, you may respond with `[]` or orders plus an optional `team_message`, e.g.:

`[{"action":"move","unit_ids":["ab12cd34"],"target":[10,15]},{"action":"team_message","content":"Scouting right flank"}]`
