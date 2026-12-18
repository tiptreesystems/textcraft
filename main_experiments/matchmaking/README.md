# Cumulative matchmaking

Start with a completed 1v1 Swiss tournament. Each new player can face the
original entrants and all earlier additions. The runner refits the ratings
from completed games, keeping the Swiss database and each extension separate.

## Run

From the repository root, install the optional dependencies with
`python -m pip install -e ".[matchmaking]"`. Edit [config.json](config.json) to point to your Swiss database
and tournament name. The example uses Luna with an illustrative cost estimate
of $0.13 per player-game. Replace the provider settings and estimate as needed.

Preview the roster, game counts and next matchup without writes or API calls.

```bash
python main_experiments/matchmaking/run_matchmaking.py --config main_experiments/matchmaking/config.json --dry-run
```

To play, configure the required provider keys and explicitly pass `--run`.
Live games can incur API charges.

```bash
python main_experiments/matchmaking/run_matchmaking.py --config main_experiments/matchmaking/config.json --run
```

## Add another player

Copy the config and change `new_player` (including its unique `id`), the cost
estimate and the game target. Keep `source_db`, `source_name`, `leaderboard_dir`
and `prior_sd` unchanged. Run the same command with the new config path.
All relative paths start at the working directory.

For example, 280 Swiss games plus 20 Luna games give the next entrant 300
prior results and nine possible opponents. The runner loads the saved player
settings for all nine. It selects the pair with the lowest estimated cost
among those within 10% of the best information gain. Both seats play on one
map, then the runner repeats the selection. The example rotates maps every two
games and caps each matchup at ten games across both players' databases.

```text
runs/matchmaking/
├── cumulative/
│   ├── leaderboard.txt
│   └── leaderboard.json
├── gpt-6-luna-xhigh-no-scratchpad/
│   └── extension.sqlite
└── next-model/
    └── extension.sqlite
```

Each entrant directory also holds its reports and game artifacts. Keep the
directories together. The shared standings include each completed game once,
even if its partner game is interrupted. A player joins after its first result.
The runner reads the databases directly, so a missing report can be regenerated
by rerunning an already completed target.

## Resume

Rerun the same config. The target `games` counts games in that entrant's
database. Raise it by an even number to continue. Pending games keep their
original opponent, map, seat and seed. The following selection includes any
players added in the meantime. One extension can run at a time per leaderboard,
with up to two games running concurrently. Use a separate `leaderboard_dir`
to start another independent comparison.
