"""Resumable score-paired Swiss tournament orchestration."""

from __future__ import annotations

import logging
import random
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from textcraft.tournament.bradley_terry import BradleyTerryResult
from textcraft.tournament.config import SwissTournamentConfig
from textcraft.tournament.db import TournamentDB
from textcraft.tournament.elo import compute_elo_table
from textcraft.tournament.match import GameResult
from textcraft.tournament.reporting import game_llm_cost_usd, total_llm_cost_usd
from textcraft.tournament.resume import normalize_resume_max_tokens
from textcraft.tournament.runner import run_parallel
from textcraft.tournament.schedule import ScheduledGame
from textcraft.tournament.swiss_pairing import (
    compute_swiss_standings,
    previous_opponents,
    select_bye_and_pair,
    standings_as_dicts,
)
from textcraft.tournament.swiss_reporting import swiss_games, write_swiss_report
from textcraft.tournament.tournament import assign_replay_indices, run_scheduled_game

logger = logging.getLogger(__name__)

SwissProgress = Callable[[int, int, GameResult, int, int], None]
SwissGameRunner = Callable[
    [ScheduledGame, SwissTournamentConfig],
    tuple[ScheduledGame, GameResult],
]
PAIRING_ALGORITHM_VERSION = 1
SEED_STRIDE = 9973


@dataclass
class SwissScheduledGame:
    schedule_row_id: int
    game: ScheduledGame
    stored_result: GameResult | None = None


@dataclass
class SwissMatchup:
    pairing_id: int
    round_number: int
    match_number: int
    player_a: str
    player_b: str
    relaxation_level: int
    games: List[SwissScheduledGame]


@dataclass
class SwissMatchupResult:
    pairing_id: int
    round_number: int
    match_number: int
    player_a: str
    player_b: str
    wins_a: int
    wins_b: int
    draws: int
    points_a: float
    points_b: float
    relaxation_level: int
    game_results: List[GameResult] = field(default_factory=list, repr=False)


@dataclass
class SwissTournamentResult:
    tournament_name: str
    rounds_completed: int
    final_standings: List[Dict[str, Any]]
    games_scheduled: int
    games_played: int
    games_run: int
    games_reused: int
    resumed: bool
    report_path: Path
    elo_table: Any
    bradley_terry: BradleyTerryResult
    total_cost_usd: float = 0.0
    run_cost_usd: float = 0.0


def ordered_swiss_entrants(config: SwissTournamentConfig) -> List[str]:
    entrants = list(config.player_ids())
    if config.shuffle_players:
        random.Random(config.base_seed).shuffle(entrants)
    return entrants


def games_per_swiss_matchup(config: SwissTournamentConfig) -> int:
    side_slots = 2 if config.swap_sides else 1
    return len(config.map_pool) * config.games_per_map * side_slots


def swiss_bye_points(config: SwissTournamentConfig) -> float:
    """A bye receives the neutral expected score across one full matchup."""

    return games_per_swiss_matchup(config) / 2.0


def expected_swiss_games(config: SwissTournamentConfig) -> int:
    matchups_per_round = len(config.player_ids()) // 2
    return config.rounds * matchups_per_round * games_per_swiss_matchup(config)


_SWISS_OPERATIONAL_FIELDS = {
    "rounds",
    "concurrency",
    "parallel_matchups",
    "resume_interrupted",
    "db_path",
    "report_dir",
    "replay_dir",
    "log_dir",
    "store_replays",
    "store_tick_log",
    "max_tokens",
    "urge_action_max_tokens",
    "max_retries",
    "retry_initial_seconds",
    "retry_max_time",
    "tick_timeout",
    "max_turn_time",
}


def swiss_resume_signature(config: SwissTournamentConfig) -> Dict[str, Any]:
    """Stable identity for game/scoring/pairing settings; rounds may only grow."""

    signature = normalize_resume_max_tokens(
        config.model_dump(exclude=_SWISS_OPERATIONAL_FIELDS)
    )
    signature["pairing_algorithm_version"] = PAIRING_ALGORITHM_VERSION
    return signature


def _tournament_record_config(
    config: SwissTournamentConfig,
    initial_order: Sequence[str],
) -> Dict[str, Any]:
    record = config.model_dump()
    record["format"] = "swiss"
    record["initial_order"] = list(initial_order)
    record["requested_rounds"] = config.rounds
    signature = swiss_resume_signature(config)
    signature["initial_order"] = list(initial_order)
    record["resume_signature"] = signature
    return record


