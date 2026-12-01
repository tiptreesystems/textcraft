"""Tournament orchestration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from textcraft.tournament.config import TournamentConfig
from textcraft.tournament.db import TournamentDB
from textcraft.tournament.elo import compute_elo_table
from textcraft.tournament.match import GameResult, run_match, run_team_match
from textcraft.tournament.pairs import canonical_pair
from textcraft.tournament.reporting import game_llm_cost_usd, total_llm_cost_usd, write_report
from textcraft.tournament.runner import run_parallel
from textcraft.tournament.replay import game_replay_dir
from textcraft.tournament.resume import filter_schedule
from textcraft.tournament.schedule import (
    ScheduledGame,
    generate_schedule,
    scheduled_to_match_config,
    scheduled_team_to_match_config,
)

logger = logging.getLogger(__name__)


@dataclass
class TournamentResult:
    tournament_id: int
    games_scheduled: int
    games_played: int
    games_skipped: int
    report_path: Path
    elo_table: Any
    total_cost_usd: float = 0.0
    run_cost_usd: float = 0.0


def assign_replay_indices(
    schedule: List[ScheduledGame],
    db: TournamentDB,
) -> None:
    """Reserve rep_XX folders on the main thread (safe with parallel game runs)."""
    next_index: Dict[tuple[str, str, str, bool], int] = {}
    for game in schedule:
        slot_a, slot_b = canonical_pair(game.model_a, game.model_b)
        key = (slot_a, slot_b, game.map_name, game.canonical_swapped)
        if key not in next_index:
            next_index[key] = db.count_games_for_slot(
                slot_a, slot_b, game.map_name, game.canonical_swapped
            )
        game.replay_rep_index = next_index[key]
        next_index[key] += 1


def run_scheduled_game(
    game: ScheduledGame,
    config: TournamentConfig,
) -> tuple[ScheduledGame, GameResult]:
    replay_dir = None
    llm_log_dir = None
    if game.replay_rep_index is not None:
        ordered_round_game = game.replay_round_number is not None
        replay_swapped = game.swapped if ordered_round_game else game.canonical_swapped
        if config.store_replays:
            replay_dir = str(
                game_replay_dir(
                    config.replay_dir,
                    game.model_a,
                    game.model_b,
                    game.map_name,
                    replay_swapped,
                    game.replay_rep_index,
                    round_number=game.replay_round_number,
                    preserve_pair_order=ordered_round_game,
                )
            )
        if config.log_dir:
            llm_log_dir = str(
                game_replay_dir(
                    config.log_dir,
                    game.model_a,
                    game.model_b,
                    game.map_name,
                    replay_swapped,
                    game.replay_rep_index,
                    round_number=game.replay_round_number,
                    preserve_pair_order=ordered_round_game,
                )
            )

    if config.is_team_mode():
        match_cfg, _left, _right, seats = scheduled_team_to_match_config(
            game, config, save_replay_dir=replay_dir, log_dir=llm_log_dir
        )
        # Left/right seating already accounts for swap in scheduled_team_to_match_config.
        if game.swapped:
            left_id, right_id = game.model_b, game.model_a
        else:
            left_id, right_id = game.model_a, game.model_b
        result = run_team_match(
            left_id,
            right_id,
            match_cfg,
            seats,
            shared_ally_observations=match_cfg.shared_ally_observations,
        )
        return game, result

    match_cfg, player_p1, player_p2 = scheduled_to_match_config(
        game, config, save_replay_dir=replay_dir, log_dir=llm_log_dir
    )
    result = run_match(
        player_p1.player_id,
        player_p2.player_id,
        match_cfg,
        player_p1=player_p1,
        player_p2=player_p2,
    )
    return game, result


def run_tournament(
    config: TournamentConfig,
    *,
    progress: Optional[Callable[[int, int, GameResult], None]] = None,
) -> TournamentResult:
    """
    Run a full tournament: schedule games, execute in parallel, persist, report ELO.
    """
    full_schedule = generate_schedule(config)
    db = TournamentDB(config.db_path)
    tournament_id = db.create_tournament(config.name, config.model_dump())

    schedule, games_skipped = filter_schedule(full_schedule, db, config)
    if schedule and (config.store_replays or config.log_dir):
        assign_replay_indices(schedule, db)

    run_cost_usd = 0.0

    def run_one(game: ScheduledGame) -> tuple[ScheduledGame, GameResult]:
        return run_scheduled_game(game, config)

    def on_done(index: int, pair: tuple[ScheduledGame, GameResult]) -> None:
        nonlocal run_cost_usd
        game, result = pair
        run_cost_usd += game_llm_cost_usd(result.metrics)
        db.insert_game(
            tournament_id,
            result,
            slot_model_a=game.model_a,
            slot_model_b=game.model_b,
            swapped=game.canonical_swapped,
            store_tick_log=config.store_tick_log,
        )
        if progress:
            progress(index + 1, len(schedule), result)
        logger.info(
            "Game %d/%d: %s vs %s on %s (swapped=%s) -> %s (tick %d)",
            index + 1,
            max(len(schedule), 1),
            game.model_a,
            game.model_b,
            game.map_name,
            game.swapped,
            result.result,
            result.final_tick,
        )

    if schedule:
        run_parallel(
            schedule,
            run_one,
            max_workers=config.concurrency,
            on_complete=on_done,
        )
    else:
        logger.info("All scheduled games already in database — nothing to run.")

    games_db = db.list_games_for_models(config.player_ids())
    total_cost = total_llm_cost_usd(games_db)
    elo = compute_elo_table(db.games_for_elo_models(config.player_ids()))
    report_path = write_report(
        Path(config.report_dir),
        tournament_id,
        config.name,
        elo,
        games_db,
    )
    db.close()

    return TournamentResult(
        tournament_id=tournament_id,
        games_scheduled=len(full_schedule),
        games_played=len(schedule),
        games_skipped=games_skipped,
        report_path=report_path,
        elo_table=elo,
        total_cost_usd=total_cost,
        run_cost_usd=run_cost_usd,
    )
