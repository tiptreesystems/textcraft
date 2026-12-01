"""Run TextCraft 1v1 games between LLM agents and/or scripted bots."""

import argparse
import json
import os
import sys
from importlib.resources import files
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv()

from textcraft.agents.llm_agent import LLMAgent, LLMAgentConfig
from textcraft.agents.scripted import (
    is_scripted_agent_name,
    make_scripted_agent,
    scripted_agent_names,
)
from textcraft.engine.game import initialize_game
from textcraft.engine.turn_manager import TurnManager
from textcraft.utils.game_summary import (
    format_1v1_result,
    format_llm_stats_block,
    write_game_summary,
)
from textcraft.replay import capture_tick, capture_map, capture_config, generate_html


def _make_agent(name, player_id, args, *, map_data: dict, opponent_spec: str | None = None):
    """Create an agent from a player spec string.

    Returns (agent, label) where label is a human-readable name.
    """
    if is_scripted_agent_name(name):
        agent = make_scripted_agent(name, seed=player_id)
        return agent, agent.__class__.__name__

    # Treat as LLM model name
    log_dir = None
    if args.log_dir:
        log_dir = os.path.join(args.log_dir, f"p{player_id}")

    opponent_labels: list[str] = []
    if opponent_spec and not args.anonymous:
        if is_scripted_agent_name(opponent_spec):
            opponent_labels = [
                make_scripted_agent(opponent_spec, seed=3 - player_id).__class__.__name__
            ]
        else:
            opponent_labels = [opponent_spec]

    size = map_data.get("size") or []
    map_w, map_h = (size[0], size[1]) if len(size) >= 2 else (None, None)
    config = LLMAgentConfig(
        model=name,
        api_key=args.api_key,
        api_base=args.api_base,
        temperature=None if args.no_temperature else args.temperature,
        history_window=max(1, args.history_window),
        order_history_window=max(0, args.order_history_window),
        enable_scratchpad=not args.no_scratchpad,
        enable_memory=not args.no_memory,
        scratchpad_char_cap=max(0, args.scratchpad_chars),
        log_dir=log_dir,
        prompt_cache_mode=args.prompt_cache_mode,
        map_name=map_data.get("name"),
        map_width=map_w,
        map_height=map_h,
        win_condition=map_data.get("win_condition"),
        max_ticks=args.ticks,
        player_id=player_id,
        opponent_labels=opponent_labels,
        anonymous=args.anonymous,
    )
    return LLMAgent(config), name


def _print_llm_stats(label, agent):
    """Print stats for an LLM agent."""
    print(format_llm_stats_block(label, agent))
    s = agent.stats
    print(f"Retries:           {s.retries}")
    print(f"Parse failures:    {s.parse_failures}")
    print(f"Skipped turns:     {s.skipped_turns}")
    if s.errors:
        print(f"Errors ({len(s.errors)}):")
        for err in s.errors[:5]:
            print(f"  - {err}")


def _agent_metadata(player_spec, label, agent):
    """Structured run metadata for one player."""
    is_llm = isinstance(agent, LLMAgent)
    data = {
        "spec": player_spec,
        "label": label,
        "type": "llm" if is_llm else "scripted",
    }
    if is_llm:
        data["model"] = agent.config.model
        data["scratchpad_enabled"] = agent.config.enable_scratchpad
        data["memory_enabled"] = agent.config.enable_memory
        data["scratchpad_char_cap"] = agent.config.scratchpad_char_cap
    return data


def _write_session_metadata(args, map_data, agent1, label1, agent2, label2):
    """Write once-per-run metadata for downstream log analysis."""
    if not args.log_dir:
        return
    metadata = {
        "players": {
            "p1": _agent_metadata(args.player1, label1, agent1),
            "p2": _agent_metadata(args.player2, label2, agent2),
        },
        "map": {
            "id": args.map,
            "name": map_data.get("name", args.map),
        },
        "seed": args.seed,
        "scratchpad": {
            "enabled": not args.no_scratchpad,
            "char_cap": max(0, args.scratchpad_chars),
        },
        "memory": {
            "enabled": not args.no_memory,
        },
        "history_window": max(1, args.history_window),
        "order_history_window": max(0, args.order_history_window),
    }
    metadata_path = os.path.join(args.log_dir, "metadata.json")
    with open(metadata_path, "w") as f:
        json.dump(metadata, f, indent=2)


