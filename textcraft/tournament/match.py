"""Single-match execution for tournaments."""

from __future__ import annotations

import logging
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from pydantic import BaseModel

from textcraft.agents.base import Agent, ScriptedAgent
from textcraft.agents.llm_agent import LLMAgent, LLMAgentConfig
from textcraft.agents.scripted import is_scripted_agent_name, make_scripted_agent
from textcraft.engine.game import GameEngine, initialize_game
from textcraft.engine.turn_manager import TurnManager
from textcraft.tournament.config import MAPS_DIR, MatchConfig
from textcraft.tournament.metrics import MetricsTracker
from textcraft.tournament.players import PlayerMatchSettings, resolve_player_settings
from textcraft.skills.handbook import ResolvedSkillPrompt, resolve_skill_prompt_ref


logger = logging.getLogger(__name__)


class GameResult(BaseModel):
    """Outcome and metrics for one completed game."""

    map_name: str
    seed: int
    model_player1: str
    model_player2: str
    winner: Optional[int]  # 1, 2, or None for draw (player id in 1v1; representative in 2v2)
    result: str  # p1_win | p2_win | draw (p1 = model_player1 seat / left team)
    final_tick: int
    draw: bool
    metrics: Dict[str, Any]
    tick_log: List[Dict[str, Any]] = []
    replay_dir: Optional[str] = None
    replay_json_path: Optional[str] = None
    replay_html_path: Optional[str] = None
    # 2v2 team fields (optional; model_player1/2 hold team ids when set)
    team1_id: Optional[str] = None
    team2_id: Optional[str] = None
    winning_team: Optional[int] = None  # map team_id 1 or 2


def load_map_data(map_name: str) -> Dict[str, Any]:
    path = MAPS_DIR / f"{map_name}.json"
    if not path.exists():
        available = sorted(p.stem for p in MAPS_DIR.glob("*.json"))
        raise FileNotFoundError(
            f"Map '{map_name}' not found. Available: {', '.join(available)}"
        )
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# Legacy tournament aliases for multiple RandomBot slots in one pool.
_SCRIPTED_SEED_OFFSETS: dict[str, int] = {
    "random": 0,
    "random_a": 1,
    "random_b": 2,
    "random_c": 3,
    "random_d": 4,
}


def _resolve_scripted_model(model: str) -> tuple[str, int] | None:
    """Return (registry bot name, seed offset) if *model* is a scripted bot."""
    key = model.lower()
    if key in _SCRIPTED_SEED_OFFSETS:
        return "random", _SCRIPTED_SEED_OFFSETS[key]
    if is_scripted_agent_name(key):
        return key, 0
    if "_" in key:
        base, suffix = key.rsplit("_", 1)
        if len(suffix) == 1 and suffix.isalpha() and is_scripted_agent_name(base):
            return base, ord(suffix) - ord("a") + 1
    return None


def _display_label_for_model(model: str) -> str:
    """Human-readable opponent label: scripted class name or LiteLLM model id."""
    resolved = _resolve_scripted_model(model)
    if resolved is not None:
        bot_name, _offset = resolved
        return make_scripted_agent(bot_name, seed=0).__class__.__name__
    return model


def _hides_names(player: PlayerMatchSettings, config: MatchConfig) -> bool:
    """Whether this seat's prompts hide model names.

    An explicit seat setting (players file or tournament flag, via resolve_player_settings)
    wins; otherwise MatchConfig.anonymous (default on) decides.
    """
    if "anonymous" in player.model_fields_set:
        return player.anonymous
    return config.anonymous


