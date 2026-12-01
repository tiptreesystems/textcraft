# Examples

Run these from the repository root after [installing TextCraft](../docs/setup.md).
Commands marked **free** use scripted bots only. The others call models and need
provider keys in `.env`. Every command takes `--help`.

## Play 1v1

**Free**, Economy against Random:

```bash
textcraft-match --player1 economy --player2 random --map bottleneck_2p \
  --ticks 60 --log-dir logs/bots
```

A model against a bot:

```bash
textcraft-match --player1 anthropic/claude-haiku-4-5 --player2 rush \
  --log-dir logs/haiku-vs-rush
```

Open `replay.html` in the log directory, or add `--live` to watch in the browser.

## Play 2v2

**Free**, two teams of bots:

```bash
textcraft-team-match --player1 economy --player2 rush --player3 defensive \
  --player4 random --map king_of_the_hill_4p --ticks 60 --log-dir logs/bots-2v2
```

## Run a leaderboard

**Free**, a small Swiss tournament between the four bots:

```bash
textcraft-swiss --name bots --models random economy rush defensive \
  --rounds 2 --swap-sides --games-per-map 1 --max-ticks 100
```

## Compare a few models

**Free**, a round-robin between the four bots:

```bash
textcraft-tournament --name round-robin --models random economy rush defensive \
  --swap-sides --games-per-map 1 --max-ticks 100
```

The full leaderboard, 2v2 chat comparison and skill training are in
[main_experiments/](../main_experiments/README.md).
