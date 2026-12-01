## Scratchpad

**Update Scratchpad** — update your persistent text buffer (optional). Add this object to your JSON array (it is **not** a game order; it is stripped before orders reach the engine):

```json
{"action": "update_scratchpad", "content": "free-form strategic notes"}
```

Rules:

- The scratchpad has a hard character cap. Content beyond the cap is truncated from the end.
- `update_scratchpad` replaces the entire scratchpad. Include everything you want to keep.
- Updating is optional; if you omit it, the scratchpad stays unchanged.
- Your private scratchpad is shown to you at the start of every tick.
- Your scratchpad remains private to you. Use `update_scratchpad` for private strategic memory.

**Use it in whatever way helps you win.**
