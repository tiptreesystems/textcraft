"""Tournament orchestration, ELO ratings, and results storage."""

from textcraft.tournament.config import (
    MatchConfig,
    SwissTournamentConfig,
    TournamentConfig,
)
from textcraft.tournament.elo import EloTable, compute_elo_table
from textcraft.tournament.match import GameResult, run_match
from textcraft.tournament.swiss_tournament import run_swiss_tournament
from textcraft.tournament.tournament import run_tournament

__all__ = [
    "MatchConfig",
    "SwissTournamentConfig",
    "TournamentConfig",
    "GameResult",
    "run_match",
    "run_tournament",
    "run_swiss_tournament",
    "EloTable",
    "compute_elo_table",
]
