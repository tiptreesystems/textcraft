# Tournaments, ratings, and resume

[Documentation index](README.md)

## Run a tournament

From the repository root, run one game between scripted bots:

```bash
python examples/run_tournament.py --name bot-example --models random economy \
  --maps simple_2p --games-per-map 1 --max-ticks 100
```

The default output locations are `data/tournaments.db`, `data/reports/` and
`data/replays/`. Choose a different database with `--db`. Pass `--help` to
each runner for its own defaults. Python callers can use
[MatchConfig and the tournament configurations](../textcraft/tournament/config.py).

## Round-robin tournaments

Choose entrants and a checked-in map pool, repetitions per map, and whether to
swap sides. Every unordered entrant pair plays the configured game set. For N
entrants, M maps, R repetitions and S side slots (1 or 2), a fresh complete pool
has N(N−1)/2 × M × R × S games. A game that reaches its tick limit unresolved is
a draw. In v1.3.2 a Command Center game can also end in a draw early if neither
side can destroy the opposing Command Centers in the remaining ticks.
Reusing stored games can reduce the number of new games actually run.

The player/model ID is the rating identity, distinct from the provider route.
Use unique entrant IDs for different thinking/scratchpad/skill configurations.
See [schedule.py](../textcraft/tournament/schedule.py) and
[tournament.py](../textcraft/tournament/tournament.py).

## Ratings and metrics

[Elo](../textcraft/tournament/elo.py) starts at 1500. K decays linearly from 32 to
16 over the first 30 games per entrant. The implementation reports bootstrap
intervals (default 500 resamples, seed 42), not Bayesian posterior intervals.
Elo depends on processing order and is distinct from the fitted Bradley–Terry
ratings included in Swiss reports.

The match runner records metrics such as failed orders and peak resources.

## Handicap mode

Set `"handicap": true` on the entrant whose calls you want to restrict.
With `"handicap_period": 5`, that player gets four normal decisions, then
submits empty orders on the fifth tick without an LLM call. This cycle
repeats. The minimum period is 2, which is also the default when a
handicapped player omits the period.

## Player configs (`--players-file`)

