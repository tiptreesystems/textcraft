"""Tournament resume helpers."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, List, Tuple

from textcraft.tournament.config import TournamentConfig
from textcraft.tournament.db import TournamentDB
from textcraft.tournament.schedule import ScheduledGame


def normalize_resume_max_tokens(signature: dict[str, Any]) -> dict[str, Any]:
    """Remove operational output-limit settings from a resume signature."""

    normalized = deepcopy(signature)
    normalized.pop("max_tokens", None)
    normalized.pop("output_token_limit_param", None)
    normalized.pop("urge_action_max_tokens", None)

    players = normalized.get("players")
    if isinstance(players, list):
        for player in players:
            if isinstance(player, dict):
                player.pop("max_tokens", None)
                player.pop("output_token_limit_param", None)
                player.pop("urge_action_max_tokens", None)

    teams = normalized.get("teams")
    if isinstance(teams, list):
        for team in teams:
            if not isinstance(team, dict):
                continue
            team_players = team.get("players")
            if isinstance(team_players, list):
                for player in team_players:
                    if isinstance(player, dict):
                        player.pop("max_tokens", None)
                        player.pop("output_token_limit_param", None)
                        player.pop("urge_action_max_tokens", None)

    return normalized


def filter_schedule(
    schedule: List[ScheduledGame],
    db: TournamentDB,
    config: TournamentConfig,
) -> Tuple[List[ScheduledGame], int]:
    """
    Keep only scheduled games needed to reach games_per_map per (pair, map, swapped) slot.

    Counts are across the entire database file (all prior tournament runs). If a slot
    already has some games, only the remaining repetitions are played — e.g. after
    games_per_map=1, re-running with games_per_map=2 schedules one new noswap and one
    new swap game per map (when swap_sides is on), not a full second batch.
    Existing games satisfy the earliest entries in each regenerated slot so added
    repetitions retain the later schedule entries and seeds.
    """
    if not config.skip_existing_games:
        return schedule, 0

    to_run: List[ScheduledGame] = []
    skipped = 0
    already_satisfied: dict[tuple[str, str, str, bool], int] = {}

    for game in schedule:
        key = (game.model_a, game.model_b, game.map_name, game.swapped)
        if key not in already_satisfied:
            existing = db.count_games_for_slot(
                game.model_a,
                game.model_b,
                game.map_name,
                game.swapped,
            )
            already_satisfied[key] = min(existing, config.games_per_map)

        if already_satisfied[key] > 0:
            already_satisfied[key] -= 1
            skipped += 1
            continue

        to_run.append(game)

    return to_run, skipped