def main():
    parser = argparse.ArgumentParser(description="TextCraft: LLM and bot games")
    bot_names = ", ".join(scripted_agent_names())
    player_help = f"Scripted bot ({bot_names}) or LiteLLM model route (default: %(default)s)"
    parser.add_argument("--player1", default="random", help=player_help)
    parser.add_argument("--player2", default="random", help=player_help)
    parser.add_argument("--ticks", type=int, default=150, help="Max ticks to play (default: %(default)s)")
    parser.add_argument("--temperature", type=float, default=1.0, help="LLM temperature (default: 1.0)")
    parser.add_argument(
        "--no-temperature",
        action="store_true",
        help="Do not send temperature (required for some Vertex Claude Opus models)",
    )
    parser.add_argument(
        "--prompt-cache-mode",
        choices=["off", "auto", "force"],
        default="auto",
        help="LiteLLM prompt caching via cache_control (default: auto)",
    )
    parser.add_argument("--history-window", type=int, default=1, help="LLM observation history window (default: 1)")
    parser.add_argument(
        "--order-history-window",
        type=int,
        default=0,
        help="Order recap length in ticks (default: 0; disabled)",
    )
    parser.add_argument("--no-scratchpad", action="store_true", help="Disable persistent LLM scratchpad")
    parser.add_argument(
        "--no-memory",
        action="store_true",
        help="Omit MEMORY section from observations for all players",
    )
    parser.add_argument("--scratchpad-chars", type=int, default=2000, help="Scratchpad character cap (default: 2000)")
    parser.add_argument("--api-key", default=None, help="API key (or set via env var)")
    parser.add_argument("--api-base", default=None, help="API base URL")
    parser.add_argument("--log-dir", default="logs/1v1", help="Directory to dump per-call JSON logs")
    parser.add_argument("--live", action="store_true", help="Open live viewer in browser")
    parser.add_argument("--live-port", type=int, default=8765, help="Port for live viewer (default: 8765)")
    parser.add_argument("--anonymous", action=argparse.BooleanOptionalAction, default=True,
                        help="Hide opponent model names in LLM prompts; --no-anonymous shows them")
    parser.add_argument("--map", default="simple_2p", help="Map name (without .json) from maps/pool/ (default: simple_2p)")
    parser.add_argument("--seed", type=int, default=42, help="RNG seed (default: 42)")
    parser.add_argument(
        "--player-relative-coordinates",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Show each LLM the map in its own frame (P2 rotated 180°) and convert its orders back to world coordinates (default: on; disable with --no-player-relative-coordinates)",
    )
    args = parser.parse_args()

    pool_dir = files("textcraft").joinpath("maps/pool")
    map_path = pool_dir.joinpath(f"{args.map}.json")
    if not os.path.exists(map_path):
        available = [f.replace(".json", "") for f in os.listdir(pool_dir) if f.endswith(".json")]
        print(f"Error: map '{args.map}' not found. Available maps: {', '.join(sorted(available))}")
        sys.exit(1)
    with open(map_path) as f:
        map_data = json.load(f)

    engine = initialize_game(map_data, seed=args.seed)

    agent1, label1 = _make_agent(
        args.player1, 1, args, map_data=map_data, opponent_spec=args.player2
    )
    agent2, label2 = _make_agent(
        args.player2, 2, args, map_data=map_data, opponent_spec=args.player1
    )

    tm = TurnManager(
        engine,
        {1: agent1, 2: agent2},
        player_relative_coordinates=args.player_relative_coordinates,
    )

    print(f"=== TextCraft: {label1} vs {label2} ===")
    print(f"Map: {map_data['name']} | Max ticks: {args.ticks}")
    if any(isinstance(a, LLMAgent) for a in (agent1, agent2)):
        scratchpad_status = "off" if args.no_scratchpad else f"on ({max(0, args.scratchpad_chars)} chars)"
        print(
            f"History window: {max(1, args.history_window)} | "
            f"Order history window: {max(0, args.order_history_window)} | "
            f"Scratchpad: {scratchpad_status} | "
            f"Prompt cache: {args.prompt_cache_mode}"
        )
    print()

    # Capture replay snapshots
    map_info = capture_map(engine.state.map)
    config = capture_config()
    tick_snapshots = [capture_tick(engine.state)]

    # Live viewer
    live_server = None
    if args.live:
        from textcraft.rendering.live_server import LiveServer
        live_server = LiveServer(port=args.live_port)
        live_server.set_map(map_info, config)
        url = live_server.start(open_browser=True)
        print(f"Live viewer: {url}")
        print()
        # Push initial state (tick 0)
        live_server.push_tick(tick_snapshots[0])

    # Streaming game log (one JSON line per tick, appended in real-time)
    game_log_file = None
    if args.log_dir:
        os.makedirs(args.log_dir, exist_ok=True)
        game_log_file = open(os.path.join(args.log_dir, "game_log.jsonl"), "w")

    # Collect LLM agents for stats tracking
    llm_agents = {}
    if isinstance(agent1, LLMAgent):
        llm_agents[1] = (label1, agent1)
    if isinstance(agent2, LLMAgent):
        llm_agents[2] = (label2, agent2)

    _write_session_metadata(args, map_data, agent1, label1, agent2, label2)

    for tick in range(args.ticks):
        if engine.state.game_over:
            break

        tm.play_tick()
        snapshot = capture_tick(engine.state, orders=tm.last_tick_orders)
        tick_snapshots.append(snapshot)

        if live_server:
            live_server.push_tick(snapshot)

        p1 = engine.state.get_player(1)
        p2 = engine.state.get_player(2)
        units_1 = len([u for u in p1.units if not u.is_dead])
        units_2 = len([u for u in p2.units if not u.is_dead])
        structs_1 = len([s for s in p1.structures if not s.is_dead])
        structs_2 = len([s for s in p2.structures if not s.is_dead])

        calls_str = " | ".join(
            f"P{pid} calls: {a.stats.total_calls} ${a.stats.total_cost_usd:.6f}"
            for pid, (_, a) in llm_agents.items()
        )

        tick_line = (
            f"Tick {engine.state.tick:3d} | "
            f"P1: {p1.resources:4d}res {units_1}u {structs_1}s | "
            f"P2: {p2.resources:4d}res {units_2}u {structs_2}s"
        )
        if calls_str:
            tick_line += f" | {calls_str}"
        print(tick_line)

        if game_log_file:
            log_entry = {
                "tick": engine.state.tick,
                "p1": {"resources": p1.resources, "units": units_1, "structures": structs_1},
                "p2": {"resources": p2.resources, "units": units_2, "structures": structs_2},
                "game_over": engine.state.game_over,
                "winner": engine.state.winner,
            }
            for pid, (_, a) in llm_agents.items():
                log_entry[f"p{pid}_llm_calls"] = a.stats.total_calls
                log_entry[f"p{pid}_prompt_tokens"] = a.stats.total_prompt_tokens
                log_entry[f"p{pid}_completion_tokens"] = a.stats.total_completion_tokens
                log_entry[f"p{pid}_cost_usd"] = a.stats.total_cost_usd
                log_entry[f"p{pid}_scratchpad"] = a.last_scratchpad_event
            game_log_file.write(json.dumps(log_entry) + "\n")
            game_log_file.flush()

    if game_log_file:
        game_log_file.close()

    if live_server:
        live_server.signal_game_over()

    # Final result
    print()
    result_line = format_1v1_result(
        engine, label1=label1, label2=label2, max_ticks=args.ticks
    )
    print(result_line)

    replay_html_path = None
    replay_json_path = None
    if args.log_dir:
        replay_data = {
            "map": map_info,
            "config": config,
            "ticks": tick_snapshots,
            "player_names": {1: label1, 2: label2},
        }
        replay_json_path = os.path.join(args.log_dir, "replay.json")
        with open(replay_json_path, "w") as f:
            json.dump(replay_data, f, separators=(",", ":"))
        replay_html_path = os.path.join(args.log_dir, "replay.html")
        generate_html(replay_data, replay_html_path)
        print(f"Replay saved to: {os.path.abspath(replay_html_path)}")

        summary_path = write_game_summary(
            args.log_dir,
            engine=engine,
            result_line=result_line,
            replay_html_path=replay_html_path,
            replay_json_path=replay_json_path,
            llm_agents=llm_agents,
        )
        print(f"Summary saved to: {os.path.abspath(summary_path)}")

    # Stats
    for pid, (label, agent) in llm_agents.items():
        _print_llm_stats(f"P{pid} {label}", agent)


if __name__ == "__main__":
    main()
