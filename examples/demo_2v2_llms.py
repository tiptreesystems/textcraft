"""Run TextCraft 2v2 or 2v1 team games between LLM agents and/or scripted bots."""

from __future__ import annotations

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
from textcraft.engine.conversation import (
    active_team_chat_teams_from_specs,
    requested_conversation_teams,
    team_chat_enabled_for_player,
)
from textcraft.engine.game import initialize_game
from textcraft.engine.turn_manager import TurnManager
from textcraft.utils.game_summary import (
    format_2v2_result,
    format_llm_stats_block,
    write_game_summary,
)
from textcraft.replay import (
    capture_config,
    capture_conversation,
    capture_map,
    capture_tick,
    extract_conversation_from_call_logs,
    generate_html,
)

_VACANT_SENTINELS = frozenset({"", "none", "-", "null", "vacant"})


def _is_vacant_spec(spec: str | None) -> bool:
    if spec is None:
        return True
    return str(spec).strip().lower() in _VACANT_SENTINELS


def _slot_player_id(slot: int, swap_sides: bool) -> int:
    if not swap_sides:
        return slot
    return {1: 3, 2: 4, 3: 1, 4: 2}[slot]


def _team_for_player(player_id: int, teams: list[list[int]]) -> int:
    for idx, members in enumerate(teams, start=1):
        if player_id in members:
            return idx
    return 1 if player_id <= 2 else 2


def _ally_pid(player_id: int, teams: list[list[int]], occupied: set[int]) -> int | None:
    for members in teams:
        if player_id in members:
            others = [m for m in members if m != player_id and m in occupied]
            return others[0] if others else None
    return None


def _make_agent(
    name: str,
    player_id: int,
    args,
    *,
    map_data: dict,
    teams: list[list[int]],
    ally_label: str | None,
    opponent_labels: list[str],
    enable_team_chat: bool = False,
    all_labels: dict[int, str] | None = None,
    shared_ally_observations: bool = True,
    team_mode: bool = True,
):
    if is_scripted_agent_name(name):
        agent = make_scripted_agent(name, seed=player_id)
        return agent, agent.__class__.__name__

    log_dir = None
    if args.log_dir:
        log_dir = os.path.join(args.log_dir, f"p{player_id}")

    size = map_data.get("size") or []
    map_w, map_h = (size[0], size[1]) if len(size) >= 2 else (None, None)
    start_positions = {
        idx + 1: tuple(pos)
        for idx, pos in enumerate(map_data.get("start_positions", []))
    }
    team_player_labels: dict[int, str] = {}
    if all_labels:
        my_team = _team_for_player(player_id, teams)
        team_player_labels = {
            p: all_labels[p]
            for p in all_labels
            if _team_for_player(p, teams) == my_team
        }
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
        team_mode=team_mode,
        shared_ally_observations=shared_ally_observations,
        player_id=player_id,
        ally_label=ally_label if team_mode else None,
        opponent_labels=opponent_labels,
        anonymous=args.anonymous,
        enable_team_chat=enable_team_chat and team_mode,
        conversation_history_window=max(1, args.conversation_window),
        team_player_labels=team_player_labels,
        swap_sides=args.swap_sides,
        player_start_positions=start_positions,
        teams=teams,
    )
    return LLMAgent(config), name


def _print_llm_stats(label, agent):
    print(format_llm_stats_block(label, agent))


