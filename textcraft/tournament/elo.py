"""ELO rating computation with K-factor decay and bootstrap confidence intervals."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

DEFAULT_ELO = 1500.0
K_START = 32.0
K_FLOOR = 16.0
K_DECAY_AFTER_GAMES = 30


@dataclass
class EloRating:
    model: str
    elo: float = DEFAULT_ELO
    games_played: int = 0
    wins: int = 0
    losses: int = 0
    draws: int = 0
    ci_low: Optional[float] = None
    ci_high: Optional[float] = None


@dataclass
class EloTable:
    ratings: Dict[str, EloRating] = field(default_factory=dict)

    def get(self, model: str) -> EloRating:
        if model not in self.ratings:
            self.ratings[model] = EloRating(model=model)
        return self.ratings[model]


def k_factor(games_played: int) -> float:
    """K=32 initially, linear decay to K=16 after 30 games."""
    if games_played >= K_DECAY_AFTER_GAMES:
        return K_FLOOR
    t = games_played / K_DECAY_AFTER_GAMES
    return K_START + (K_FLOOR - K_START) * t


def expected_score(rating_a: float, rating_b: float) -> float:
    return 1.0 / (1.0 + 10 ** ((rating_b - rating_a) / 400.0))


def score_from_result(result: str, perspective: str) -> float:
    """perspective: 'p1' or 'p2' — result is p1_win | p2_win | draw."""
    if result == "draw":
        return 0.5
    if result == "p1_win":
        return 1.0 if perspective == "p1" else 0.0
    if result == "p2_win":
        return 0.0 if perspective == "p1" else 1.0
    return 0.5


def update_elo_pair(
    rating_a: EloRating,
    rating_b: EloRating,
    result: str,
) -> None:
    """Update two ratings in-place from one game result."""
    ra, rb = rating_a.elo, rating_b.elo
    ea = expected_score(ra, rb)
    eb = expected_score(rb, ra)
    sa = score_from_result(result, "p1")
    sb = score_from_result(result, "p2")

    ka = k_factor(rating_a.games_played)
    kb = k_factor(rating_b.games_played)
    rating_a.elo = ra + ka * (sa - ea)
    rating_b.elo = rb + kb * (sb - eb)

    rating_a.games_played += 1
    rating_b.games_played += 1
    if result == "draw":
        rating_a.draws += 1
        rating_b.draws += 1
    elif result == "p1_win":
        rating_a.wins += 1
        rating_b.losses += 1
    else:
        rating_a.losses += 1
        rating_b.wins += 1


def compute_elo_table(
    games: List[Dict[str, str]],
    *,
    bootstrap_samples: int = 500,
    bootstrap_seed: int = 42,
) -> EloTable:
    """
    Compute ELO from game records.

    Each game dict needs: model_player1, model_player2, result.
    Games are processed in order (sequential ELO updates).
    """
    table = EloTable()
    models = set()
    for g in games:
        models.add(g["model_player1"])
        models.add(g["model_player2"])
    for m in models:
        table.get(m)

    for g in games:
        m1, m2 = g["model_player1"], g["model_player2"]
        if m1 == m2:
            # Same model id on both sides: count one game, skip paired ELO exchange
            r = table.get(m1)
            r.games_played += 1
            if g["result"] == "draw":
                r.draws += 1
            else:
                r.wins += 1
            continue
        r1 = table.get(m1)
        r2 = table.get(m2)
        update_elo_pair(r1, r2, g["result"])

    if bootstrap_samples > 0 and games:
        _apply_bootstrap_ci(table, games, bootstrap_samples, bootstrap_seed)

    return table


def _apply_bootstrap_ci(
    table: EloTable,
    games: List[Dict[str, str]],
    n_samples: int,
    seed: int,
) -> None:
    rng = random.Random(seed)
    models = list(table.ratings.keys())
    samples: Dict[str, List[float]] = {m: [] for m in models}

    for _ in range(n_samples):
        boot = [games[i] for i in rng.choices(range(len(games)), k=len(games))]
        sub = compute_elo_table(boot, bootstrap_samples=0)
        for m in models:
            samples[m].append(sub.get(m).elo)

    for m, elos in samples.items():
        elos.sort()
        lo_idx = int(0.025 * len(elos))
        hi_idx = int(0.975 * len(elos)) - 1
        table.get(m).ci_low = elos[max(0, lo_idx)]
        table.get(m).ci_high = elos[min(len(elos) - 1, hi_idx)]


def pairwise_win_rates(games: List[Dict[str, str]]) -> Dict[Tuple[str, str], Dict[str, float]]:
    """Win rate of model_a vs model_b from model_a's perspective."""
    counts: Dict[Tuple[str, str], Dict[str, int]] = {}

    def key(a: str, b: str) -> Tuple[str, str]:
        return (a, b) if a <= b else (b, a)

    for g in games:
        m1, m2 = g["model_player1"], g["model_player2"]
        k = key(m1, m2)
        if k not in counts:
            counts[k] = {"games": 0, "m1_wins": 0, "m2_wins": 0, "draws": 0, "model_a": k[0], "model_b": k[1]}
        counts[k]["games"] += 1
        if g["result"] == "draw":
            counts[k]["draws"] += 1
        elif g["result"] == "p1_win":
            if m1 == k[0]:
                counts[k]["m1_wins"] += 1
            else:
                counts[k]["m2_wins"] += 1
        else:
            if m1 == k[0]:
                counts[k]["m2_wins"] += 1
            else:
                counts[k]["m1_wins"] += 1

    out: Dict[Tuple[str, str], Dict[str, float]] = {}
    for k, c in counts.items():
        n = c["games"]
        a, b = c["model_a"], c["model_b"]
        out[k] = {
            "model_a": a,
            "model_b": b,
            "games": n,
            f"{a}_win_rate": c["m1_wins"] / n if a == k[0] else c["m2_wins"] / n,
            f"{b}_win_rate": c["m2_wins"] / n if a == k[0] else c["m1_wins"] / n,
            "draw_rate": c["draws"] / n,
        }
    return out
