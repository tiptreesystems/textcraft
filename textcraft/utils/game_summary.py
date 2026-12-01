"""Write end-of-game summary artifacts for demo runs."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional, Tuple

from textcraft.agents.llm_agent import LLMAgent
from textcraft.engine.game import GameEngine


def llm_stats_dict(agent: LLMAgent) -> Dict[str, Any]:
    s = agent.stats
    return {
        "total_calls": s.total_calls,
        "prompt_tokens": s.total_prompt_tokens,
        "completion_tokens": s.total_completion_tokens,
        "total_tokens": s.total_tokens,
        "cost_usd": s.total_cost_usd,
        "output_limit_hits": s.output_limit_hits,
        "urge_action_requests": s.urge_action_requests,
        "urge_action_successes": s.urge_action_successes,
        "urge_action_failures": s.urge_action_failures,
    }


def format_llm_stats_block(label: str, agent: LLMAgent) -> str:
    s = agent.stats
    return (
        f"\n--- {label} Stats ---\n"
        f"Total calls:       {s.total_calls}\n"
        f"Prompt tokens:     {s.total_prompt_tokens}\n"
        f"Completion tokens: {s.total_completion_tokens}\n"
        f"Total tokens:      {s.total_tokens}\n"
        f"Cost (USD):        ${s.total_cost_usd:.10f}"
    )


def format_1v1_result(
    engine: GameEngine,
    *,
    label1: str,
    label2: str,
    max_ticks: int,
) -> str:
    state = engine.state
    if state.game_over:
        if state.winner:
            winner_label = label1 if state.winner == 1 else label2
            return (
                f"GAME OVER — Player {state.winner} ({winner_label}) wins "
                f"at tick {state.tick}!"
            )
        return f"DRAW at tick {state.tick}"
    return f"Game still running after {max_ticks} ticks"


def format_2v2_result(
    engine: GameEngine,
    *,
    team1_label: str,
    team2_label: str,
    max_ticks: int,
) -> str:
    state = engine.state
    if state.game_over:
        if state.winning_team:
            winners = team1_label if state.winning_team == 1 else team2_label
            return (
                f"GAME OVER — Team {state.winning_team} ({winners}) wins "
                f"at tick {state.tick}!"
            )
        return f"DRAW at tick {state.tick}"
    return f"Game still running after {max_ticks} ticks"


def build_summary_text(
    *,
    result_line: str,
    replay_html_path: Optional[str] = None,
    llm_agents: Optional[Dict[int, Tuple[str, LLMAgent]]] = None,
) -> str:
    lines = [result_line]
    if replay_html_path:
        lines.append(f"Replay saved to: {os.path.abspath(replay_html_path)}")
    for pid in sorted((llm_agents or {}).keys()):
        label, agent = llm_agents[pid]
        lines.append(format_llm_stats_block(f"P{pid} {label}", agent))
    return "\n".join(lines) + "\n"


def write_game_summary(
    log_dir: str,
    *,
    engine: GameEngine,
    result_line: str,
    replay_html_path: Optional[str] = None,
    replay_json_path: Optional[str] = None,
    llm_agents: Optional[Dict[int, Tuple[str, LLMAgent]]] = None,
) -> str:
    """Write summary.txt and summary.json; return path to summary.txt."""
    os.makedirs(log_dir, exist_ok=True)
    llm_agents = llm_agents or {}
    summary_text = build_summary_text(
        result_line=result_line,
        replay_html_path=replay_html_path,
        llm_agents=llm_agents,
    )
    txt_path = os.path.join(log_dir, "summary.txt")
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(summary_text)

    state = engine.state
    payload: Dict[str, Any] = {
        "result_line": result_line,
        "game_over": state.game_over,
        "final_tick": state.tick,
        "winner": state.winner,
        "winning_team": state.winning_team,
        "replay_html_path": os.path.abspath(replay_html_path) if replay_html_path else None,
        "replay_json_path": os.path.abspath(replay_json_path) if replay_json_path else None,
        "llm_stats": {
            f"p{pid}": {"label": label, **llm_stats_dict(agent)}
            for pid, (label, agent) in sorted(llm_agents.items())
        },
    }
    json_path = os.path.join(log_dir, "summary.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
        f.write("\n")
    return txt_path
