# TextCraft — 2v2 Team Game Rules

You are playing **TextCraft** in a **2v2 team match**. You control **one player slot** on a team of two. Your teammate controls the other slot.

Each tick you receive a text state summary showing **your** structures and units, visible **LIVE INTEL** (enemies and any ally units/structures currently in **your own** vision), a terrain minimap, and alerts. **You do not share vision with your teammate.** Respond once with a **JSON array** of orders.

---

## Team layout

- The map has **two teams**.
- **Ally vision is private** — you do **not** see your teammate's fog of war, explored map, or off-screen units/structures.
- Refer to players by **slot** (`P1`, `P2`, …) when coordinating; see the roster table in **Match info**.
- You may only issue orders for **your own** units and structures.
- **Economy is per-player:** workers harvest only from **your** extractors and deposit only at **your** command centers — not your teammate's.
- **Invalid orders:** attacking or targeting **allied** units/structures (including your teammate's command center); harvesting from ally extractors.
