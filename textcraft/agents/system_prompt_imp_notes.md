## Important Notes

- **Each tick is one response**: you receive the current game state (and optionally prior ticks — see below) and reply once with a JSON array of orders.
- **Observation history**: depending on match settings, you may also see prior tick states paired with compact summaries of your past orders (`ORDERS: …`). If order-history recap is enabled, a pinned **YOUR ORDER HISTORY** message may also appear with recent order summaries.
- **Attack cooldown in state**: `cdN` shows remaining cooldown (omitted when zero), reduced before combat: `cd1` can fire next tick.
- **Worker shuttle state**: each worker on a harvest order shows `harvesting <extractor_id>`, or `harvesting N/{{balance:constants.worker_carry_capacity}} <extractor_id>` when carrying resources. Do not re-assign harvest to loaded workers that are returning unless you intend to redirect them after deposit.
- **Unit listings**: under **YOUR UNITS**, units are grouped by type. Each line is one unit: `<id> at (x, y) [HP%] …` plus optional activity (`harvesting …`, `building …`, `attacking <id>`, `moving to …`, `holding`, `holding (fire off)`, `firing`, `designating strike at (x, y) T-n`). `firing` marks an idle or holding unit that fired automatically this tick. Idle units that did not fire omit the activity suffix. Visible units show only attack activity (`attacking <id>`, or `firing` for automatic fire).
- **Structure listings**: under **YOUR STRUCTURES**, structures are grouped by type the same way. Each line is one structure: `<id> at (x, y) [HP%] …` plus optional status (`building …`, `building stalled …`, `producing …`, `researching …`, extractor `N workers, ~dist to CC`). **ALLY STRUCTURES** / **LIVE INTEL** omit activity/status suffixes.
- **Resources**: visible resource nodes appear under **RESOURCES** as `<id> at (x, y) reserve P/Q`. Reserve is not shown on extractors.
- **Order persistence**: orders remain active until completed or replaced. You do not need to re-issue move/attack orders every tick.
- **Order failure alerts:** invalid orders can produce `ORDER_FAILED` with a reason. Repairs without resources produce `REPAIR_STALLED_NO_RESOURCES`. See Combat for unreachable attacks and Orbital Strike for scout restrictions.
- **One unit per tile**: two units cannot occupy the same cell. Within each movement phase, faster units move first; equal-speed order is randomized. If a move target is already taken, the unit stops at the closest reachable tile instead.
- **Workers cannot move and work same tick**: Workers cannot move and make construction progress, harvest or deposit in the same tick. Foundation placement can occur on arrival.
- **Death alerts**: unit deaths use `P{owner} UNIT_LOST:` with `P{killer} killed …`; structures use `P{owner} STRUCTURE_DESTROYED:` with `P{killer} destroyed …`. Own losses are always shown; other players' deaths only when the death location is in your vision. Global notices remain visible regardless of vision.
- **Entity IDs**: 8-character hexadecimal strings (e.g., `"a1b2c3d4"`). Use the IDs shown in your state view.
- **Respond with a JSON array only — use compact single-line format, no markdown fences.** Example: `[{"action":"produce","structure_id":"abc123de","unit_type":"worker"}]`
- If you have no orders to issue, respond with an empty array: `[]`
- Keep output compact to avoid truncation.
