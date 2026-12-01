# Team play and ordered matchups

[Documentation index](README.md)

## Information and ownership

- Each player controls only their own units/structures.
- **Shared ally observations** are per map team (default on). When on, teammates share vision/explored fog and observations include `ALLY UNITS` / `ALLY STRUCTURES`. When off, there are no ALLY sections; ally entities appear under **LIVE INTEL** only when inside that player's **own** vision. Asymmetry is allowed (one team shared, the other private).
- **Per-player economy:** workers harvest only from their owner's extractors and deposit only at their owner's command centers.
- Attacking allied units/structures is an invalid order. Harvesting from ally extractors is also rejected.
- **Surrender** eliminates only the issuing seat (units/structures wiped); the teammate continues.
- LLM agents use `system_prompt_2v2.md` (shared vision) or `system_prompt_2v2_private.md` (private vision), with optional private team chat (`team_message` in orders JSON).
- Team chat is off by default. In `textcraft-team-match`, use `--conversation team1`, `--conversation team2`, or `--conversation both`. Each participating team needs two LLM players.
- **`--conversation-window N`** (default 1): number of ticks of team chat history injected into the state prompt.
- Chat is rendered with per-tick headers, e.g. `TICK 12:` then `P3 (self): …` / `P4: …` — `(self)` marks the viewing agent's own prior messages; player numbers map to models in the dynamic **Match info** table (or `anonymous` when names are hidden). Same grouping appears in the replay HTML conversation panel.
- **`--history-window N`** (default 1): same observation-history control as 1v1 (`examples/demo_1v1_llms.py`, `examples/demo_2v2_llms.py`, `examples/run_tournament.py`). **`--order-history-window N`** (default 0) disables the pinned order recap by default; positive values retain that many recent entries.
- **`--no-team1-shared-obs` / `--no-team2-shared-obs`**: disable shared vision for that map team in `examples/demo_2v2_llms.py`.
- **2v1 seats:** pass `none` / `-` / empty for any of `--player1`…`--player4` to vacate a seat (exactly 3 filled seats). The remaining player on that map team owns **both** start Command Centers. Solo seats keep the 1v1 rules prompt (`team_mode=False`, no ally/team-chat sections) but use the same **Match info** roster table as 2v2.

## Config precedence and chat delivery

Team configs contain two nested player entries. Player values override team
defaults, which override runner defaults. Chat activates only when every present
teammate opts in and both are LLM agents. A team with chat disabled cannot change
the other team's chat window.

`conversation_history_window` is enforced independently for each seat. Zero
omits past chat without preventing messages from being sent. Messages generated
on tick T first appear in the teammate’s observation on tick T+1 when the
chat window is positive. Observation history, order recap, scratchpad and
conversation history are independent controls. Replay chat panels can use the
largest window on their own team for display without changing any player's
actual prompt.

## Ordered two-team matchups

`examples/run_team_matchup.py` accepts two individual team JSON objects and preserves
their player order. In the normal 4p pool, P1/P2 are upper/lower left and P3/P4
are upper/lower right. Private observations, chat, skills and model settings
follow the configured player/team when assignments are swapped.

For M maps and R repetitions:

| Options | Games |
| --- | ---: |
| No swaps | M × R |
| `--swap-sides` | 2 × M × R |
| `--swap-team-players` | 4 × M × R |
| Both options | 8 × M × R |

Within-team swapping independently reverses either team, giving four player-order
combinations. Thus three maps, one repetition and both swaps produce 24 games per
group.

Preview the schedule without API calls, database writes or games:

```bash
python examples/run_team_matchup.py --name preview \
  --team1-file main_experiments/2v2/expert/team1.json \
  --team2-file main_experiments/2v2/expert/team2.json \
  --swap-sides --swap-team-players --dry-run
```

## Resume and partial attempts

A name within a database identifies a resumable match set. Completed compatible
games are reused, including when side/player-swap coverage is expanded. New
repetitions or appended maps preserve existing seeds. Immutable roster, provider,
thinking, chat or observation changes require a new name rather than silently
relabeling old results. Operational limits can change within the runner's
compatibility rules.

The first recorded attempt uses `attempt_000/`. An interrupted game restarts
from tick zero in the next attempt directory. The database identifies the
completed result. See [tournament resume](tournaments.md) for other formats.

## Other team tournaments

`examples/run_tournament.py --teams-file` schedules team-vs-team round-robin on 4p maps
and rates team IDs with Elo. The roster can be a JSON or YAML list of teams, or an object with a `teams` list. Supply at least two teams with unique team IDs and two players per team. Player IDs must be unique across the roster.
