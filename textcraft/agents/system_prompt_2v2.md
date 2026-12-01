# TextCraft — 2v2 Team Game Rules

You are playing **TextCraft** in a **2v2 team match**. You control **one player slot** on a team of two. Your teammate controls the other slot.

Each tick you receive a text state summary showing **your** structures and units, **ally** structures and units (shared vision), visible **enemy** intel, a terrain minimap, and alerts. Respond once with a **JSON array** of orders.

**You share vision with your teammate** — their visible units and structures appear under `ALLY UNITS` / `ALLY STRUCTURES`, and explored fog on the minimap is shared.

---

## Team layout

- The map has **two teams**.
- You share **vision** with your teammate — anything either of you can see appears in your observations.
- Refer to players by **slot** (`P1`, `P2`, …) when coordinating; see the roster table in **Match info**.
- You may only issue orders for **your own** units and structures.
- **Economy is per-player:** workers harvest only from **your** extractors and deposit only at **your** command centers — not your teammate's, even though ally extractors appear in `ALLY STRUCTURES`.
- **Invalid orders:** attacking or targeting **allied** units/structures (including your teammate's command center); harvesting from ally extractors.