def _stored_swiss_resume_signature(record_config: Dict[str, Any]) -> Any:
    """Normalize a saved signature to the fields that identify a run."""

    stored = record_config.get("resume_signature")
    if not isinstance(stored, dict):
        return stored
    normalized = normalize_resume_max_tokens(stored)
    # Retry and turn timing are operational; older records included them in signatures.
    normalized.pop("max_retries", None)
    normalized.pop("retry_initial_seconds", None)
    normalized.pop("retry_max_time", None)
    normalized.pop("tick_timeout", None)
    normalized.pop("max_turn_time", None)
    return normalized


def _find_or_create_swiss_run(
    db: TournamentDB,
    config: SwissTournamentConfig,
    initial_order: Sequence[str],
) -> tuple[int, bool]:
    record_config = _tournament_record_config(config, initial_order)
    signature = record_config["resume_signature"]
    named = db.list_tournaments_by_name(config.name)
    if len(named) > 1:
        raise ValueError(
            f"tournament name {config.name!r} matches multiple records in "
            f"{str(db.path)!r}; choose a new unique name"
        )
    if not named:
        tournament_id = db.create_tournament(
            config.name,
            record_config,
            tournament_format="swiss",
            status="running",
        )
        return tournament_id, False

    tournament = named[0]
    if tournament["tournament_format"] != "swiss":
        raise ValueError(
            f"tournament name {config.name!r} belongs to "
            f"{tournament['tournament_format']!r}, not Swiss"
        )
    if tournament["status"] == "abandoned":
        raise ValueError(
            f"Swiss tournament name {config.name!r} was abandoned; choose a new name"
        )
    if tournament["status"] not in {"running", "complete"}:
        raise ValueError(
            f"Swiss tournament name {config.name!r} has unsupported status "
            f"{tournament['status']!r}"
        )
    if not config.resume_interrupted:
        raise ValueError(
            f"Swiss tournament name {config.name!r} already exists; choose a new "
            "name instead of --no-resume"
        )
    if _stored_swiss_resume_signature(tournament["config"]) != signature:
        raise ValueError(
            f"Swiss tournament name {config.name!r} has different game-affecting "
            "or pairing settings; use its original settings or choose a new name"
        )
    stored_rounds = int(
        tournament["config"].get(
            "requested_rounds",
            tournament["config"].get("rounds", 0),
        )
    )
    if config.rounds < stored_rounds:
        raise ValueError(
            f"Swiss tournament name {config.name!r} already requested {stored_rounds} "
            f"rounds; the round target cannot decrease to {config.rounds}"
        )
    tournament_id = int(tournament["id"])
    if config.rounds > stored_rounds or tournament["status"] == "running":
        db.update_tournament_config_and_status(
            tournament_id,
            record_config,
            status="running",
        )
    return tournament_id, True


def generate_swiss_matchup_schedule(
    player_a: str,
    player_b: str,
    config: SwissTournamentConfig,
    *,
    round_number: int,
    match_number: int,
) -> List[ScheduledGame]:
    """Generate distinct, position-derived seeds for one persisted matchup."""

    if round_number < 1 or match_number < 1:
        raise ValueError("round_number and match_number must be positive")
    matchups_per_round = len(config.player_ids()) // 2
    if match_number > matchups_per_round:
        raise ValueError("match_number exceeds the Swiss round capacity")
    games_per_matchup = games_per_swiss_matchup(config)
    matchup_index = (round_number - 1) * matchups_per_round + (match_number - 1)
    start_index = matchup_index * games_per_matchup
    schedule: List[ScheduledGame] = []
    local_index = 0
    for map_name in config.map_pool:
        for _rep in range(config.games_per_map):
            side_assignments = [False, True] if config.swap_sides else [False]
            for swapped in side_assignments:
                global_index = start_index + local_index
                schedule.append(
                    ScheduledGame(
                        model_a=player_a,
                        model_b=player_b,
                        map_name=map_name,
                        seed=config.base_seed + global_index * SEED_STRIDE,
                        swapped=swapped,
                        game_index=global_index,
                        replay_round_number=round_number,
                    )
                )
                local_index += 1
    return schedule


def _stored_game_result(
    game: Mapping[str, Any],
    *,
    team_mode: bool,
) -> GameResult:
    player1 = str(game["model_player1"])
    player2 = str(game["model_player2"])
    return GameResult(
        map_name=str(game["map_name"]),
        seed=int(game["seed"]),
        model_player1=player1,
        model_player2=player2,
        winner=game.get("winner"),
        result=str(game["result"]),
        final_tick=int(game["final_tick"]),
        draw=bool(game["draw"]),
        metrics=dict(game["metrics"]),
        tick_log=list(game.get("tick_log") or []),
        replay_json_path=game.get("replay_json_path"),
        replay_html_path=game.get("replay_html_path"),
        team1_id=player1 if team_mode else None,
        team2_id=player2 if team_mode else None,
    )


