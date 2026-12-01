"""Regularized Bradley-Terry expected-score estimates for pairwise games."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Sequence


@dataclass(frozen=True)
class BradleyTerryResult:
    players: list[str]
    abilities: Dict[str, float]
    ratings: Dict[str, float]
    probabilities: Dict[str, Dict[str, float]]
    iterations: int
    converged: bool
    prior_games_per_pair: float

    def as_dict(self) -> Dict[str, Any]:
        return {
            "players": self.players,
            "abilities": self.abilities,
            "ratings": self.ratings,
            "expected_score_probabilities": self.probabilities,
            "iterations": self.iterations,
            "converged": self.converged,
            "prior_games_per_pair": self.prior_games_per_pair,
            "draw_handling": "each draw contributes one half-win to each player",
            "interpretation": (
                "Cells are Bradley-Terry expected scores, not separate win/draw/loss "
                "probabilities."
            ),
        }


def fit_bradley_terry(
    players: Sequence[str],
    games: Sequence[Mapping[str, Any]],
    *,
    prior_games_per_pair: float = 0.01,
    tolerance: float = 1e-10,
    max_iterations: int = 10_000,
) -> BradleyTerryResult:
    """Fit strengths with MM updates and a small symmetric all-pairs prior."""

    ordered_players = list(players)
    if len(ordered_players) != len(set(ordered_players)):
        raise ValueError("Bradley-Terry player ids must be unique")
    if prior_games_per_pair <= 0:
        raise ValueError("prior_games_per_pair must be positive")
    index = {player: position for position, player in enumerate(ordered_players)}
    count = len(ordered_players)
    wins = [prior_games_per_pair * 0.5 * max(0, count - 1) for _ in range(count)]
    meetings = [
        [prior_games_per_pair if left != right else 0.0 for right in range(count)]
        for left in range(count)
    ]

    for game in games:
        player1 = str(game["model_player1"])
        player2 = str(game["model_player2"])
        if player1 not in index or player2 not in index:
            raise ValueError(
                f"game contains player outside Bradley-Terry field: "
                f"{player1!r} vs {player2!r}"
            )
        left = index[player1]
        right = index[player2]
        meetings[left][right] += 1.0
        meetings[right][left] += 1.0
        result = str(game["result"])
        if result == "p1_win":
            wins[left] += 1.0
        elif result == "p2_win":
            wins[right] += 1.0
        elif result == "draw":
            wins[left] += 0.5
            wins[right] += 0.5
        else:
            raise ValueError(f"unsupported game result {result!r}")

    abilities = [1.0] * count
    converged = False
    iterations = 0
    for iterations in range(1, max_iterations + 1):
        updated = []
        for left in range(count):
            denominator = sum(
                meetings[left][right] / (abilities[left] + abilities[right])
                for right in range(count)
                if right != left
            )
            updated.append(wins[left] / denominator if denominator else 1.0)
        geometric_mean = math.exp(
            sum(math.log(max(value, 1e-300)) for value in updated) / max(1, count)
        )
        updated = [value / geometric_mean for value in updated]
        delta = max(
            abs(math.log(max(new, 1e-300) / max(old, 1e-300)))
            for old, new in zip(abilities, updated)
        ) if count else 0.0
        abilities = updated
        if delta < tolerance:
            converged = True
            break

    ability_by_player = {
        player: abilities[position] for player, position in index.items()
    }
    rating_by_player = {
        player: 400.0 * math.log10(ability)
        for player, ability in ability_by_player.items()
    }
    probabilities: Dict[str, Dict[str, float]] = {}
    for player_a in ordered_players:
        probabilities[player_a] = {}
        for player_b in ordered_players:
            if player_a == player_b:
                probability = 0.5
            else:
                ability_a = ability_by_player[player_a]
                ability_b = ability_by_player[player_b]
                probability = ability_a / (ability_a + ability_b)
            probabilities[player_a][player_b] = probability

    return BradleyTerryResult(
        players=ordered_players,
        abilities=ability_by_player,
        ratings=rating_by_player,
        probabilities=probabilities,
        iterations=iterations,
        converged=converged,
        prior_games_per_pair=prior_games_per_pair,
    )
