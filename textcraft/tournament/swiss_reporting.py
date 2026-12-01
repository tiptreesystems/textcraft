"""Reports and cumulative score matrices for completed Swiss tournaments."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence

from textcraft.tournament.bradley_terry import (
    BradleyTerryResult,
    fit_bradley_terry,
)
from textcraft.tournament.elo import EloTable, pairwise_win_rates
from textcraft.version import build_info
from textcraft.tournament.reporting import (
    aggregate_metrics,
    format_leaderboard,
    format_pairwise_table,
    total_llm_cost_usd,
)


def swiss_games(rounds: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    games: List[Dict[str, Any]] = []
    for round_data in rounds:
        for pairing in round_data.get("pairings", []):
            for game in pairing.get("games", []):
                if game.get("game_id") is None:
                    continue
                games.append(dict(game))
    return games


def cumulative_score_matrix(
    players: Sequence[str],
    rounds: Sequence[Mapping[str, Any]],
    *,
    through_round: int,
) -> Dict[str, Any]:
    """Return directed game scores, bye points, and row totals through a round."""

    played = {
        row: {column: False for column in players}
        for row in players
    }
    scores = {
        row: {column: 0.0 for column in players}
        for row in players
    }
    bye_points = {player: 0.0 for player in players}
    highlighted: List[List[str]] = []
    highlighted_bye: str | None = None
    for round_data in rounds:
        round_number = int(round_data["round_number"])
        if round_number > through_round:
            continue
        bye_player = round_data.get("bye_player")
        if bye_player is not None:
            bye_points[str(bye_player)] += float(round_data.get("bye_points") or 0.0)
            if round_number == through_round:
                highlighted_bye = str(bye_player)
        for pairing in round_data.get("pairings", []):
            player_a = str(pairing["player_a"])
            player_b = str(pairing["player_b"])
            played[player_a][player_b] = True
            played[player_b][player_a] = True
            scores[player_a][player_b] += float(pairing.get("points_a") or 0.0)
            scores[player_b][player_a] += float(pairing.get("points_b") or 0.0)
            if round_number == through_round:
                highlighted.extend([[player_a, player_b], [player_b, player_a]])

    values: Dict[str, Dict[str, float | None]] = {}
    totals: Dict[str, float] = {}
    for row in players:
        values[row] = {}
        for column in players:
            if row == column or not played[row][column]:
                values[row][column] = None
            else:
                values[row][column] = scores[row][column]
        totals[row] = sum(scores[row].values()) + bye_points[row]
    return {
        "through_round": through_round,
        "players": list(players),
        "scores": values,
        "bye_points": bye_points,
        "totals": totals,
        "highlighted_cells": highlighted,
        "highlighted_bye": highlighted_bye,
    }


def _report_round(round_data: Mapping[str, Any]) -> Dict[str, Any]:
    pairings = []
    for pairing in round_data.get("pairings", []):
        games = [
            {
                "local_game_index": game["local_game_index"],
                "global_game_index": game["global_game_index"],
                "map_name": game["map_name"],
                "seed": game["seed"],
                "swapped": bool(game["ordered_swapped"]),
                "model_player1": game.get("model_player1"),
                "model_player2": game.get("model_player2"),
                "result": game.get("result"),
                "final_tick": game.get("final_tick"),
            }
            for game in pairing.get("games", [])
        ]
        pairings.append(
            {
                "match": pairing["match_number"],
                "player_a": pairing["player_a"],
                "player_b": pairing["player_b"],
                "relaxation_level": pairing["relaxation_level"],
                "wins_a": pairing["wins_a"],
                "wins_b": pairing["wins_b"],
                "draws": pairing["draws"],
                "points_a": pairing["points_a"],
                "points_b": pairing["points_b"],
                "games": games,
            }
        )
    return {
        "round": round_data["round_number"],
        "bye": (
            {
                "player": round_data["bye_player"],
                "points": round_data["bye_points"],
            }
            if round_data.get("bye_player") is not None
            else None
        ),
        "standings_before": round_data["standings_before"],
        "pairings": pairings,
        "standings_after": round_data["standings_after"],
    }


def write_swiss_report(
    report_dir: Path,
    tournament_name: str,
    players: Sequence[str],
    rounds: Sequence[Mapping[str, Any]],
    elo_table: EloTable,
    *,
    games_per_matchup: int,
    games_reused: int,
    games_run: int,
    resumed: bool,
) -> tuple[Path, BradleyTerryResult]:
    """Write text/JSON results and return the fitted Bradley-Terry model."""

    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"swiss_tournament_{tournament_name}.txt"
    games = swiss_games(rounds)
    games_for_ratings = [
        {
            "model_player1": game["model_player1"],
            "model_player2": game["model_player2"],
            "result": game["result"],
        }
        for game in games
    ]
    bradley_terry = fit_bradley_terry(players, games_for_ratings)
    matrices = [
        cumulative_score_matrix(
            players,
            rounds,
            through_round=int(round_data["round_number"]),
        )
        for round_data in rounds
    ]
    report_rounds = [_report_round(round_data) for round_data in rounds]
    final_standings = list(rounds[-1]["standings_after"]) if rounds else []
    pairwise = pairwise_win_rates(games_for_ratings)
    aggregate = aggregate_metrics(games)
    total_cost = total_llm_cost_usd(games)

    round_lines: List[str] = []
    for round_data in report_rounds:
        round_lines.append(f"Round {round_data['round']}")
        for pairing in round_data["pairings"]:
            round_lines.append(
                f"  Match {pairing['match']}: {pairing['player_a']} vs "
                f"{pairing['player_b']} -> "
                f"{pairing['wins_a']}-{pairing['wins_b']}-{pairing['draws']} "
                f"(points {pairing['points_a']:.1f}-{pairing['points_b']:.1f}, "
                f"relaxation {pairing['relaxation_level']})"
            )
        if round_data["bye"]:
            round_lines.append(
                f"  Bye: {round_data['bye']['player']} "
                f"(+{round_data['bye']['points']:.1f})"
            )

    standing_lines = [
        f"  {standing['rank']:>2}. {standing['player']}: "
        f"{standing['total_points']:.1f} points "
        f"({standing['wins']}-{standing['losses']}-{standing['draws']}, "
        f"byes={standing['byes']})"
        for standing in final_standings
    ]
    sections = [
        f"TextCraft Swiss Tournament Report: {tournament_name}",
        f"Rounds completed: {len(rounds)}",
        f"Games per matchup: {games_per_matchup}",
        f"Games played: {len(games)}",
        f"Reused existing tournament record: {resumed}",
        f"Games reused from database: {games_reused}",
        f"Games run this invocation: {games_run}",
        f"Total LLM cost (USD): ${total_cost:.6f}",
        (
            "Bye scoring: G/2 neutral points, where G is the number of games "
            "in one matchup."
        ),
        "",
        "=== Rounds ===",
        *round_lines,
        "",
        "=== Final Swiss Standings ===",
        *standing_lines,
        "",
        "=== ELO Leaderboard (games played in this Swiss run) ===",
        format_leaderboard(elo_table),
        "",
        "=== Pairwise Win Rates ===",
        format_pairwise_table(pairwise),
        "",
        "=== Bradley-Terry Ratings ===",
        *[
            f"  {player}: {bradley_terry.ratings[player]:.1f} "
            f"(ability {bradley_terry.abilities[player]:.4f})"
            for player in sorted(
                players,
                key=lambda player: bradley_terry.ratings[player],
                reverse=True,
            )
        ],
        "",
        "=== Aggregate Metrics ===",
        json.dumps(aggregate, indent=2),
    ]
    path.write_text("\n".join(sections), encoding="utf-8")

    json_path = path.with_suffix(".json")
    json_path.write_text(
        json.dumps(
            {
                "name": tournament_name,
                "format": "swiss",
                **build_info(),
                "players": list(players),
                "rounds_completed": len(rounds),
                "games_per_matchup": games_per_matchup,
                "games_played": len(games),
                "resumed": resumed,
                "reused_existing_tournament": resumed,
                "games_reused": games_reused,
                "games_run": games_run,
                "bye_rule": "G/2 neutral points",
                "rounds": report_rounds,
                "final_standings": final_standings,
                "cumulative_matrices": matrices,
                "elo": {
                    player: {
                        "elo": rating.elo,
                        "games": rating.games_played,
                        "wins": rating.wins,
                        "losses": rating.losses,
                        "draws": rating.draws,
                        "ci_low": rating.ci_low,
                        "ci_high": rating.ci_high,
                    }
                    for player, rating in elo_table.ratings.items()
                },
                "pairwise": {str(key): value for key, value in pairwise.items()},
                "bradley_terry": bradley_terry.as_dict(),
                "aggregate_metrics": aggregate,
                "total_cost_usd": total_cost,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path, bradley_terry