def _round_matchups(
    round_data: Mapping[str, Any],
    config: SwissTournamentConfig,
) -> List[SwissMatchup]:
    matchups: List[SwissMatchup] = []
    for pairing in round_data.get("pairings", []):
        scheduled = generate_swiss_matchup_schedule(
            str(pairing["player_a"]),
            str(pairing["player_b"]),
            config,
            round_number=int(round_data["round_number"]),
            match_number=int(pairing["match_number"]),
        )
        persisted_games = list(pairing.get("games", []))
        if len(scheduled) != len(persisted_games):
            raise ValueError(
                f"Swiss round {round_data['round_number']} match "
                f"{pairing['match_number']} has an invalid persisted game count"
            )
        games: List[SwissScheduledGame] = []
        for expected, persisted in zip(scheduled, persisted_games):
            stored_shape = (
                str(persisted["map_name"]),
                int(persisted["seed"]),
                bool(persisted["ordered_swapped"]),
                int(persisted["global_game_index"]),
            )
            expected_shape = (
                expected.map_name,
                expected.seed,
                expected.swapped,
                expected.game_index,
            )
            if stored_shape != expected_shape:
                raise ValueError(
                    f"Swiss round {round_data['round_number']} match "
                    f"{pairing['match_number']} has a corrupted persisted schedule"
                )
            result = (
                _stored_game_result(persisted, team_mode=config.is_team_mode())
                if persisted.get("game_id") is not None
                else None
            )
            games.append(
                SwissScheduledGame(
                    schedule_row_id=int(persisted["id"]),
                    game=expected,
                    stored_result=result,
                )
            )
        matchups.append(
            SwissMatchup(
                pairing_id=int(pairing["id"]),
                round_number=int(round_data["round_number"]),
                match_number=int(pairing["match_number"]),
                player_a=str(pairing["player_a"]),
                player_b=str(pairing["player_b"]),
                relaxation_level=int(pairing["relaxation_level"]),
                games=games,
            )
        )
    return matchups


def summarize_swiss_matchup(
    matchup: SwissMatchup,
    results: Sequence[GameResult],
) -> SwissMatchupResult:
    wins_a = 0
    wins_b = 0
    draws = 0
    for result in results:
        if result.result == "draw":
            draws += 1
            continue
        if result.result == "p1_win":
            winner = result.model_player1
        elif result.result == "p2_win":
            winner = result.model_player2
        else:
            raise ValueError(f"unsupported Swiss game result {result.result!r}")
        if winner == matchup.player_a:
            wins_a += 1
        elif winner == matchup.player_b:
            wins_b += 1
        else:
            raise ValueError(
                f"game winner {winner!r} is not in Swiss matchup "
                f"{matchup.player_a!r} vs {matchup.player_b!r}"
            )
    return SwissMatchupResult(
        pairing_id=matchup.pairing_id,
        round_number=matchup.round_number,
        match_number=matchup.match_number,
        player_a=matchup.player_a,
        player_b=matchup.player_b,
        wins_a=wins_a,
        wins_b=wins_b,
        draws=draws,
        points_a=wins_a + draws * 0.5,
        points_b=wins_b + draws * 0.5,
        relaxation_level=matchup.relaxation_level,
        game_results=list(results),
    )


def _play_matchup(
    matchup: SwissMatchup,
    config: SwissTournamentConfig,
    game_runner: SwissGameRunner,
    on_game_complete: Callable[
        [SwissMatchup, int, SwissScheduledGame, GameResult], None
    ],
) -> SwissMatchupResult:
    missing = [game for game in matchup.games if game.stored_result is None]

    def run_one(game: SwissScheduledGame) -> tuple[SwissScheduledGame, GameResult]:
        _scheduled, result = game_runner(game.game, config)
        return game, result

    def on_done(
        _missing_index: int,
        played: tuple[SwissScheduledGame, GameResult],
    ) -> None:
        game, result = played
        local_index = matchup.games.index(game)
        on_game_complete(matchup, local_index, game, result)

    newly_played = run_parallel(
        missing,
        run_one,
        max_workers=config.concurrency,
        on_complete=on_done,
    )
    new_results = {game.schedule_row_id: result for game, result in newly_played}
    ordered_results: List[GameResult] = []
    for game in matchup.games:
        if game.stored_result is not None:
            ordered_results.append(game.stored_result)
        elif game.schedule_row_id in new_results:
            ordered_results.append(new_results[game.schedule_row_id])
        else:
            raise RuntimeError(
                f"Swiss scheduled game {game.schedule_row_id} has no result"
            )
    return summarize_swiss_matchup(matchup, ordered_results)