def make_agent(
    player: PlayerMatchSettings,
    seat: int,
    config: MatchConfig,
    *,
    opponent: Optional[PlayerMatchSettings] = None,
    team_mode: bool = False,
    shared_ally_observations: bool = True,
    ally_label: Optional[str] = None,
    opponent_labels: Optional[List[str]] = None,
    teams: Optional[List[List[int]]] = None,
    team_player_labels: Optional[Dict[int, str]] = None,
    player_start_positions: Optional[Dict[int, Tuple[int, int]]] = None,
    enable_team_chat: bool = False,
) -> Tuple[Union[Agent, ScriptedAgent], str]:
    model = player.model
    resolved = _resolve_scripted_model(model)
    if resolved is not None:
        bot_name, offset = resolved
        match_seed = config.seed if config.seed is not None else 42
        return make_scripted_agent(bot_name, seed=match_seed + offset), player.player_id

    log_dir = None
    if config.log_dir:
        log_dir = str(Path(config.log_dir) / f"p{seat}")

    skill_prompt = _skill_prompt_for_player(config, seat)

    labels: List[str] = []
    anonymous = _hides_names(player, config)
    if opponent_labels is not None:
        labels = list(opponent_labels)
    elif opponent is not None and not anonymous:
        labels = [_display_label_for_model(opponent.model)]

    # Load map metadata for dynamic system prompt append
    map_data = load_map_data(config.map_name)
    size = map_data.get("size") or []
    map_w, map_h = (size[0], size[1]) if len(size) >= 2 else (None, None)
    agent_config = LLMAgentConfig(
        model=model,
        temperature=player.temperature,
        max_tokens=player.max_tokens,
        output_token_limit_param=player.output_token_limit_param,
        urge_action_max_tokens=player.urge_action_max_tokens,
        timeout=config.tick_timeout,
        history_window=player.history_window,
        order_history_window=player.order_history_window,
        enable_scratchpad=player.enable_scratchpad,
        enable_memory=player.enable_memory,
        scratchpad_char_cap=player.scratchpad_char_cap,
        log_dir=log_dir,
        max_retries=player.max_retries,
        retry_initial_seconds=config.retry_initial_seconds,
        retry_max_time=config.retry_max_time,
        max_turn_time=player.max_turn_time,
        prompt_cache_mode=player.prompt_cache_mode,
        handicap=player.handicap,
        handicap_period=player.handicap_period,
        skill_handbook_text=skill_prompt.text if skill_prompt else None,
        skill_handbook_generation=skill_prompt.generation if skill_prompt else None,
        skill_lineage_id=skill_prompt.lineage_id if skill_prompt else None,
        map_name=map_data.get("name"),
        map_width=map_w,
        map_height=map_h,
        win_condition=map_data.get("win_condition"),
        max_ticks=config.max_ticks,
        end_when_no_win_possible=config.end_when_no_win_possible,
        player_id=seat,
        opponent_labels=labels,
        anonymous=anonymous,
        litellm_extras=player.litellm_extras,
        team_mode=team_mode,
        shared_ally_observations=shared_ally_observations,
        ally_label=ally_label if not anonymous else None,
        enable_team_chat=enable_team_chat and team_mode,
        conversation_history_window=(
            player.conversation_history_window
            if "conversation_history_window" in player.model_fields_set
            else config.conversation_history_window
        ),
        teams=teams or [],
        team_player_labels=team_player_labels or {},
        swap_sides=config.swap_sides,
        player_start_positions=player_start_positions or {},
    )
    return LLMAgent(agent_config), player.player_id


def _skill_prompt_for_player(
    config: MatchConfig,
    player_id: int,
) -> ResolvedSkillPrompt | None:
    ref = config.skills_p1 if player_id == 1 else config.skills_p2
    return resolve_skill_prompt_ref(ref)


def _llm_skill_metadata(agent: Union[Agent, ScriptedAgent]) -> Dict[str, Any]:
    if not isinstance(agent, LLMAgent):
        return {
            "skill_md": None,
            "handbook_generation": None,
            "skill_lineage_id": None,
        }
    return {
        "skill_md": agent.config.skill_handbook_text,
        "handbook_generation": agent.config.skill_handbook_generation,
        "skill_lineage_id": agent.config.skill_lineage_id,
    }


def _attach_agent_tick_metadata(
    snapshot: Dict[str, Any],
    agents: Dict[int, Union[Agent, ScriptedAgent]],
) -> Dict[str, Any]:
    for pid, agent in agents.items():
        if isinstance(agent, LLMAgent):
            snapshot[f"p{pid}_scratchpad"] = agent.last_scratchpad_event
    return snapshot


