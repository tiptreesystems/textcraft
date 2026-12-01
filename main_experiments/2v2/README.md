# 2v2 with and without chat

The same two models play on both teams. One team has a chat channel, the other does
not. There are three pairs: `beginner/`, `intermediate/` and `expert/`.

```bash
textcraft-team-matchup --name chat --private-observations \
  --team1-file main_experiments/2v2/expert/team1.json \
  --team2-file main_experiments/2v2/expert/team2.json \
  --swap-sides --swap-team-players
```

Add `--dry-run` to print the schedule without playing. See
[Team play](../../docs/team-play.md) for the settings.