def _play_round_matchups(
    matchups: List[SwissMatchup],
    config: SwissTournamentConfig,
    play_one: Callable[[SwissMatchup], SwissMatchupResult],
) -> List[SwissMatchupResult]:
    """Use one outer worker per matchup only when explicitly enabled."""

    if config.parallel_matchups and len(matchups) > 1:
        return run_parallel(matchups, play_one, max_workers=len(matchups))
    return [play_one(matchup) for matchup in matchups]


def _persist_new_round(
    db: TournamentDB,
    tournament_id: int,
    config: SwissTournamentConfig,
    initial_order: Sequence[str],
    completed_rounds: Sequence[Mapping[str, Any]],
    round_number: int,
) -> None:
    standings = compute_swiss_standings(initial_order, completed_rounds)
    bye, pairs, _round_relaxation = select_bye_and_pair(
        standings,
        previous_opponents(completed_rounds),
        window=config.pairing_window,
        games_per_matchup=games_per_swiss_matchup(config),
        swap_sides=config.swap_sides,
    )
    pairing_records = []
    for match_number, pair in enumerate(pairs, start=1):
        schedule = generate_swiss_matchup_schedule(
            pair.player_a,
            pair.player_b,
            config,
            round_number=round_number,
            match_number=match_number,
        )
        pairing_records.append(
            {
                "match_number": match_number,
                "player_a": pair.player_a,
                "player_b": pair.player_b,
                "relaxation_level": pair.relaxation_level,
                "games": [
                    {
                        "local_game_index": local_index,
                        "global_game_index": game.game_index,
                        "map_name": game.map_name,
                        "seed": game.seed,
                        "ordered_swapped": game.swapped,
                    }
                    for local_index, game in enumerate(schedule)
                ],
            }
        )
    db.create_swiss_round(
        tournament_id,
        round_number,
        standings_as_dicts(standings),
        bye_player=bye,
        bye_points=swiss_bye_points(config) if bye is not None else 0.0,
        pairings=pairing_records,
    )


def _validate_round_chain(
    rounds: Sequence[Mapping[str, Any]],
    target_rounds: int,
) -> None:
    for index, round_data in enumerate(rounds, start=1):
        if int(round_data["round_number"]) != index:
            raise ValueError("persisted Swiss rounds are not contiguous from round 1")
        if index < len(rounds) and round_data["status"] != "complete":
            raise ValueError(
                "only the final persisted Swiss round may be incomplete"
            )
        if round_data["status"] == "complete" and round_data["standings_after"] is None:
            raise ValueError(f"completed Swiss round {index} lacks final standings")
    if len(rounds) > target_rounds:
        raise ValueError(
            f"database contains {len(rounds)} Swiss rounds, exceeding requested "
            f"target {target_rounds}"
        )


