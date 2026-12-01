"""Standings and deterministic score-aware pairing for Swiss tournaments."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

import networkx as nx


@dataclass
class SwissStanding:
    player: str
    initial_position: int
    total_points: float = 0.0
    game_points: float = 0.0
    bye_points: float = 0.0
    matches_played: int = 0
    games_played: int = 0
    wins: int = 0
    losses: int = 0
    draws: int = 0
    byes: int = 0
    p1_games: int = 0
    p2_games: int = 0

    def as_dict(self, *, rank: int | None = None) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "player": self.player,
            "total_points": self.total_points,
            "game_points": self.game_points,
            "bye_points": self.bye_points,
            "matches_played": self.matches_played,
            "games_played": self.games_played,
            "wins": self.wins,
            "losses": self.losses,
            "draws": self.draws,
            "byes": self.byes,
            "p1_games": self.p1_games,
            "p2_games": self.p2_games,
            "initial_position": self.initial_position,
        }
        if rank is not None:
            data["rank"] = rank
        return data


@dataclass(frozen=True)
class SwissPair:
    """One pairing, oriented so player_a/player_b define nonswapped P1/P2."""

    player_a: str
    player_b: str
    relaxation_level: int


def ranked_standings(
    standings: Iterable[SwissStanding],
) -> List[SwissStanding]:
    """Rank by accumulated points, preserving initial order as the tie-break."""

    return sorted(
        standings,
        key=lambda standing: (-standing.total_points, standing.initial_position),
    )


def standings_as_dicts(
    standings: Iterable[SwissStanding],
) -> List[Dict[str, Any]]:
    return [
        standing.as_dict(rank=index)
        for index, standing in enumerate(ranked_standings(standings), start=1)
    ]


def compute_swiss_standings(
    entrants: Sequence[str],
    rounds: Sequence[Mapping[str, Any]],
) -> List[SwissStanding]:
    """Accumulate game points and neutral bye points from persisted rounds."""

    by_player = {
        player: SwissStanding(player=player, initial_position=index)
        for index, player in enumerate(entrants)
    }
    for round_data in rounds:
        bye_player = round_data.get("bye_player")
        if bye_player is not None:
            standing = by_player[str(bye_player)]
            points = float(round_data.get("bye_points") or 0.0)
            standing.byes += 1
            standing.bye_points += points
            standing.total_points += points

        for pairing in round_data.get("pairings", []):
            if pairing.get("status") != "complete":
                continue
            player_a = str(pairing["player_a"])
            player_b = str(pairing["player_b"])
            a = by_player[player_a]
            b = by_player[player_b]
            wins_a = int(pairing.get("wins_a") or 0)
            wins_b = int(pairing.get("wins_b") or 0)
            draws = int(pairing.get("draws") or 0)
            points_a = float(pairing.get("points_a") or 0.0)
            points_b = float(pairing.get("points_b") or 0.0)
            for standing in (a, b):
                standing.matches_played += 1
                standing.games_played += wins_a + wins_b + draws
                standing.draws += draws
            a.wins += wins_a
            a.losses += wins_b
            b.wins += wins_b
            b.losses += wins_a
            a.game_points += points_a
            b.game_points += points_b
            a.total_points += points_a
            b.total_points += points_b

            for game in pairing.get("games", []):
                if game.get("game_id") is None:
                    continue
                p1 = game.get("model_player1")
                p2 = game.get("model_player2")
                if p1 in by_player:
                    by_player[str(p1)].p1_games += 1
                if p2 in by_player:
                    by_player[str(p2)].p2_games += 1

    return ranked_standings(by_player.values())


def previous_opponents(
    rounds: Sequence[Mapping[str, Any]],
) -> Dict[str, Dict[str, int]]:
    opponents: Dict[str, Dict[str, int]] = {}
    for round_data in rounds:
        for pairing in round_data.get("pairings", []):
            a = str(pairing["player_a"])
            b = str(pairing["player_b"])
            opponents.setdefault(a, {})[b] = opponents.setdefault(a, {}).get(b, 0) + 1
            opponents.setdefault(b, {})[a] = opponents.setdefault(b, {}).get(a, 0) + 1
    return opponents


def immediate_score_neighbors(
    ranked_players: Sequence[str],
    player: str,
    window: int,
) -> List[str]:
    """Return a centered, boundary-shifted leaderboard window around a player."""

    if window < 1:
        raise ValueError("window must be at least 1")
    index = ranked_players.index(player)
    wanted = min(window, len(ranked_players) - 1)
    before = wanted // 2
    start = max(0, index - before)
    end = min(len(ranked_players), start + wanted + 1)
    start = max(0, end - wanted - 1)
    return [
        ranked_players[position]
        for position in range(start, end)
        if position != index
    ]


def _locally_exhausted(
    ranked_players: Sequence[str],
    player: str,
    window: int,
    opponents: Mapping[str, Mapping[str, int]],
) -> bool:
    neighbors = immediate_score_neighbors(ranked_players, player, window)
    return bool(neighbors) and all(
        opponents.get(player, {}).get(neighbor, 0) > 0 for neighbor in neighbors
    )


def _edge_allowed(
    player_a: str,
    player_b: str,
    *,
    relaxation_level: int,
    opponents: Mapping[str, Mapping[str, int]],
    exhausted: Mapping[str, bool],
) -> bool:
    repeated = opponents.get(player_a, {}).get(player_b, 0) > 0
    if not repeated:
        return True
    if relaxation_level == 0:
        return False
    if relaxation_level == 1:
        return exhausted[player_a] and exhausted[player_b]
    if relaxation_level == 2:
        return exhausted[player_a] or exhausted[player_b]
    return True


def _matching_for_level(
    ranked_players: Sequence[str],
    standings: Mapping[str, SwissStanding],
    opponents: Mapping[str, Mapping[str, int]],
    *,
    window: int,
    relaxation_level: int,
) -> List[Tuple[str, str]] | None:
    exhausted = {
        player: _locally_exhausted(
            ranked_players,
            player,
            window,
            opponents,
        )
        for player in ranked_players
    }
    rank = {player: index for index, player in enumerate(ranked_players)}
    graph = nx.Graph()
    graph.add_nodes_from(ranked_players)
    player_count = len(ranked_players)
    for left_index, player_a in enumerate(ranked_players):
        for player_b in ranked_players[left_index + 1 :]:
            if not _edge_allowed(
                player_a,
                player_b,
                relaxation_level=relaxation_level,
                opponents=opponents,
                exhausted=exhausted,
            ):
                continue
            repeat_count = opponents.get(player_a, {}).get(player_b, 0)
            score_gap = round(
                abs(
                    standings[player_a].total_points
                    - standings[player_b].total_points
                )
                * 2
            )
            rank_gap = abs(rank[player_a] - rank[player_b])
            deterministic_tie = rank[player_a] * player_count + rank[player_b]
            weight = (
                repeat_count * 1_000_000_000_000
                + score_gap * 100_000_000
                + rank_gap * 10_000
                + deterministic_tie
            )
            graph.add_edge(player_a, player_b, weight=weight)

    matching = nx.algorithms.matching.min_weight_matching(graph, weight="weight")
    if len(matching) * 2 != len(ranked_players):
        return None
    pairs = [tuple(edge) for edge in matching]
    pairs.sort(key=lambda pair: min(rank[pair[0]], rank[pair[1]]))
    return pairs


def _orient_pair(
    player_a: str,
    player_b: str,
    standings: Mapping[str, SwissStanding],
    rank: Mapping[str, int],
    *,
    games_per_matchup: int,
    swap_sides: bool,
) -> Tuple[str, str]:
    """Choose nonswapped P1 to reduce cumulative side imbalance."""

    if swap_sides:
        return (
            (player_a, player_b)
            if rank[player_a] < rank[player_b]
            else (player_b, player_a)
        )
    balance_a = standings[player_a].p1_games - standings[player_a].p2_games
    balance_b = standings[player_b].p1_games - standings[player_b].p2_games
    a_first_cost = abs(balance_a + games_per_matchup) + abs(
        balance_b - games_per_matchup
    )
    b_first_cost = abs(balance_a - games_per_matchup) + abs(
        balance_b + games_per_matchup
    )
    if a_first_cost < b_first_cost:
        return player_a, player_b
    if b_first_cost < a_first_cost:
        return player_b, player_a
    return (
        (player_a, player_b)
        if rank[player_a] < rank[player_b]
        else (player_b, player_a)
    )


def pair_even_swiss_field(
    standings: Sequence[SwissStanding],
    opponents: Mapping[str, Mapping[str, int]],
    *,
    window: int,
    games_per_matchup: int,
    swap_sides: bool,
) -> Tuple[List[SwissPair], int]:
    """Find a complete minimum-cost pairing under progressive rematch rules."""

    if len(standings) % 2:
        raise ValueError("pair_even_swiss_field requires an even player count")
    ranked = ranked_standings(standings)
    ranked_players = [standing.player for standing in ranked]
    by_player = {standing.player: standing for standing in ranked}
    rank = {player: index for index, player in enumerate(ranked_players)}
    for relaxation_level in range(4):
        matching = _matching_for_level(
            ranked_players,
            by_player,
            opponents,
            window=window,
            relaxation_level=relaxation_level,
        )
        if matching is None:
            continue
        pairs = []
        for left, right in matching:
            player_a, player_b = _orient_pair(
                left,
                right,
                by_player,
                rank,
                games_per_matchup=games_per_matchup,
                swap_sides=swap_sides,
            )
            pairs.append(
                SwissPair(
                    player_a=player_a,
                    player_b=player_b,
                    relaxation_level=relaxation_level,
                )
            )
        pairs.sort(
            key=lambda pair: min(rank[pair.player_a], rank[pair.player_b])
        )
        return pairs, relaxation_level
    raise RuntimeError("failed to find a complete Swiss pairing")


def select_bye_and_pair(
    standings: Sequence[SwissStanding],
    opponents: Mapping[str, Mapping[str, int]],
    *,
    window: int,
    games_per_matchup: int,
    swap_sides: bool,
) -> Tuple[str | None, List[SwissPair], int]:
    """Select the fairest bye, then pair the remaining even field."""

    ranked = ranked_standings(standings)
    if len(ranked) % 2 == 0:
        pairs, level = pair_even_swiss_field(
            ranked,
            opponents,
            window=window,
            games_per_matchup=games_per_matchup,
            swap_sides=swap_sides,
        )
        return None, pairs, level

    rank = {standing.player: index for index, standing in enumerate(ranked)}
    candidates = sorted(
        ranked,
        key=lambda standing: (
            standing.byes,
            standing.total_points,
            -standing.matches_played,
            -rank[standing.player],
            -standing.initial_position,
        ),
    )
    for candidate in candidates:
        remaining = [
            standing for standing in ranked if standing.player != candidate.player
        ]
        try:
            pairs, level = pair_even_swiss_field(
                remaining,
                opponents,
                window=window,
                games_per_matchup=games_per_matchup,
                swap_sides=swap_sides,
            )
        except RuntimeError:
            continue
        return candidate.player, pairs, level
    raise RuntimeError("failed to choose a Swiss bye that leaves a valid pairing")
