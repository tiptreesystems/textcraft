# Replays, logs and diagnostics

[Documentation index](README.md)

## Artifacts and ownership

| Artifact | Contents | Role |
| --- | --- | --- |
| `replay.json` | Initial state, per-tick snapshots/events/orders and available agent/chat metadata | Game trajectory and analysis input |
| `replay.html` | Interactive rendering of the replay | Human review, not the authoritative completion record |
| `pN/call_NNNN.json` | One LLM player turn with response, usage, timing and retry/recovery accounting | Inference diagnostics |
| `games.tick_log_json` (SQLite) | Per-tick metrics saved with the completed tournament game when tick logging is enabled | Inspect resource and unit counts over time |
| SQLite database | Saved configs, schedules and completed game results | Resume |
| Report JSON/text/CSV/PNG | Aggregates derived from recorded games | Results and plots |

Exact paths depend on `--log-dir`, `--replay-dir`, `--report-dir` and the runner.
Tournament replay paths usually include matchup, map, side and repetition.
Swiss runs add round identifiers. The two-team runner adds explicit seat
permutations and `attempt_NNN` for restarted incomplete games. Only the
completed attempt counts as a game.

## What a call count means

One `call_*.json` normally represents one player turn, not one HTTP request.
Ordinary retries and capped-output recovery are aggregated into that record.
Provider SDK retries may occur inside one LiteLLM attempt and appear only in
terminal/SDK logs. Application retry counts therefore need not equal HTTP counts.

Reasoning and cache counts can be subsets of the input and output counts. A cost of
`null` means unknown, not free. See [agent log fields](agents.md#llm-retries-timing-and-call-logs).

## Watch or regenerate a replay

Open `replay.html` in a browser. The file embeds the game data, viewer, and
sprites, so you can share it as a standalone file.

The viewer opens paused at 0.25×. Use the tick slider or step buttons to inspect
a turn, and the speed controls to change playback. Scroll over the map to zoom,
drag to pan, and use the reset control to return to the full map. Select a
player or team view to inspect fog of war. For 2v2 games with recorded chat,
the side panels have **Players** and **Chat** tabs.

The replay’s `config` records the game version, build information, and balance
settings used by the match.

To regenerate `replay.html` beside an existing `replay.json` with this release's
viewer, use this Python snippet:

```python
import json
from pathlib import Path
from textcraft.tournament.replay import save_replay_html

source = Path("path/to/replay.json")
save_replay_html(json.loads(source.read_text(encoding="utf-8")), source.parent)
```