def main():
    parser = argparse.ArgumentParser(
        description="TextCraft: 2v2 (or 2v1) LLM and bot games"
    )
    bot_names = ", ".join(scripted_agent_names())
    parser.add_argument(
        "--player1",
        default="random",
        help=f"Team 1 top-left (slot 1): LLM model, bot ({bot_names}), or 'none' to vacate",
    )
    parser.add_argument(
        "--player2",
        default="random",
        help="Team 1 bottom-left (slot 2); use 'none' to vacate for 2v1",
    )
    parser.add_argument("--player3", default="random", help="Team 2 top-right (slot 3)")
    parser.add_argument("--player4", default="random", help="Team 2 bottom-right (slot 4)")
    parser.add_argument("--swap-sides", action="store_true", help="Swap teams to opposite map sides")
    parser.add_argument("--anonymous", action=argparse.BooleanOptionalAction, default=True,
                        help="Hide opponent model names in LLM prompts; --no-anonymous shows them")
    parser.add_argument(
        "--conversation",
        choices=["both", "team1", "team2"],
        default=None,
        help=(
            "Enable private team chat for LLM teammates: "
            "team1, team2, or both (requires both slots on that team to be LLMs; default: off)"
        ),
    )
    parser.add_argument("--conversation-window", type=int, default=1, help="Team chat history window in ticks (default: 1)")
    parser.add_argument("--history-window", type=int, default=1, help="LLM observation history window (default: 1)")
    parser.add_argument(
        "--order-history-window",
        type=int,
        default=0,
        help="Order recap length in ticks (default: 0; disabled)",
    )
    parser.add_argument("--ticks", type=int, default=200)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--no-temperature", action="store_true")
    parser.add_argument(
        "--prompt-cache-mode",
        choices=["off", "auto", "force"],
        default="auto",
        help="LiteLLM prompt caching via cache_control (default: auto)",
    )
    parser.add_argument("--no-scratchpad", action="store_true")
    parser.add_argument(
        "--no-memory",
        action="store_true",
        help="Omit MEMORY section from observations for all players",
    )
    parser.add_argument(
        "--no-team1-shared-obs",
        action="store_true",
        help="Team 1: private ally vision (no ALLY sections; ally only in LIVE INTEL when visible)",
    )
    parser.add_argument(
        "--no-team2-shared-obs",
        action="store_true",
        help="Team 2: private ally vision",
    )
    parser.add_argument("--scratchpad-chars", type=int, default=2000)
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--api-base", default=None)
    parser.add_argument("--log-dir", default=None)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--live-port", type=int, default=8765)
    parser.add_argument("--map", default="simple_4p", help="4-player map from maps/pool/ (default: simple_4p)")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    pool_dir = files("textcraft").joinpath("maps/pool")
    map_path = pool_dir.joinpath(f"{args.map}.json")
    if not os.path.exists(map_path):
        available = sorted(f.replace(".json", "") for f in os.listdir(pool_dir) if f.endswith(".json"))
        print(f"Error: map '{args.map}' not found. Available: {', '.join(available)}")
        sys.exit(1)

    with open(map_path) as f:
        map_data = json.load(f)

    if len(map_data.get("start_positions", [])) < 4:
        print(f"Error: map '{args.map}' is not a 4-player map.")
        sys.exit(1)

    map_teams = map_data.get("teams") or [[1, 2], [3, 4]]
    slot_specs = {
        1: args.player1,
        2: args.player2,
        3: args.player3,
        4: args.player4,
    }
    # Map CLI slots → engine player ids (respect swap-sides).
    filled_slots = {
        slot: spec for slot, spec in slot_specs.items() if not _is_vacant_spec(spec)
    }
    if len(filled_slots) not in (3, 4):
        print(
            f"Error: need 3 seats (2v1) or 4 seats (2v2); got {len(filled_slots)} "
            f"(use 'none' to vacate a seat)."
        )
        sys.exit(1)

    occupied_player_ids = {
        _slot_player_id(slot, args.swap_sides) for slot in filled_slots
    }
    # After swap, map team membership still uses engine player ids from map JSON.
    shared_ally_observations = {
        1: not args.no_team1_shared_obs,
        2: not args.no_team2_shared_obs,
    }

    engine = initialize_game(
        map_data,
        seed=args.seed,
        occupied_player_ids=occupied_player_ids,
        shared_ally_observations=shared_ally_observations,
    )
    # Effective teams after vacant seats removed.
    teams: list[list[int]] = []
    team_ids_seen: set[int] = set()
    for p in sorted(engine.state.players, key=lambda x: x.id):
        if p.team_id not in team_ids_seen:
            team_ids_seen.add(p.team_id)
            members = [
                q.id for q in engine.state.players if q.team_id == p.team_id
            ]
            teams.append(sorted(members))
    # Prefer map team order when possible.
    if map_teams:
        remapped = []
        for team in map_teams:
            members = [pid for pid in team if pid in occupied_player_ids]
            if members:
                remapped.append(members)
        if remapped:
            teams = remapped

    labels: dict[int, str] = {}
    agents = {}
    slot_to_pid = {
        slot: _slot_player_id(slot, args.swap_sides) for slot in filled_slots
    }

    for slot, spec in filled_slots.items():
        pid = slot_to_pid[slot]
        if is_scripted_agent_name(spec):
            labels[pid] = make_scripted_agent(spec, seed=pid).__class__.__name__
        else:
            labels[pid] = spec

    player_specs = {slot_to_pid[slot]: spec for slot, spec in filled_slots.items()}
    team_chat_teams = active_team_chat_teams_from_specs(
        args.conversation,
        player_specs,
        teams=teams,
        is_scripted_name=is_scripted_agent_name,
    )

    for slot, spec in filled_slots.items():
        pid = slot_to_pid[slot]
        team_num = _team_for_player(pid, teams)
        ally = _ally_pid(pid, teams, occupied_player_ids)
        team_mode = ally is not None  # solo 2v1 seat uses 1v1 prompt
        share = shared_ally_observations.get(team_num, True)
        ally_label = None if args.anonymous or ally is None else labels.get(ally)
        opponent_labels = []
        if not args.anonymous:
            opponent_labels = [
                labels[p]
                for p in sorted(labels)
                if _team_for_player(p, teams) != team_num
            ]
        chat_enabled = (
            team_mode
            and team_chat_enabled_for_player(pid, team_chat_teams, teams=teams)
        )
        agent, label = _make_agent(
            spec,
            pid,
            args,
            map_data=map_data,
            teams=teams,
            ally_label=ally_label,
            opponent_labels=opponent_labels,
            enable_team_chat=chat_enabled,
            all_labels=labels,
            shared_ally_observations=share,
            team_mode=team_mode,
        )
        agents[pid] = agent
        labels[pid] = label

    tm = TurnManager(
        engine,
        agents,
        team_chat_teams=team_chat_teams,
        conversation_history_window=args.conversation_window,
        player_labels=labels,
        anonymous=args.anonymous,
    )

    def _team_label(team_idx: int) -> str:
        members = teams[team_idx] if team_idx < len(teams) else []
        return " + ".join(labels[pid] for pid in members if pid in labels)

    team1_label = _team_label(0)
    team2_label = _team_label(1)
    mode = "2v1" if len(occupied_player_ids) == 3 else "2v2"
    print(f"=== TextCraft {mode}: Team 1 ({team1_label}) vs Team 2 ({team2_label}) ===")
    print(f"Map: {map_data['name']} | Max ticks: {args.ticks}")
    print(
        f"Ally vision: Team1={'shared' if shared_ally_observations[1] else 'private'} | "
        f"Team2={'shared' if shared_ally_observations[2] else 'private'}"
    )
    if args.swap_sides:
        print("Sides swapped — slot agents control opposite map corners.")
    if args.conversation:
        requested = requested_conversation_teams(args.conversation)
        for team_num in sorted(requested):
            status = "on" if team_num in team_chat_teams else "off (needs two LLM teammates)"
            print(f"Team {team_num} chat: {status}")
        if team_chat_teams:
            print(
                f"Active chat teams: {sorted(team_chat_teams)} "
                f"(window {args.conversation_window})"
            )
    else:
        print("Team chat: off")
    if any(isinstance(a, LLMAgent) for a in agents.values()):
        print(f"Prompt cache: {args.prompt_cache_mode}")
    print()

    map_info = capture_map(engine.state.map)
    config = capture_config()
    tick_snapshots = [capture_tick(engine.state)]

    live_server = None
    if args.live:
        from textcraft.rendering.live_server import LiveServer

        live_server = LiveServer(port=args.live_port)
        live_server.set_map(map_info, config)
        url = live_server.start(open_browser=True)
        print(f"Live viewer: {url}")
        live_server.push_tick(tick_snapshots[0])

    game_log_file = None
    if args.log_dir:
        os.makedirs(args.log_dir, exist_ok=True)
        game_log_file = open(os.path.join(args.log_dir, "game_log.jsonl"), "w")

    llm_agents = {pid: (labels[pid], a) for pid, a in agents.items() if isinstance(a, LLMAgent)}

    for _ in range(args.ticks):
        if engine.state.game_over:
            break

        tm.play_tick()
        snapshot = capture_tick(engine.state, orders=tm.last_tick_orders)
        tick_snapshots.append(snapshot)
        if live_server:
            live_server.push_tick(snapshot)

        parts = []
        for p in sorted(engine.state.players, key=lambda x: x.id):
            player = engine.state.get_player(p.id)
            units = len([u for u in player.units if not u.is_dead])
            structs = len([s for s in player.structures if not s.is_dead])
            parts.append(f"P{p.id}: {player.resources:4d}res {units}u {structs}s")
        print(f"Tick {engine.state.tick:3d} | " + " | ".join(parts))

        if game_log_file:
            entry = {
                "tick": engine.state.tick,
                "game_over": engine.state.game_over,
                "winner": engine.state.winner,
                "winning_team": engine.state.winning_team,
            }
            game_log_file.write(json.dumps(entry) + "\n")
            game_log_file.flush()

    if game_log_file:
        game_log_file.close()
    if live_server:
        live_server.signal_game_over()

    print()
    result_line = format_2v2_result(
        engine,
        team1_label=team1_label,
        team2_label=team2_label,
        max_ticks=args.ticks,
    )
    print(result_line)

    replay_html_path = None
    replay_json_path = None
    if args.log_dir:
        conversation = capture_conversation(
            tm.team_chat,
            team_chat_teams,
            args.conversation_window,
        )
        if conversation is None and args.conversation:
            conversation = extract_conversation_from_call_logs(
                args.log_dir,
                teams=teams,
                window=args.conversation_window,
            )
        # Serialize shared flags by team index matching `teams` list order.
        share_meta = {
            str(i + 1): bool(shared_ally_observations.get(i + 1, True))
            for i in range(len(teams))
        }
        replay_data = {
            "map": map_info,
            "config": config,
            "ticks": tick_snapshots,
            "player_names": {str(pid): labels[pid] for pid in labels},
            "teams": teams,
            "shared_ally_observations": share_meta,
            "conversation": conversation,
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

    for pid, (label, agent) in llm_agents.items():
        _print_llm_stats(f"P{pid} {label}", agent)


if __name__ == "__main__":
    main()