Tournaments accept a JSON/YAML players file (see the [example player roster](#example-player-roster)) as an alternative to `--models`. Each entry has a unique `id` (used for ELO, DB slots, and replay paths) and a `model` string. Optional per-player overrides: `output_token_limit_param`, `history_window`, `order_history_window`, `enable_scratchpad`, `enable_memory`, `anonymous`, `enable_team_chat`, `conversation_history_window`, `scratchpad_char_cap`, `skills`, `temperature`, `prompt_cache_mode`, `max_tokens`, `urge_action_max_tokens`, `max_retries`, `max_turn_time`, `handicap`, `handicap_period`, `litellm_extras`. Unset fields inherit tournament CLI defaults (for team seats, `enable_team_chat` / `conversation_history_window` inherit the team default first). The round-robin and Swiss runners default to a 300-second turn budget. Once that budget expires, the agent skips further retries. `examples/run_tournament.py` and `examples/run_swiss_tournament.py` accept `--urge-action-max-tokens`; zero disables output-limit recovery. `examples/demo_1v1_llms.py` / `examples/demo_2v2_llms.py` / `examples/run_tournament.py` accept `--no-memory` to omit the MEMORY observation section and MEMORY-related Important Notes in the system prompt, and `--no-scratchpad` to omit scratchpad guidance and live scratchpad messages (demos apply these to all seats; tournaments use CLI defaults unless a players-file entry overrides `enable_memory` / `enable_scratchpad`).

Round-robin runs key slots by `(player_a_id, player_b_id, map, swapped)` in the shared `--db` file — completed games are skipped unless `--force-recompute`.

**Skills:** per-player `skills` references a stored handbook (`lineage_id` + `generation` under `data/skills/store/`) or a text file. Injected into the LLM context at match time; tournaments do not change handbooks (see [skills](skills-and-teachers.md)).

**Logging & cost:** `--log-dir` writes per-game LLM call JSON in each game folder under `p1/` or `p2/` (up to `p4/` in team games). With replays enabled, omitting `--log-dir` stores the calls alongside the replay. Retries remain in the same per-turn JSON. `response_cost_usd` sums all available numeric attempt costs and is `null` if none are available. The runner sums each seat's `total_cost_usd` in the game's `llm_stats` when printing run and cumulative pool totals.

**Opponent identity:** By default, agents are told only the opponent's slot (`- OPPONENT: P2`, `- PLAYER_NAMES: anonymous`), not its model. Pass `--no-anonymous` (or per-player `anonymous: false`) to add the name: the LiteLLM model id, or a scripted bot class name such as `RushBot`. A per-player setting overrides the tournament flag.

### Example player roster

Save this JSON as `players.json` and pass it with `--players-file players.json`. The Haiku entry requires generation 2 of `example_lineage` in `data/skills/store/`. Supply your own stored handbook or omit the `skills` field to run without one.

```json
{
  "players": [
    {
      "id": "sonnet-no-scratch",
      "model": "vertex_ai/claude-sonnet-4-6",
      "enable_scratchpad": false,
      "enable_memory": false,
      "history_window": 1
    },
    {
      "id": "sonnet-short-recap",
      "model": "vertex_ai/claude-sonnet-4-6",
      "enable_scratchpad": true,
      "history_window": 1,
      "order_history_window": 5,
      "max_retries": 1,
      "max_turn_time": 300.0
    },
    {
      "id": "haiku-skills-g2",
      "model": "vertex_ai/claude-haiku-4-5",
      "enable_scratchpad": true,
      "history_window": 1,
      "skills": {
        "lineage_id": "example_lineage",
        "generation": 2,
        "store_dir": "data/skills/store"
      }
    },
    {
      "id": "sonnet-handicap-5",
      "model": "vertex_ai/claude-sonnet-4-6",
      "handicap": true,
      "handicap_period": 5
    },
    {
      "id": "random-baseline",
      "model": "random"
    }
  ]
}
```

## Team tournaments

Use `--teams-file` with the round-robin or Swiss runner to rate
teams on four-player maps. Each team has a unique `id` and two players. The
default team maps are `simple_4p`, `simple_map_control_4p` and
`king_of_the_hill_4p`.

To play one pair of teams with independent side and teammate swaps, use
`examples/run_team_matchup.py` with two individual team files.
The [team-play guide](team-play.md) covers configuration, chat delivery,
seat assignments, and resuming.

## Swiss tournaments

`examples/run_swiss_tournament.py` provides an exact-round Swiss interface over the same ordered entrants and full matchup settings. Each pairing plays every configured map/repetition/side slot. Game points are W=1, L=0, D=0.5. Once every pairing in a round completes, cumulative points determine the next leaderboard; exact point ties retain initial entrant order. No next-round pairing or game may begin before that barrier.

Pairing uses a global minimum-cost perfect matching. It first seeks a complete set of unseen opponents, then minimizes score and rank gaps. A configurable `pairing_window` (default 5) is the centered, boundary-shifted set of nearby leaderboard positions used to decide local opponent exhaustion. Rematches are progressively enabled when both endpoints, then either endpoint, have exhausted fresh nearby opponents; an all-edge fallback guarantees an exact round. The relaxation level is persisted. When side swapping is off, otherwise tied pair orientations minimize cumulative P1/P2 exposure.

For odd `N`, one player sits out per round and receives neutral `G/2` points, where `G = maps × games_per_map × side_slots`. Bye selection prioritizes fewest previous byes, lowest accumulated score, most played matchups, and lower leaderboard/input position. A bye is tracked separately: it contributes to the Swiss Total but not to the player-vs-player matrix, ELO, or Bradley–Terry fit.

The exact actual-game count through `R` rounds is `R × floor(N/2) × G`. Game position is deterministic: `global_game_index = ((round-1) × floor(N/2) + (match-1)) × G + local_game_index`, and `seed = base_seed + global_game_index × 9973`. Map order, repetition order, nonswap, then swap define local order. Every actual game therefore has a distinct seed unaffected by concurrency, completion order, or restarts.

Run the same `--name` against the same `--db` to resume the saved schedule. The runner reuses completed games and plays the missing ones. Increase `--rounds` to append rounds from the saved standings. Use a new name when changing entrants or their order, maps or their order, repetitions, side swapping, seed, pairing, or scoring.

Matchups run sequentially by default. With `--parallel-matchups`, each active pairing can run up to `--concurrency` games at once. You can change concurrency when resuming.

Reports contain before/after standings, pairings, W–L–D points, game seeds, byes, ELO, costs, cumulative directed score matrices, and a regularized Bradley–Terry model. Draws are split into half-wins for Bradley–Terry. Its full matrix is an expected score of row versus column, not separate W/D/L probabilities. [`plot_swiss_tournament.py`](../main_experiments/leaderboard/plot_swiss_tournament.py) exports every cumulative round matrix and the final Bradley–Terry matrix as PNG and CSV. Bradley–Terry rows/columns are sorted by rating from strongest to weakest; the pairwise matrix and width-fitted ranked ability/rating table are separate PNGs, while the CSV includes scalar columns in the same order.

## Resuming a run

The database records which games completed. Keep it with the matching reports,
logs and replays when moving a run. Use a new name for a different Swiss
run or team matchup. For round-robin runs, a separate database
isolates a new pool from previously completed games.