def _replay_error(
    exc: Exception,
    *,
    stage: str,
    tick: int | None = None,
) -> Dict[str, Any]:
    """Return a compact, JSON-safe diagnostic for a replay-only failure."""

    error: Dict[str, Any] = {
        "type": (
            "ReplayCaptureError"
            if stage.endswith("_capture")
            else "ReplayWriteError"
        ),
        "stage": stage,
        "cause_type": type(exc).__name__,
        "message": str(exc),
    }
    if tick is not None:
        error["tick"] = tick
    return error


def _capture_replay_tick(
    state: Any,
    agents: Dict[int, Union[Agent, ScriptedAgent]],
    replay_errors: List[Dict[str, Any]],
    *,
    orders: Optional[Dict[int, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Capture one replay tick without allowing replay code to stop a game."""

    from textcraft.replay import capture_tick

    try:
        return _attach_agent_tick_metadata(
            capture_tick(state, orders=orders),
            agents,
        )
    except Exception as exc:
        error = _replay_error(exc, stage="tick_capture", tick=state.tick)
        replay_errors.append(error)
        logger.exception(
            "Replay tick capture failed at tick %s; storing a degraded snapshot",
            state.tick,
        )
        # Retain the normal structural keys so replay viewers can skip over the
        # failed enrichment tick instead of crashing on missing collections.
        return {
            "tick": state.tick,
            "players": [],
            "orbital_strikes": [],
            "resource_nodes": [],
            "game_over": state.game_over,
            "winner": state.winner,
            "winning_team": state.winning_team,
            "replay_errors": [error],
        }


def _end_if_no_win_possible(state: Any, max_ticks: int) -> None:
    """End the match as a draw once no side can lose all its Command Centers before max_ticks."""
    from textcraft.engine.dead_game import win_still_possible

    ticks_left = max_ticks - state.tick
    if state.game_over or ticks_left <= 0:
        return
    if not win_still_possible(state, ticks_left):
        state.game_over = True
        state.winner = None
        state.winning_team = None
        state.end_reason = "no_win_possible"


def _capture_replay_header(
    state: Any,
    replay_errors: List[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Capture replay map/config metadata with safe fallbacks."""

    from textcraft.replay import capture_config, capture_map

    try:
        map_info = capture_map(state.map)
    except Exception as exc:
        error = _replay_error(exc, stage="map_capture", tick=state.tick)
        replay_errors.append(error)
        logger.exception("Replay map capture failed; using minimal map metadata")
        map_info = {}

    try:
        replay_config = capture_config()
    except Exception as exc:
        error = _replay_error(exc, stage="config_capture", tick=state.tick)
        replay_errors.append(error)
        logger.exception("Replay config capture failed; using empty replay config")
        replay_config = {}

    return map_info, replay_config


def _save_replay_best_effort(
    replay_data: Dict[str, Any],
    directory: str | Path,
    replay_errors: List[Dict[str, Any]],
    *,
    include_html: bool = True,
) -> Tuple[Optional[str], Optional[str], str]:
    """Save JSON and HTML independently, returning paths and replay status."""

    from textcraft.tournament.replay import save_replay_html, save_replay_json

    meta = replay_data.setdefault("meta", {})
    initial_status = "degraded" if replay_errors else "complete"
    meta["replay_status"] = initial_status
    replay_data["replay_errors"] = replay_errors

    json_path: Optional[Path] = None
    html_path: Optional[Path] = None
    json_error_count: Optional[int] = None

    try:
        json_path = save_replay_json(replay_data, directory)
        json_error_count = len(replay_errors)
    except Exception as exc:
        replay_errors.append(_replay_error(exc, stage="json_write"))
        logger.exception("Replay JSON write failed; game result will still be kept")

    # If JSON failed, ensure the independently generated HTML records that the
    # replay is already degraded before it embeds replay_data.
    if replay_errors:
        meta["replay_status"] = "degraded"
    if include_html:
        try:
            html_path = save_replay_html(replay_data, directory)
        except Exception as exc:
            replay_errors.append(_replay_error(exc, stage="html_write"))
            logger.exception("Replay HTML write failed; game result will still be kept")

    if json_path is None and html_path is None:
        status = "unavailable"
    elif replay_errors:
        status = "degraded"
    else:
        status = "complete"
    meta["replay_status"] = status

    # JSON is written before HTML. Rewrite it once if a later HTML failure
    # changed the status or added diagnostics.
    if json_path is not None and (
        status != initial_status
        or json_error_count is None
        or len(replay_errors) != json_error_count
    ):
        try:
            json_path = save_replay_json(replay_data, directory)
        except Exception as exc:
            replay_errors.append(_replay_error(exc, stage="json_status_update"))
            logger.exception(
                "Replay JSON status update failed; game result will still be kept"
            )

    return (
        str(json_path) if json_path is not None else None,
        str(html_path) if html_path is not None else None,
        status,
    )


def _play_tick_with_metrics(
    tm: TurnManager,
    metrics: MetricsTracker,
) -> None:
    """Run one tick and record metrics."""
    tm.play_tick()
    metrics.record_tick(tm.engine.state, orders=tm.last_tick_orders)


def _default_player_settings(player_id: str, config: MatchConfig) -> PlayerMatchSettings:
    return resolve_player_settings(
        player_id,
        players=None,
        history_window=config.history_window,
        enable_scratchpad=True,
        enable_memory=True,
        anonymous=config.anonymous,
        enable_team_chat=False,
        conversation_history_window=config.conversation_history_window,
        order_history_window=config.order_history_window,
        temperature=config.temperature,
        prompt_cache_mode=config.prompt_cache_mode,
        max_tokens=config.max_tokens,
        urge_action_max_tokens=config.urge_action_max_tokens,
        max_retries=config.max_retries,
        max_turn_time=config.max_turn_time,
    )


def run_match(
    model_p1: str,
    model_p2: str,
    config: MatchConfig,
    *,
    player_p1: Optional[PlayerMatchSettings] = None,
    player_p2: Optional[PlayerMatchSettings] = None,
) -> GameResult:
    """Run one game and return outcome + metrics."""
    p1 = player_p1 or _default_player_settings(model_p1, config)
    p2 = player_p2 or _default_player_settings(model_p2, config)

    map_data = load_map_data(config.map_name)
    seed = config.seed if config.seed is not None else 42

    engine: GameEngine = initialize_game(map_data, seed=seed)

    player_relative = config.player_relative_coordinates
    if player_relative and (
        len(engine.state.players) != 2 or engine.state.map.teams
    ):
        logging.getLogger(__name__).info(
            "player_relative_coordinates disabled for %s: only 2-player "
            "non-team games are supported",
            config.map_name,
        )
        player_relative = False
    if player_relative and map_data.get("symmetry") != "rotational_180":
        logging.getLogger(__name__).warning(
            "player_relative_coordinates enabled on map %s without declared "
            "rotational_180 symmetry — the transform is still correct, but "
            "the two players see different terrain layouts",
            config.map_name,
        )

    agent1, player1_id = make_agent(p1, 1, config, opponent=p2)
    agent2, player2_id = make_agent(p2, 2, config, opponent=p1)
    agents = {1: agent1, 2: agent2}
    player_labels = {
        1: _display_label_for_model(p1.model),
        2: _display_label_for_model(p2.model),
    }
    tm = TurnManager(
        engine,
        agents,
        player_labels=player_labels,
        anonymous=config.anonymous,
        player_relative_coordinates=player_relative,
    )
    metrics = MetricsTracker()

    replay_errors: List[Dict[str, Any]] = []
    map_info: Dict[str, Any] = {}
    replay_config: Dict[str, Any] = {}
    tick_snapshots: List[Dict[str, Any]] = []
    if config.save_replay_dir:
        map_info, replay_config = _capture_replay_header(
            engine.state,
            replay_errors,
        )
        tick_snapshots.append(
            _capture_replay_tick(engine.state, agents, replay_errors)
        )

    metrics.record_tick(engine.state)

    for _ in range(config.max_ticks):
        if engine.state.game_over:
            break
        _play_tick_with_metrics(tm, metrics)
        if config.end_when_no_win_possible:
            _end_if_no_win_possible(engine.state, config.max_ticks)
        if config.save_replay_dir:
            tick_snapshots.append(
                _capture_replay_tick(
                    engine.state,
                    agents,
                    replay_errors,
                    orders=tm.last_tick_orders,
                )
            )

    draw = engine.state.winner is None
    if not engine.state.game_over:
        draw = True

    winner = engine.state.winner
    if winner == 1:
        result = "p1_win"
    elif winner == 2:
        result = "p2_win"
    else:
        result = "draw"

    llm_stats: Dict[int, Dict[str, Any]] = {}
    for pid, agent in agents.items():
        if isinstance(agent, LLMAgent):
            s = agent.stats
            llm_stats[pid] = {
                "total_calls": s.total_calls,
                "total_tokens": s.total_tokens,
                "total_cost_usd": s.total_cost_usd,
                "total_cached_prompt_tokens": s.total_cached_prompt_tokens,
                "total_cache_creation_input_tokens": (
                    s.total_cache_creation_input_tokens
                ),
                "total_cache_read_input_tokens": s.total_cache_read_input_tokens,
                "parse_failures": s.parse_failures,
                "skipped_turns": s.skipped_turns,
                "handicap_skipped_turns": s.handicap_skipped_turns,
                "output_limit_hits": s.output_limit_hits,
                "urge_action_requests": s.urge_action_requests,
                "urge_action_successes": s.urge_action_successes,
                "urge_action_failures": s.urge_action_failures,
                "errors": len(s.errors),
            }

    metrics_dict = metrics.to_dict(
        engine.state,
        model_p1=player1_id,
        model_p2=player2_id,
        winner=winner,
        draw=draw,
        final_tick=engine.state.tick,
        llm_stats=llm_stats or None,
    )

    replay_json_path: Optional[str] = None
    replay_html_path: Optional[str] = None
    if config.save_replay_dir:
        p1_skill = _llm_skill_metadata(agent1)
        p2_skill = _llm_skill_metadata(agent2)
        replay_data = {
            "map": map_info,
            "config": replay_config,
            "ticks": tick_snapshots,
            "player_names": {1: player1_id, 2: player2_id},
            "meta": {
                "model_player1": player1_id,
                "model_player2": player2_id,
                "llm_model_player1": p1.model,
                "llm_model_player2": p2.model,
                "result": result,
                "end_reason": getattr(engine.state, "end_reason", None),
                "seed": seed,
                "player_relative_coordinates": player_relative,
                "player_1_skill_md": p1_skill["skill_md"],
                "player_2_skill_md": p2_skill["skill_md"],
                "player_1_handbook_generation": p1_skill["handbook_generation"],
                "player_2_handbook_generation": p2_skill["handbook_generation"],
                "player_1_skill_lineage_id": p1_skill["skill_lineage_id"],
                "player_2_skill_lineage_id": p2_skill["skill_lineage_id"],
            },
        }
        replay_json_path, replay_html_path, replay_status = (
            _save_replay_best_effort(
                replay_data,
                config.save_replay_dir,
                replay_errors,
                include_html=config.save_replay_html,
            )
        )
        metrics_dict["replay"] = {
            "status": replay_status,
            "errors": list(replay_errors),
        }

    return GameResult(
        map_name=config.map_name,
        seed=seed,
        model_player1=player1_id,
        model_player2=player2_id,
        winner=winner,
        result=result,
        final_tick=engine.state.tick,
        draw=draw,
        metrics=metrics_dict,
        tick_log=metrics.tick_log(),
        replay_dir=config.save_replay_dir,
        replay_json_path=replay_json_path,
        replay_html_path=replay_html_path,
    )


def run_team_match(
    team_left_id: str,
    team_right_id: str,
    config: MatchConfig,
    seats: Dict[int, PlayerMatchSettings],
    *,
    shared_ally_observations: Optional[Dict[int, bool]] = None,
) -> GameResult:
    """
    Run one 2v2 team game.

    Seats 1–2 are the left map team (team_id 1); seats 3–4 are the right (team_id 2).
    *team_left_id* / *team_right_id* are tournament team ids stored on the result
    as model_player1 / model_player2 for ELO (left = p1).
    """
    map_data = load_map_data(config.map_name)
    if len(map_data.get("start_positions", [])) < 4:
        raise ValueError(f"Map '{config.map_name}' is not a 4-player map")

    seed = config.seed if config.seed is not None else 42
    share = shared_ally_observations or dict(config.shared_ally_observations)
    occupied = set(config.occupied_player_ids or [1, 2, 3, 4])

    engine: GameEngine = initialize_game(
        map_data,
        seed=seed,
        occupied_player_ids=occupied,
        shared_ally_observations=share,
    )

    teams_layout: List[List[int]] = map_data.get("teams") or [[1, 2], [3, 4]]
    # Drop vacant seats from the roster shown to agents.
    teams_layout = [[pid for pid in team if pid in occupied] for team in teams_layout]
    teams_layout = [team for team in teams_layout if team]
    start_positions = {
        idx + 1: tuple(pos)
        for idx, pos in enumerate(map_data.get("start_positions", []))
    }

    labels: Dict[int, str] = {}
    for pid, settings in seats.items():
        labels[pid] = _display_label_for_model(settings.model)

    # Team chat: requested via MatchConfig / seat settings; only active when
    # every member of that map team is an LLM agent.
    from textcraft.agents.scripted import is_scripted_agent_name

    requested_chat_teams = {
        tid for tid in config.team_chat_teams if tid in (1, 2)
    }
    # Also honor per-seat enable_team_chat when both teammates opted in.
    for tid, members in ((1, (1, 2)), (2, (3, 4))):
        present = [pid for pid in members if pid in seats]
        if len(present) >= 2 and all(seats[pid].enable_team_chat for pid in present):
            requested_chat_teams.add(tid)
    team_chat_teams: set[int] = set()
    for tid, members in ((1, (1, 2)), (2, (3, 4))):
        if tid not in requested_chat_teams:
            continue
        present = [pid for pid in members if pid in seats]
        if len(present) >= 2 and all(
            not is_scripted_agent_name(seats[pid].model) for pid in present
        ):
            team_chat_teams.add(tid)

    def _team_num_for(pid: int) -> int:
        for idx, members in enumerate(teams_layout, start=1):
            if pid in members:
                return idx
        return 1 if pid in (1, 2) else 2

    def _ally_for(pid: int) -> Optional[int]:
        for members in teams_layout:
            if pid in members:
                others = [m for m in members if m != pid]
                return others[0] if others else None
        return None

    agents: Dict[int, Union[Agent, ScriptedAgent]] = {}
    for pid, settings in seats.items():
        team_num = _team_num_for(pid)
        ally_pid = _ally_for(pid)
        team_mode = ally_pid is not None  # solo 2v1 seat: roster table, 1v1 rules
        share_flag = share.get(team_num, True)
        hide_names = _hides_names(settings, config)
        ally_label = None if hide_names or ally_pid is None else labels.get(ally_pid)
        opp_labels: List[str] = []
        if not hide_names:
            opp_labels = [
                labels[p]
                for p in sorted(labels)
                if _team_num_for(p) != team_num
            ]
        team_labels = {
            p: ("anonymous" if hide_names else labels[p])
            for p in labels
            if _team_num_for(p) == team_num
        }
        agent, _ = make_agent(
            settings,
            pid,
            config,
            team_mode=team_mode,
            shared_ally_observations=share_flag,
            ally_label=ally_label,
            opponent_labels=opp_labels,
            teams=teams_layout,
            team_player_labels=team_labels,
            player_start_positions=start_positions,
            enable_team_chat=team_mode and team_num in team_chat_teams,
        )
        agents[pid] = agent

    tm = TurnManager(
        engine,
        agents,
        player_labels=labels,
        anonymous=any(_hides_names(s, config) for s in seats.values()),
        team_chat_teams=team_chat_teams,
        conversation_history_window=config.conversation_history_window,
        player_conversation_history_windows={
            pid: agent.config.conversation_history_window
            for pid, agent in agents.items()
            if isinstance(agent, LLMAgent)
        },
    )
    metrics = MetricsTracker()

    replay_errors: List[Dict[str, Any]] = []
    map_info: Dict[str, Any] = {}
    replay_config: Dict[str, Any] = {}
    tick_snapshots: List[Dict[str, Any]] = []
    if config.save_replay_dir:
        map_info, replay_config = _capture_replay_header(
            engine.state,
            replay_errors,
        )
        tick_snapshots.append(
            _capture_replay_tick(engine.state, agents, replay_errors)
        )
    metrics.record_tick(engine.state)

    for _ in range(config.max_ticks):
        if engine.state.game_over:
            break
        _play_tick_with_metrics(tm, metrics)
        if config.end_when_no_win_possible:
            _end_if_no_win_possible(engine.state, config.max_ticks)
        if config.save_replay_dir:
            tick_snapshots.append(
                _capture_replay_tick(
                    engine.state,
                    agents,
                    replay_errors,
                    orders=tm.last_tick_orders,
                )
            )

    draw = engine.state.winner is None
    if not engine.state.game_over:
        draw = True

    winning_team = engine.state.winning_team
    winner = engine.state.winner
    # p1 = left team (team_id 1), p2 = right team (team_id 2)
    if winning_team == 1:
        result = "p1_win"
    elif winning_team == 2:
        result = "p2_win"
    else:
        result = "draw"
        draw = True

    llm_stats: Dict[int, Dict[str, Any]] = {}
    for pid, agent in agents.items():
        if isinstance(agent, LLMAgent):
            s = agent.stats
            llm_stats[pid] = {
                "total_calls": s.total_calls,
                "total_tokens": s.total_tokens,
                "total_cost_usd": s.total_cost_usd,
                "total_cached_prompt_tokens": s.total_cached_prompt_tokens,
                "total_cache_creation_input_tokens": (
                    s.total_cache_creation_input_tokens
                ),
                "total_cache_read_input_tokens": s.total_cache_read_input_tokens,
                "parse_failures": s.parse_failures,
                "skipped_turns": s.skipped_turns,
                "handicap_skipped_turns": s.handicap_skipped_turns,
                "output_limit_hits": s.output_limit_hits,
                "urge_action_requests": s.urge_action_requests,
                "urge_action_successes": s.urge_action_successes,
                "urge_action_failures": s.urge_action_failures,
                "errors": len(s.errors),
            }

    metrics_dict = metrics.to_dict(
        engine.state,
        model_p1=team_left_id,
        model_p2=team_right_id,
        winner=1 if winning_team == 1 else (2 if winning_team == 2 else None),
        draw=draw,
        final_tick=engine.state.tick,
        llm_stats=llm_stats or None,
    )

    replay_json_path: Optional[str] = None
    replay_html_path: Optional[str] = None
    if config.save_replay_dir:
        share_meta = {
            str(tid): bool(share.get(tid, True)) for tid in (1, 2)
        }
        replay_data = {
            "map": map_info,
            "config": replay_config,
            "ticks": tick_snapshots,
            "player_names": {str(pid): labels[pid] for pid in labels},
            "teams": teams_layout,
            "shared_ally_observations": share_meta,
            "meta": {
                "team1_id": team_left_id,
                "team2_id": team_right_id,
                "result": result,
                "end_reason": getattr(engine.state, "end_reason", None),
                "seed": seed,
                "winning_team": winning_team,
            },
        }
        if team_chat_teams:
            try:
                from textcraft.replay import capture_conversation

                conversation = capture_conversation(
                    tm.team_chat,
                    team_chat_teams,
                    config.conversation_history_window,
                    player_windows=tm.player_conversation_history_windows,
                    teams=teams_layout,
                )
                if conversation is not None:
                    replay_data["conversation"] = conversation
            except Exception as exc:
                replay_errors.append(
                    _replay_error(
                        exc,
                        stage="conversation_capture",
                        tick=engine.state.tick,
                    )
                )
                logger.exception(
                    "Replay conversation capture failed; omitting conversation"
                )
        replay_json_path, replay_html_path, replay_status = (
            _save_replay_best_effort(
                replay_data,
                config.save_replay_dir,
                replay_errors,
                include_html=config.save_replay_html,
            )
        )
        metrics_dict["replay"] = {
            "status": replay_status,
            "errors": list(replay_errors),
        }

    return GameResult(
        map_name=config.map_name,
        seed=seed,
        model_player1=team_left_id,
        model_player2=team_right_id,
        winner=winner,
        result=result,
        final_tick=engine.state.tick,
        draw=draw,
        metrics=metrics_dict,
        tick_log=metrics.tick_log(),
        replay_dir=config.save_replay_dir,
        replay_json_path=replay_json_path,
        replay_html_path=replay_html_path,
        team1_id=team_left_id,
        team2_id=team_right_id,
        winning_team=winning_team,
    )
