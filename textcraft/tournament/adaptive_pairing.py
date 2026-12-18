"""Rotate maps in fixed blocks and select opponents by information gain and cost."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import math
from typing import Collection, Mapping, Sequence

from textcraft.tournament.gaussian_bradley_terry import GaussianBTResult, joint_information_gain

DEFAULT_MAX_GAMES_PER_OPPONENT = 10  # Experiment 06: five maps, two seats each.


@dataclass(frozen=True)
class AdaptiveCandidate:
    opponent: str
    map_name: str
    information_gain: float
    estimated_pair_cost_usd: float
    prior_map_pairs: int
    shortlisted: bool
    prior_opponent_games: int

    def as_dict(self) -> dict:
        return asdict(self)


def validate_game_limits(games_per_map_visit: int, max_games_per_opponent: int) -> None:
    for name, value in (("games_per_map_visit", games_per_map_visit),
                        ("max_games_per_opponent", max_games_per_opponent)):
        if not isinstance(value, int) or value < 2 or value % 2:
            raise ValueError(f"{name} must be a positive even number of games")


def select_adaptive_pair(
    fit: GaussianBTResult, newcomer: str, maps: Sequence[str],
    used_combinations: Collection[tuple[str, str]], cost_per_game: Mapping[str, float], *,
    shortlist_tolerance: float = 0.1,
    games_per_map_visit: int = 2,
    max_games_per_opponent: int = DEFAULT_MAX_GAMES_PER_OPPONENT,
    other_reserved_games: Mapping[str, int] | None = None,
) -> tuple[AdaptiveCandidate | None, list[AdaptiveCandidate]]:
    """Count both directions of a matchup toward its cap. Only this entrant's
    own schedule advances its map rotation.
    """
    if newcomer not in fit.players or not maps or len(set(maps)) != len(maps):
        raise ValueError("a listed newcomer and nonempty unique maps are required")
    if not math.isfinite(shortlist_tolerance) or not 0 <= shortlist_tolerance < 1:
        raise ValueError("shortlist_tolerance must be in [0, 1)")
    for player in fit.players:
        if player not in cost_per_game or not math.isfinite(cost_per_game[player]) or cost_per_game[player] < 0:
            raise ValueError(f"a finite nonnegative per-game cost is required for {player}")
    validate_game_limits(games_per_map_visit, max_games_per_opponent)
    visit = 2 * len(used_combinations) // games_per_map_visit
    map_name = maps[visit % len(maps)]
    map_pairs = sum(m == map_name for _, m in used_combinations)
    opponent_games = Counter(other_reserved_games or {})
    for opponent, _ in used_combinations:
        opponent_games[opponent] += 2
    eligible = []
    for opponent in fit.players:
        if opponent == newcomer or opponent_games[opponent] >= max_games_per_opponent:
            continue
        eligible.append((opponent, joint_information_gain(fit, newcomer, opponent)))
    if not eligible:
        return None, []
    threshold = (1.0 - shortlist_tolerance) * max(g for _, g in eligible)
    candidates = [AdaptiveCandidate(
        opponent=p, map_name=map_name, information_gain=g,
        estimated_pair_cost_usd=2.0 * (cost_per_game[newcomer] + cost_per_game[p]),
        prior_map_pairs=map_pairs, shortlisted=g >= threshold,
        prior_opponent_games=opponent_games[p],
    ) for p, g in eligible]
    # min preserves configured player order on equal costs.
    selected = min((c for c in candidates if c.shortlisted), key=lambda c: c.estimated_pair_cost_usd)
    return selected, candidates
