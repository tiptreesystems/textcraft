"""Tournament reports: leaderboard, pairwise rates, aggregate metrics."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List

from textcraft.tournament.elo import EloTable, pairwise_win_rates
from textcraft.version import build_info


def game_llm_cost_usd(metrics: Dict[str, Any]) -> float:
    """Sum LLM API cost for both seats in one game's metrics blob."""
    llm_stats = metrics.get("llm_stats") or {}
    return sum(float(entry.get("total_cost_usd") or 0.0) for entry in llm_stats.values())


def total_llm_cost_usd(games: List[Dict[str, Any]]) -> float:
    """Sum LLM API cost across all stored games."""
    return sum(game_llm_cost_usd(g["metrics"]) for g in games)


def format_leaderboard(elo: EloTable) -> str:
    rows = sorted(elo.ratings.values(), key=lambda r: r.elo, reverse=True)
    lines = [
        "Model                          Elo    Games   W-L-D      95% CI",
        "-" * 72,
    ]
    for r in rows:
        ci = ""
        if r.ci_low is not None and r.ci_high is not None:
            ci = f"  [{r.ci_low:.0f}, {r.ci_high:.0f}]"
        wld = f"{r.wins}-{r.losses}-{r.draws}"
        lines.append(
            f"{r.model:<30} {r.elo:7.1f} {r.games_played:6d} {wld:>8}{ci}"
        )
    return "\n".join(lines)


def format_pairwise_table(rates: Dict) -> str:
    lines = ["Pairwise win rates (from canonical slot ordering in DB):", ""]
    for key in sorted(rates.keys()):
        d = rates[key]
        a, b = d["model_a"], d["model_b"]
        lines.append(
            f"  {a} vs {b}: {d['games']} games | "
            f"{a} {d.get(f'{a}_win_rate', 0):.1%} | "
            f"{b} {d.get(f'{b}_win_rate', 0):.1%} | "
            f"draw {d.get('draw_rate', 0):.1%}"
        )
    return "\n".join(lines)


def aggregate_metrics(games: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Summarize metrics_json across all games."""
    by_model: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for g in games:
        m = g["metrics"]
        by_model[g["model_player1"]].append({**m, "_slot": "p1"})
        by_model[g["model_player2"]].append({**m, "_slot": "p2"})

    def avg(vals: List[float]) -> float:
        return sum(vals) / len(vals) if vals else 0.0

    summary: Dict[str, Any] = {}
    for model, entries in sorted(by_model.items()):
        ticks = [e["final_tick"] for e in entries]
        invalid_rates = [
            e.get(
                "invalid_order_rate_p1" if e["_slot"] == "p1" else "invalid_order_rate_p2",
                0,
            )
            for e in entries
        ]
        entropy = [
            e.get(
                "army_entropy_p1" if e["_slot"] == "p1" else "army_entropy_p2",
                0,
            )
            for e in entries
        ]
        comebacks = [
            1
            if e.get(
                "comeback_win_p1" if e["_slot"] == "p1" else "comeback_win_p2",
                False,
            )
            else 0
            for e in entries
        ]
        first_blood = [
            e.get("first_blood_tick")
            for e in entries
            if e.get("first_blood_tick") is not None
        ]

        summary[model] = {
            "games": len(entries),
            "avg_game_length_ticks": avg([float(t) for t in ticks]),
            "avg_invalid_order_rate": avg(invalid_rates),
            "avg_army_entropy": avg(entropy),
            "comeback_wins": sum(comebacks),
            "avg_first_blood_tick": avg([float(x) for x in first_blood]) if first_blood else None,
        }

    return summary


def write_report(
    report_dir: Path,
    tournament_id: int,
    tournament_name: str,
    elo: EloTable,
    games: List[Dict[str, Any]],
) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"tournament_{tournament_id}_{tournament_name}.txt"

    games_elo = [
        {
            "model_player1": g["model_player1"],
            "model_player2": g["model_player2"],
            "result": g["result"],
        }
        for g in games
    ]
    pairwise = pairwise_win_rates(games_elo)
    agg = aggregate_metrics(games)

    sections = [
        f"TextCraft Tournament Report: {tournament_name} (id={tournament_id})",
        f"Games played: {len(games)}",
        f"Total LLM cost (USD): ${total_llm_cost_usd(games):.6f}",
        "",
        "=== ELO Leaderboard ===",
        format_leaderboard(elo),
        "",
        "=== Pairwise Win Rates ===",
        format_pairwise_table(pairwise),
        "",
        "=== Aggregate Metrics ===",
        json.dumps(agg, indent=2),
    ]

    path.write_text("\n".join(sections), encoding="utf-8")

    json_path = report_dir / f"tournament_{tournament_id}_{tournament_name}.json"
    json_path.write_text(
        json.dumps(
            {
                "tournament_id": tournament_id,
                "name": tournament_name,
                **build_info(),
                "elo": {
                    m: {
                        "elo": r.elo,
                        "games": r.games_played,
                        "wins": r.wins,
                        "losses": r.losses,
                        "draws": r.draws,
                        "ci_low": r.ci_low,
                        "ci_high": r.ci_high,
                    }
                    for m, r in elo.ratings.items()
                },
                "pairwise": {str(k): v for k, v in pairwise.items()},
                "aggregate_metrics": agg,
                "total_cost_usd": total_llm_cost_usd(games),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path