def run_swiss_tournament(
    config: SwissTournamentConfig,
    *,
    progress: Optional[SwissProgress] = None,
) -> SwissTournamentResult:
    """Run/resume exact Swiss rounds with a hard barrier between rounds."""

    initial_order = ordered_swiss_entrants(config)
    total_games = expected_swiss_games(config)
    game_runner: SwissGameRunner = run_scheduled_game
    db = TournamentDB(config.db_path)
    try:
        tournament_id, resumed = _find_or_create_swiss_run(
            db,
            config,
            initial_order,
        )
        persisted_rounds = db.list_swiss_rounds(tournament_id)
        _validate_round_chain(persisted_rounds, config.rounds)
        games_reused = sum(
            1
            for round_data in persisted_rounds
            for pairing in round_data["pairings"]
            for game in pairing["games"]
            if game.get("game_id") is not None
        )
        games_completed = games_reused
        run_cost_usd = 0.0
        persistence_lock = threading.Lock()

        def on_game_complete(
            matchup: SwissMatchup,
            local_index: int,
            scheduled: SwissScheduledGame,
            result: GameResult,
        ) -> None:
            nonlocal games_completed, run_cost_usd
            game = scheduled.game
            with persistence_lock:
                db.insert_swiss_game(
                    scheduled.schedule_row_id,
                    tournament_id,
                    result,
                    slot_model_a=game.model_a,
                    slot_model_b=game.model_b,
                    swapped=game.canonical_swapped,
                    store_tick_log=config.store_tick_log,
                )
                run_cost_usd += game_llm_cost_usd(result.metrics)
                games_completed += 1
                completed = games_completed
            if progress:
                progress(
                    completed,
                    total_games,
                    result,
                    matchup.round_number,
                    matchup.match_number,
                )
            logger.info(
                "Swiss round %d match %d game %d/%d: %s vs %s on %s "
                "(swapped=%s, seed=%d) -> %s (tick %d)",
                matchup.round_number,
                matchup.match_number,
                local_index + 1,
                len(matchup.games),
                game.model_a,
                game.model_b,
                game.map_name,
                game.swapped,
                game.seed,
                result.result,
                result.final_tick,
            )

        for round_number in range(1, config.rounds + 1):
            persisted_rounds = db.list_swiss_rounds(tournament_id)
            _validate_round_chain(persisted_rounds, config.rounds)
            if len(persisted_rounds) < round_number:
                completed_rounds = [
                    round_data
                    for round_data in persisted_rounds
                    if round_data["status"] == "complete"
                ]
                _persist_new_round(
                    db,
                    tournament_id,
                    config,
                    initial_order,
                    completed_rounds,
                    round_number,
                )
                persisted_rounds = db.list_swiss_rounds(tournament_id)

            round_data = persisted_rounds[round_number - 1]
            matchups = _round_matchups(round_data, config)
            if round_data["status"] == "complete":
                continue

            db.mark_swiss_round_running(tournament_id, round_number)
            missing_schedules = [
                scheduled.game
                for matchup in matchups
                for scheduled in matchup.games
                if scheduled.stored_result is None
            ]
            if missing_schedules and (config.store_replays or config.log_dir):
                assign_replay_indices(missing_schedules, db)

            def play_one(matchup: SwissMatchup) -> SwissMatchupResult:
                return _play_matchup(
                    matchup,
                    config,
                    game_runner,
                    on_game_complete,
                )

            matchup_results = _play_round_matchups(matchups, config, play_one)
            for result in matchup_results:
                db.mark_swiss_pairing_complete(
                    result.pairing_id,
                    wins_a=result.wins_a,
                    wins_b=result.wins_b,
                    draws=result.draws,
                    points_a=result.points_a,
                    points_b=result.points_b,
                )

            rounds_with_results = db.list_swiss_rounds(tournament_id)
            standings_after = standings_as_dicts(
                compute_swiss_standings(
                    initial_order,
                    rounds_with_results[:round_number],
                )
            )
            db.mark_swiss_round_complete(
                tournament_id,
                round_number,
                standings_after,
            )

        completed_rounds = db.list_swiss_rounds(tournament_id)
        _validate_round_chain(completed_rounds, config.rounds)
        if len(completed_rounds) != config.rounds or any(
            round_data["status"] != "complete" for round_data in completed_rounds
        ):
            raise RuntimeError("Swiss tournament did not complete every requested round")
        games = swiss_games(completed_rounds)
        if len(games) != total_games:
            raise RuntimeError(
                f"Swiss tournament has {len(games)} stored games after completion, "
                f"expected {total_games}"
            )
        elo_table = compute_elo_table(
            [
                {
                    "model_player1": game["model_player1"],
                    "model_player2": game["model_player2"],
                    "result": game["result"],
                }
                for game in games
            ]
        )
        games_run = games_completed - games_reused
        report_path, bradley_terry = write_swiss_report(
            Path(config.report_dir),
            config.name,
            initial_order,
            completed_rounds,
            elo_table,
            games_per_matchup=games_per_swiss_matchup(config),
            games_reused=games_reused,
            games_run=games_run,
            resumed=resumed,
        )
        db.mark_tournament_complete(tournament_id)
        final_standings = list(completed_rounds[-1]["standings_after"])
        return SwissTournamentResult(
            tournament_name=config.name,
            rounds_completed=config.rounds,
            final_standings=final_standings,
            games_scheduled=total_games,
            games_played=len(games),
            games_run=games_run,
            games_reused=games_reused,
            resumed=resumed,
            report_path=report_path,
            elo_table=elo_table,
            bradley_terry=bradley_terry,
            total_cost_usd=total_llm_cost_usd(games),
            run_cost_usd=run_cost_usd,
        )
    finally:
        db.close()
