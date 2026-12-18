"""Add one player to the cumulative leaderboard from a JSON configuration."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import quote

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pydantic import BaseModel, ConfigDict, Field

from textcraft.tournament.leaderboard_extension import prepare_extension, run_leaderboard_extension
from textcraft.tournament.players import PlayerConfig


class Entrant(PlayerConfig):
    model_config = ConfigDict(extra="forbid")


class MatchmakingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_db: str
    source_name: str
    leaderboard_dir: str
    new_player: Entrant
    games: int
    new_player_cost_per_game: float | None = None
    cost_per_game: dict[str, float] = Field(default_factory=dict)
    games_per_map_visit: int = 2
    max_games_per_opponent: int | None = None
    prior_sd: float = 400.0
    shortlist_tolerance: float = 0.10
    concurrency: int = 2
    seed: int | None = None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="Matchmaking JSON file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview without writing or making API calls (default)")
    mode.add_argument("--run", action="store_true", help="Play missing games. Provider charges may apply.")
    args = parser.parse_args()
    try:
        cfg = MatchmakingConfig.model_validate_json(args.config.read_text(encoding="utf-8"))
        if args.run:
            from dotenv import load_dotenv
            load_dotenv()
        root = Path(cfg.leaderboard_dir).resolve()
        player = cfg.new_player
        output = root / quote(player.id, safe="")
        if output.is_symlink() or output.resolve().parent != root:
            raise ValueError("the player ID must identify a subdirectory of leaderboard_dir")
        costs = dict(cfg.cost_per_game)
        if cfg.new_player_cost_per_game is not None:
            costs[player.id] = cfg.new_player_cost_per_game
        plan = prepare_extension(
            cfg.source_db, cfg.source_name, player, output, cost_per_game=costs,
            prior_sd=cfg.prior_sd, shortlist_tolerance=cfg.shortlist_tolerance,
            games_per_map_visit=cfg.games_per_map_visit, max_games_per_opponent=cfg.max_games_per_opponent,
            concurrency=cfg.concurrency, seed=cfg.seed,
        )

        def progress(done, total, result):
            print(f"[{done}/{total}] {result.model_player1} vs {result.model_player2} "
                  f"on {result.map_name} — {result.result}", flush=True)

        report = run_leaderboard_extension(plan, games=cfg.games, dry_run=not args.run, progress=progress)
    except (ValueError, OSError, sqlite3.DatabaseError) as exc:
        parser.error(str(exc))
    if args.run:
        print(f"{report['status']} — {report['total_games']} games across the leaderboard")
        print(plan.cumulative_dir / "leaderboard.txt")
    else:
        print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
