#!/usr/bin/env python3
"""Run a resumable TextCraft Swiss-system tournament."""

import argparse
import logging
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv()

from textcraft.tournament.config import (  # noqa: E402
    DEFAULT_4P_MAP_POOL,
    DEFAULT_MAP_POOL,
    DEFAULT_MODEL_POOL,
    SwissTournamentConfig,
)
from textcraft.tournament.players import (  # noqa: E402
    load_players_file,
    players_from_model_list,
)
from textcraft.tournament.reporting import format_leaderboard  # noqa: E402
from textcraft.tournament.swiss_tournament import (  # noqa: E402
    expected_swiss_games,
    games_per_swiss_matchup,
    ordered_swiss_entrants,
    run_swiss_tournament,
    swiss_bye_points,
)
from textcraft.tournament.teams import load_teams_file  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a resumable TextCraft Swiss-system tournament"
    )
    parser.add_argument(
        "--name",
        default="swiss",
        help=(
            "Stable tournament name within --db. Re-running a compatible name "
            "resumes it; increasing --rounds extends it."
        ),
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=None,
        help=(
            "Ordered entrant pool (LiteLLM ids or scripted bots: "
            "random, economy, defensive, rush)"
        ),
    )
    parser.add_argument(
        "--players-file",
        default=None,
        metavar="PATH",
        help="Ordered JSON/YAML player definitions (alternative to --models)",
    )
    parser.add_argument(
        "--teams-file",
        default=None,
        metavar="PATH",
        help=(
            "Ordered JSON/YAML 2v2 teams "
            "(mutually exclusive with --players-file / --models)"
        ),
    )
    parser.add_argument(
        "--rounds",
        type=int,
        required=True,
        help=(
            "Exact round target. It may increase when resuming the same name, "
            "but may never decrease."
        ),
    )
    parser.add_argument(
        "--pairing-window",
        type=int,
        default=5,
        help=(
            "Nearest leaderboard positions checked before rematches become "
            "acceptable (default: 5)"
        ),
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
        help="Repetitions per map per matchup for each side slot (default: 1)",
    )
    parser.add_argument("--max-ticks", type=int, default=500)
    parser.add_argument("--tick-timeout", type=float, default=30.0)
    parser.add_argument("--history-window", type=int, default=1)
    parser.add_argument("--order-history-window", type=int, default=0)
    parser.add_argument("--max-retries", type=int, default=1)
    parser.add_argument("--retry-initial-seconds", type=float, default=4.0)
    parser.add_argument("--retry-max-time", type=float, default=64.0)
    parser.add_argument("--max-turn-time", type=float, default=300.0)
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
        help="Disable scratchpad unless a players-file entry overrides it",
    )
    parser.add_argument(
        "--no-memory",
        action="store_true",
        help="Disable MEMORY unless a players-file entry overrides it",
    )
    parser.add_argument(
        "--swap-sides",
        action="store_true",
        help="Play every matchup with both entrant side assignments",
    )
    parser.add_argument("--anonymous", action=argparse.BooleanOptionalAction, default=True,
                        help="Hide opponent model names in LLM prompts; --no-anonymous shows them")
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--no-temperature", action="store_true")
    parser.add_argument(
        "--prompt-cache-mode",
        choices=["off", "auto", "force"],
        default="auto",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=2,
        help="Maximum concurrent games inside each matchup (default: 2)",
    )
    parser.add_argument(
        "--parallel-matchups",
        "--parallel-matches",
        action="store_true",
        dest="parallel_matchups",
        help=(
            "Run same-round matchups simultaneously; each matchup retains "
            "--concurrency workers (default: off)"
        ),
    )
    parser.add_argument(
        "--shuffle-players",
        "--shuffle",
        action="store_true",
        dest="shuffle_players",
        help="Shuffle the initial order reproducibly with --seed",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Refuse an existing tournament name instead of resuming it",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--db", default="data/swiss_tournaments.db")
    parser.add_argument("--report-dir", default="data/reports")
    parser.add_argument("--no-tick-log", action="store_true")
    parser.add_argument("--replay-dir", default="data/swiss_replays")
    parser.add_argument("--log-dir", default=None)
    parser.add_argument("--no-replays", action="store_true")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
    )
    sources = sum(
        bool(source)
        for source in (args.players_file, args.models, args.teams_file)
    )
    if sources > 1:
        print(
            "Use only one of --teams-file, --players-file, or --models.",
            file=sys.stderr,
        )
        sys.exit(1)

    teams = None
    players = None
    if args.teams_file:
        teams = load_teams_file(args.teams_file)
        models = [team.id for team in teams]
        map_pool = args.maps or list(DEFAULT_4P_MAP_POOL)
    elif args.players_file:
        players = load_players_file(args.players_file)
        models = [player.id for player in players]
        map_pool = args.maps or list(DEFAULT_MAP_POOL)
    else:
        models = args.models or list(DEFAULT_MODEL_POOL)
        players = players_from_model_list(models)
        map_pool = args.maps or list(DEFAULT_MAP_POOL)

    config = SwissTournamentConfig(
        name=args.name,
        models=models,
        players=players,
        teams=teams,
        rounds=args.rounds,
        pairing_window=args.pairing_window,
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
        parallel_matchups=args.parallel_matchups,
        shuffle_players=args.shuffle_players,
        resume_interrupted=not args.no_resume,
        db_path=args.db,
        report_dir=args.report_dir,
        store_tick_log=not args.no_tick_log,
        replay_dir=args.replay_dir,
        log_dir=args.log_dir,
        store_replays=not args.no_replays,
        skip_existing_games=False,
    )

    initial_order = ordered_swiss_entrants(config)
    matchups_per_round = len(initial_order) // 2
    mode = "2v2 teams" if teams else "1v1"
    print(f"Swiss tournament: {config.name} ({mode})")
    print("Initial order:")
    for index, entrant in enumerate(initial_order, start=1):
        print(f"  {index}. {entrant}")
    print(f"Rounds: {config.rounds}")
    print(f"Pairing window: {config.pairing_window}")
    print(f"Shuffled: {config.shuffle_players}")
    print(f"Maps: {', '.join(config.map_pool)}")
    print(f"Games per map (per side slot): {config.games_per_map}")
    print(f"Games per matchup: {games_per_swiss_matchup(config)}")
    print(f"Matchups per round: {matchups_per_round}")
    if len(initial_order) % 2:
        print(f"One bye per round: +{swiss_bye_points(config):.1f} points (G/2)")
    print(f"Exact scheduled games through target: {expected_swiss_games(config)}")
    print(f"Concurrent games per matchup: {config.concurrency}")
    print(f"Parallel matchups within a round: {config.parallel_matchups}")
    print(f"Resume/extend this name: {config.resume_interrupted}")
    print()

    def progress(done, total, result, round_number, match_number) -> None:
        label = (
            f"{result.team1_id} vs {result.team2_id}"
            if result.team1_id
            else f"{result.model_player1} vs {result.model_player2}"
        )
        print(
            f"[{done}/{total}] round {round_number}, match {match_number}: "
            f"{label} on {result.map_name} -> {result.result} "
            f"@ tick {result.final_tick}"
        )

    outcome = run_swiss_tournament(config, progress=progress)
    print()
    print("Final Swiss standings:")
    for standing in outcome.final_standings:
        print(
            f"  {standing['rank']}. {standing['player']}: "
            f"{standing['total_points']:.1f} points"
        )
    print(
        f"Run summary: {outcome.games_played}/{outcome.games_scheduled} games; "
        f"{outcome.games_run} run now, {outcome.games_reused} reused"
    )
    print(f"Reused existing tournament record: {outcome.resumed}")
    print(f"Run LLM cost: {outcome.run_cost_usd:.6f}")
    print()
    print(format_leaderboard(outcome.elo_table))
    print()
    print(f"Report: {outcome.report_path}")
    print(f"Database: {config.db_path} (tournament_name={config.name!r})")
    if config.store_replays:
        print(
            "Replays: "
            f"{config.replay_dir}/round_<NN>_<player_a>__vs__<player_b>/"
            "<map>/<noswap|swap>/rep_XX/"
        )


if __name__ == "__main__":
    main()
