# Leaderboard

8 models, 7 rounds, 280 games. [players.json](players.json) lists the models.

```bash
textcraft-swiss --name leaderboard \
  --players-file main_experiments/leaderboard/players.json \
  --rounds 7 --swap-sides --games-per-map 1 --max-ticks 250 \
  --tick-timeout 300 --max-turn-time 600 --max-retries 5 \
  --urge-action-max-tokens 4096 --concurrency 5 --parallel-matchups
```

Rerun the same command to resume. Plot a finished leaderboard with:

```bash
python main_experiments/leaderboard/plot_swiss_tournament.py \
  --report data/reports/swiss_tournament_leaderboard.json
```

See [Tournaments](../../docs/tournaments.md) for the format and settings.
