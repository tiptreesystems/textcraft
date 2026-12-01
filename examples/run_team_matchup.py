#!/usr/bin/env python3
"""Manage one named, resumable 2v2 matchup from two ordered team files."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from textcraft.tournament.config import DEFAULT_4P_MAP_POOL
from textcraft.tournament.team_matchup import (
    TeamMatchupConfig, generate_team_matchup_schedule, load_team_file,
    resolve_team_game, run_team_matchup, validate_team_maps,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True, help="Stable resume key within --db")
    parser.add_argument("--team1-file", required=True, help="JSON team object, players ordered top then bottom")
    parser.add_argument("--team2-file", required=True, help="JSON team object, players ordered top then bottom")
    parser.add_argument("--maps", nargs="+", default=list(DEFAULT_4P_MAP_POOL))
    parser.add_argument("--games-per-map", type=int, default=1, help="Repetitions for EACH map/side/player-order combination")
    parser.add_argument("--swap-sides", action="store_true", help="Include both left/right assignments (factor 2)")
    parser.add_argument("--swap-team-players", action="store_true", help="Independently reverse each team's top/bottom order (factor 4)")
    vision = parser.add_mutually_exclusive_group()
    vision.add_argument("--private-observations", dest="shared_observations", action="store_false", default=None)
    vision.add_argument("--shared-observations", dest="shared_observations", action="store_true")
    parser.add_argument("--max-ticks", type=int, default=250)
    parser.add_argument("--tick-timeout", type=float, default=300.0)
    parser.add_argument("--max-turn-time", type=float, default=600.0)
    parser.add_argument("--max-retries", type=int, default=5)
    parser.add_argument("--retry-initial-seconds", type=float, default=4.0)
    parser.add_argument("--retry-max-time", type=float, default=64.0)
    parser.add_argument("--max-tokens", type=int, default=10240)
    parser.add_argument("--urge-action-max-tokens", type=int, default=4096)
    parser.add_argument("--history-window", type=int, default=1)
    parser.add_argument("--order-history-window", type=int, default=0)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--no-temperature", action="store_true")
    parser.add_argument("--prompt-cache-mode", choices=["off", "auto", "force"], default="auto")
    parser.add_argument("--no-scratchpad", action="store_true", help="Default only; explicit player settings still win")
    parser.add_argument("--no-memory", action="store_true")
    parser.add_argument("--anonymous", action=argparse.BooleanOptionalAction, default=True,
                        help="Hide opponent model names in LLM prompts; --no-anonymous shows them")
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--seed", type=int, default=315)
    parser.add_argument("--db", default="data/team_matchup.db")
    parser.add_argument("--report-dir", default="data/reports")
    parser.add_argument("--replay-dir", default="data/replays")
    parser.add_argument("--log-dir", default=None)
    parser.add_argument("--no-replays", action="store_true")
    parser.add_argument("--no-tick-log", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print schedule only; no DB writes or API calls")
    return parser


def config_from_args(args) -> TeamMatchupConfig:
    teams = [load_team_file(args.team1_file), load_team_file(args.team2_file)]
    if args.shared_observations is not None:
        for team in teams:
            team.shared_ally_observations = args.shared_observations
    return TeamMatchupConfig(
        name=args.name, teams=teams, map_pool=args.maps,
        games_per_map=args.games_per_map, swap_sides=args.swap_sides,
        swap_team_players=args.swap_team_players, max_ticks=args.max_ticks,
        tick_timeout=args.tick_timeout, max_turn_time=args.max_turn_time,
        max_retries=args.max_retries, retry_initial_seconds=args.retry_initial_seconds,
        retry_max_time=args.retry_max_time, max_tokens=args.max_tokens,
        urge_action_max_tokens=args.urge_action_max_tokens,
        history_window=args.history_window, order_history_window=args.order_history_window,
        temperature=None if args.no_temperature else args.temperature,
        prompt_cache_mode=args.prompt_cache_mode,
        enable_scratchpad=not args.no_scratchpad, enable_memory=not args.no_memory,
        anonymous=args.anonymous, concurrency=args.concurrency, base_seed=args.seed,
        db_path=args.db, report_dir=args.report_dir, replay_dir=args.replay_dir,
        log_dir=args.log_dir, store_replays=not args.no_replays,
        store_tick_log=not args.no_tick_log,
    )


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        config = config_from_args(args)
        validate_team_maps(config)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    schedule = generate_team_matchup_schedule(config)
    print(f"2v2 matchup: {config.name}", flush=True)
    print(f"Team 1 (initially left): {config.teams[0].id}")
    print(f"Team 2 (initially right): {config.teams[1].id}")
    print(f"Scheduled games: {len(schedule)}; concurrency: {config.concurrency}")
    if args.dry_run:
        print("DRY RUN: no database writes, games, or API calls.")
        for slot in schedule:
            _match, _left, _right, seats = resolve_team_game(slot, config)
            print(f"{slot.relative_dir()} seed={slot.seed}: " + " | ".join(
                f"P{pid}={player.player_id}" for pid, player in seats.items()
            ))
        return

    from dotenv import load_dotenv

    load_dotenv()
    completed = 0

    def progress(slot, result):
        nonlocal completed
        completed += 1
        print(f"New game {completed}: {slot.relative_dir()} -> {result.result} (left-team perspective), tick {result.final_tick}", flush=True)

    try:
        report = run_team_matchup(config, progress=progress)
    except ValueError as exc:
        parser.error(str(exc))
    wld = report["team1_wld"]
    print(f"Complete: {report['games_reused']} reused, {report['games_played']} new games.")
    print(f"Team 1 W-L-D: {wld['wins']}-{wld['losses']}-{wld['draws']}")
    print(f"Reports: {config.report_dir}/team_matchup_{config.name}.json / .txt")


if __name__ == "__main__":
    main()
