"""Gaussian-regularized BT for adaptive extensions; legacy Swiss BT is unchanged.

Draws contribute half-wins. Covariance is the inverse curvature of this
fractional-score objective, not a calibrated win/draw/loss posterior.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.special import expit

RATING_SCALE = math.log(10.0) / 400.0


@dataclass(frozen=True)
class GaussianBTResult:
    players: list[str]
    ratings: dict[str, float]
    covariance: np.ndarray
    prior_sd: float
    iterations: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "method": "gaussian_regularized_bt",
            "players": self.players,
            "ratings": self.ratings,
            "standard_deviations": {
                p: math.sqrt(float(self.covariance[i, i]))
                for i, p in enumerate(self.players)
            },
            "covariance": self.covariance.tolist(),
            "prior_sd": self.prior_sd,
            "iterations": self.iterations,
            "draw_handling": "half-win to each player, including in curvature",
            "uncertainty": "inverse-Hessian approximation, not calibrated W-L-D intervals",
        }


def _objective(theta: np.ndarray, design: np.ndarray, scores: np.ndarray,
               precision: float) -> tuple[float, np.ndarray, np.ndarray]:
    """Summed loss, gradient and Hessian in natural-log strength units."""
    z = design @ theta
    p = expit(z)
    loss = float(np.sum(np.logaddexp(0.0, z) - scores * z)
                 + 0.5 * precision * (theta @ theta))
    gradient = design.T @ (p - scores) + precision * theta
    hessian = (design.T * (p * (1.0 - p))) @ design + precision * np.eye(len(theta))
    return loss, gradient, hessian


def fit_gaussian_bradley_terry(
    players: Sequence[str], games: Sequence[Mapping[str, Any]], *,
    prior_sd: float = 400.0, tolerance: float = 1e-9, max_iterations: int = 200,
) -> GaussianBTResult:
    """Fit every player jointly using damped Newton steps and no pseudo-games.

    The zero-mean prior fixes the otherwise arbitrary common rating offset.
    Its width is fixed across batches. A disconnected newcomer has rating zero
    and marginal standard deviation ``prior_sd``.
    """
    ids = list(players)
    if not ids or len(ids) != len(set(ids)) or any(not p for p in ids):
        raise ValueError("players must be nonempty and unique")
    if not math.isfinite(prior_sd) or not 1e-6 <= prior_sd <= 1e6:
        raise ValueError("prior_sd must be finite and between 1e-6 and 1e6 rating points")
    if not math.isfinite(tolerance) or tolerance <= 0 or max_iterations < 1:
        raise ValueError("positive tolerance and max_iterations are required")
    index = {p: i for i, p in enumerate(ids)}
    design = np.zeros((len(games), len(ids)))
    scores = np.empty(len(games))
    for g, game in enumerate(games):
        left, right = game["model_player1"], game["model_player2"]
        if left not in index or right not in index or left == right:
            raise ValueError("each game must involve two different listed players")
        try:
            scores[g] = {"p1_win": 1.0, "p2_win": 0.0, "draw": 0.5}[game["result"]]
        except KeyError as exc:
            raise ValueError("unsupported game result") from exc
        design[g, index[left]], design[g, index[right]] = 1.0, -1.0
    precision = 1.0 / (RATING_SCALE * prior_sd) ** 2
    theta = np.zeros(len(ids))
    for iteration in range(max_iterations + 1):
        loss, gradient, hessian = _objective(theta, design, scores, precision)
        if np.max(np.abs(gradient)) <= tolerance:
            covariance = np.linalg.solve(hessian, np.eye(len(ids))) / RATING_SCALE**2
            covariance = (covariance + covariance.T) / 2
            return GaussianBTResult(
                ids, dict(zip(ids, (theta / RATING_SCALE).tolist())),
                covariance, prior_sd, iteration,
            )
        if iteration == max_iterations:
            break
        step = np.linalg.solve(hessian, gradient)
        rate = 1.0
        for _ in range(60):
            candidate = theta - rate * step
            candidate_loss = _objective(candidate, design, scores, precision)[0]
            # Roundoff allowance matters very near the optimum.
            if candidate_loss <= loss - 1e-4 * rate * float(gradient @ step) + 1e-12:
                theta = candidate
                break
            rate *= 0.5
        else:
            raise RuntimeError("Gaussian BT line search failed")
    raise RuntimeError("Gaussian BT did not converge; no matchup may be scheduled")


def joint_information_gain(fit: GaussianBTResult, left: str, right: str,
                           *, games: int = 2) -> float:
    """Local D-optimal gain (nats), not exact Bayesian expected information.

    H_after ~= H + w dd', w = games * a² p(1-p). Gaussian entropy and
    the determinant lemma give gain = .5 log(1 + w d' covariance d).
    No separate draw probability enters this planning calculation.
    """
    if left == right or games < 1:
        raise ValueError("different players and a positive game count are required")
    i, j = fit.players.index(left), fit.players.index(right)
    p = float(expit(RATING_SCALE * (fit.ratings[left] - fit.ratings[right])))
    variance = float(fit.covariance[i, i] + fit.covariance[j, j] - 2 * fit.covariance[i, j])
    weight = games * RATING_SCALE**2 * p * (1.0 - p)
    return 0.5 * math.log1p(weight * max(0.0, variance))
