#!/usr/bin/env python3
"""Run a TextCraft tournament and write ELO ratings + reports."""

import argparse
import logging
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv()

from textcraft.tournament.config import (
    DEFAULT_4P_MAP_POOL,
    DEFAULT_MAP_POOL,
    DEFAULT_MODEL_POOL,
    TournamentConfig,
)
from textcraft.tournament.players import load_players_file, players_from_model_list
from textcraft.tournament.reporting import format_leaderboard
from textcraft.tournament.teams import load_teams_file
from textcraft.tournament.tournament import run_tournament


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a TextCraft model tournament")
    parser.add_argument("--name", default="round_robin", help="Tournament name")
    parser.add_argument(
        "--models",
        nargs="+",
        default=None,
        help="Model pool (LiteLLM ids or scripted bots: random, economy, defensive, rush)",
    )
    parser.add_argument(
        "--players-file",
        default=None,
        metavar="PATH",
        help="JSON/YAML file defining tournament players (alternative to --models)",
    )
    parser.add_argument(
        "--teams-file",
        default=None,
        metavar="PATH",
        help="JSON/YAML file defining 2v2 teams (mutually exclusive with --players-file / --models)",
    )
    parser.add_argument(
        "--maps",
        nargs="+",
        default=None,
        help=(
            f"Map pool (default 1v1: {', '.join(DEFAULT_MAP_POOL)}; "
            f"default 2v2 with --teams-file: {', '.join(DEFAULT_4P_MAP_POOL)})"
        ),
    )
    parser.add_argument(
        "--games-per-map",
        type=int,
        default=1,
        help="Repetitions per map per pair for each side slot (default: 1)",
    )
    parser.add_argument("--max-ticks", type=int, default=500)
    parser.add_argument("--tick-timeout", type=float, default=30.0)
    parser.add_argument("--history-window", type=int, default=1, help="Default LLM observation history window")
    parser.add_argument(
        "--order-history-window",
        type=int,
        default=0,
        help="Order recap length in ticks (default: 0; disabled)",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=1,
        help="Retries after first LLM attempt for timeout/provider/temperature/parse (default: 1)",
    )
    parser.add_argument(
        "--retry-initial-seconds",
        type=float,
        default=4.0,
        help="Initial lower bound for staged retry backoff (default: 4.0)",
    )
    parser.add_argument(
        "--retry-max-time",
        type=float,
        default=64.0,
        help="Max backoff wait seconds per retry attempt (default: 64)",
    )
    parser.add_argument(
        "--max-turn-time",
        type=float,
        default=300.0,
        help="Maximum elapsed seconds for one player turn (default: 300)",
    )
    parser.add_argument(
        "--urge-action-max-tokens",
        type=int,
        default=0,
        help=(
            "Extra output-token allowance for one capped-response action "
            "recovery per turn; 0 disables recovery (default: 0)"
        ),
    )
    parser.add_argument(
        "--no-scratchpad",
        action="store_true",
        help="Disable scratchpad for all players (unless overridden in players file)",
    )
    parser.add_argument(
        "--no-memory",
        action="store_true",
        help="Omit MEMORY section for all players (unless overridden in players file)",
    )
    parser.add_argument(
        "--swap-sides",
        action="store_true",
        help="Play each pair twice with P1/P2 positions swapped (default: off)",
    )
    parser.add_argument(
        "--anonymous",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Hide opponent model names in LLM Match info; --no-anonymous shows them",
    )
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument(
        "--no-temperature",
        action="store_true",
        help="Do not send temperature to LLM APIs",
    )
    parser.add_argument(
        "--prompt-cache-mode",
        choices=["off", "auto", "force"],
        default="auto",
        help="LiteLLM prompt caching via cache_control (default: auto)",
    )
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--db", default="data/tournaments.db")
    parser.add_argument("--report-dir", default="data/reports")
    parser.add_argument(
        "--no-tick-log",
        action="store_true",
        help="Do not store per-tick JSON in the database",
    )
    parser.add_argument(
        "--replay-dir",
        default="data/replays",
        help="Root directory for per-game replay.html / replay.json (default: data/replays)",
    )
    parser.add_argument(
        "--log-dir",
        default=None,
        help="Root directory for per-game LLM call JSON logs (default: same as replay-dir)",
    )
    parser.add_argument(
        "--no-replays",
        action="store_true",
        help="Skip HTML/JSON replay generation",
    )
    parser.add_argument(
        "--force-recompute",
        action="store_true",
        help="Run all scheduled games even if already present in the database",
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
    )

    sources = sum(
        bool(x) for x in (args.players_file, args.models, args.teams_file)
    )
    if sources > 1:
        print(
            "Use only one of --teams-file, --players-file, or --models.",
            file=sys.stderr,
        )
        sys.exit(1)

    teams = None
    players = None
    models: list[str]

    if args.teams_file:
        teams = load_teams_file(args.teams_file)
        models = [t.id for t in teams]
        map_pool = args.maps or list(DEFAULT_4P_MAP_POOL)
    elif args.players_file:
        players = load_players_file(args.players_file)
        models = [p.id for p in players]
        map_pool = args.maps or list(DEFAULT_MAP_POOL)
    else:
        models = args.models or list(DEFAULT_MODEL_POOL)
        players = players_from_model_list(models)
        map_pool = args.maps or list(DEFAULT_MAP_POOL)

    if len(models) < 2:
        print("Need at least 2 entrants.", file=sys.stderr)
        sys.exit(1)

    config = TournamentConfig(
        name=args.name,
        models=models,
        players=players,
        teams=teams,
        map_pool=map_pool,
        games_per_map=args.games_per_map,
        max_ticks=args.max_ticks,
        tick_timeout=args.tick_timeout,
        swap_sides=args.swap_sides,
        anonymous=args.anonymous,
        history_window=max(1, args.history_window),
        order_history_window=max(0, args.order_history_window),
        enable_scratchpad=not args.no_scratchpad,
        enable_memory=not args.no_memory,
        temperature=None if args.no_temperature else args.temperature,
        prompt_cache_mode=args.prompt_cache_mode,
        max_retries=max(0, args.max_retries),
        retry_initial_seconds=max(0.0, args.retry_initial_seconds),
        retry_max_time=max(0.0, args.retry_max_time),
        max_turn_time=max(0.0, args.max_turn_time),
        urge_action_max_tokens=max(0, args.urge_action_max_tokens),
        base_seed=args.seed,
        concurrency=args.concurrency,
        db_path=args.db,
        report_dir=args.report_dir,
        store_tick_log=not args.no_tick_log,
        replay_dir=args.replay_dir,
        log_dir=args.log_dir,
        store_replays=not args.no_replays,
        skip_existing_games=not args.force_recompute,
    )

    n_pairs = len(models) * (len(models) - 1) // 2
    games_per_pair = len(config.map_pool) * config.games_per_map
    if config.swap_sides:
        games_per_pair *= 2
    total = n_pairs * games_per_pair

    mode = "2v2 teams" if teams else "1v1"
    print(f"Tournament: {config.name} ({mode})")
    if teams:
        print("Teams:")
        for t in teams:
            share = "shared" if t.shared_ally_observations else "private"
            chat = "chat on" if t.enable_team_chat else "chat off"
            members = ", ".join(f"{p.id}={p.model}" for p in t.players)
            print(
                f"  - {t.id} [{share} vision, {chat}, "
                f"conv_window={t.conversation_history_window}]: {members}"
            )
    else:
        print("Players:")
        for p in players or []:
            extras = []
            if p.enable_scratchpad is not None:
                extras.append(f"scratchpad={p.enable_scratchpad}")
            if p.enable_memory is not None:
                extras.append(f"memory={p.enable_memory}")
            if p.anonymous is not None:
                extras.append(f"anonymous={p.anonymous}")
            if p.enable_team_chat is not None:
                extras.append(f"team_chat={p.enable_team_chat}")
            if p.conversation_history_window is not None:
                extras.append(f"conversation_window={p.conversation_history_window}")
            if p.history_window is not None:
                extras.append(f"history_window={p.history_window}")
            if p.order_history_window is not None:
                extras.append(f"order_history_window={p.order_history_window}")
            if p.max_retries is not None:
                extras.append(f"max_retries={p.max_retries}")
            if p.handicap:
                period = p.handicap_period if p.handicap_period is not None else 2
                extras.append(f"handicap period={period}")
            if p.skills is not None:
                extras.append("skills=yes")
            extra = f" ({', '.join(extras)})" if extras else ""
            print(f"  - {p.id}: {p.model}{extra}")
    print(f"Maps: {', '.join(config.map_pool)}")
    print(f"Games per map (per side slot): {config.games_per_map}")
    print(f"Scheduled games (full round-robin): {total}")
    print(f"Skip existing in DB: {config.skip_existing_games} ({config.db_path})")
    print(f"Concurrency: {config.concurrency}")
    print()

    def progress(done: int, total_g: int, result) -> None:
        label = (
            f"{result.team1_id} vs {result.team2_id}"
            if result.team1_id
            else f"{result.model_player1} vs {result.model_player2}"
        )
        print(
            f"[{done}/{total_g}] {label} "
            f"on {result.map_name} -> {result.result} @ tick {result.final_tick}"
        )

    outcome = run_tournament(config, progress=progress)

    print()
    print(
        f"Run summary: {outcome.games_played} played, "
        f"{outcome.games_skipped} skipped, "
        f"{outcome.games_scheduled} in full schedule"
    )
    if outcome.games_played:
        print(f"Run LLM cost: ${outcome.run_cost_usd:.6f}")
    print(f"Total LLM cost (all games in pool): ${outcome.total_cost_usd:.6f}")
    print()
    print(format_leaderboard(outcome.elo_table))
    print()
    print(f"Report: {outcome.report_path}")
    print(f"Database: {config.db_path} (tournament_id={outcome.tournament_id})")
    if config.store_replays:
        entrant = "team" if teams else "player"
        print(
            f"Replays: {config.replay_dir}/<{entrant}_a>__vs__<{entrant}_b>/<map>/<noswap|swap>/rep_XX/"
        )


if __name__ == "__main__":
    main()
