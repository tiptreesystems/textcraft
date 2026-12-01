"""Two-phase turn manager for agent orchestration."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Union

from textcraft.agents.base import Agent, ScriptedAgent
from textcraft.agents.llm_agent import LLMAgent
from textcraft.engine.coordinate_frame import frames_for_players
from textcraft.engine.game import GameEngine
from textcraft.engine.team_chat import TeamChatManager
from textcraft.engine.teams import get_player_team_id
from textcraft.rendering.state_renderer import render_state


class TurnManager:
    """Orchestrates two-phase turns for text and scripted agents."""

    def __init__(
        self,
        engine: GameEngine,
        agents: Dict[int, Union[Agent, ScriptedAgent]],
        show_enemy_unit_ids: bool = True,
        team_chat: TeamChatManager | None = None,
        team_chat_teams: set[int] | frozenset[int] | None = None,
        conversation_history_window: int = 1,
        player_labels: Dict[int, str] | None = None,
        anonymous: bool = False,
        player_relative_coordinates: bool = False,
        player_conversation_history_windows: Dict[int, int] | None = None,
    ):
        self.engine = engine
        self.agents = agents
        self.show_enemy_unit_ids = show_enemy_unit_ids
        self.team_chat = team_chat or TeamChatManager()
        self.team_chat_teams = frozenset(team_chat_teams or ())
        self.conversation_history_window = max(0, conversation_history_window)
        # Resolved player/team overrides are keyed by engine seat. Missing seats
        # inherit the match default; a larger window never affects other seats.
        self.player_conversation_history_windows = {
            pid: max(0, window)
            for pid, window in (player_conversation_history_windows or {}).items()
        }
        self.player_labels = player_labels or {}
        self.anonymous = anonymous
        self.last_tick_orders: Dict[int, List[Dict[str, Any]]] = {}
        if player_relative_coordinates and engine.state.map.teams:
            raise ValueError(
                "player_relative_coordinates does not support team games"
            )
        # Text agents see (and order in) their own frame; the engine,
        # last_tick_orders, metrics, and replays stay in world coordinates.
        self._frames = frames_for_players(
            engine.state.map,
            [p.id for p in engine.state.players],
            enabled=player_relative_coordinates,
        )

    def _llm_player_ids(self) -> List[int]:
        return [pid for pid, agent in self.agents.items() if isinstance(agent, LLMAgent)]

    def team_chat_enabled_for(self, player_id: int) -> bool:
        """True when this player's team has active LLM-only team chat."""
        team_id = get_player_team_id(self.engine.state, player_id)
        return team_id in self.team_chat_teams

    @property
    def team_chat_active(self) -> bool:
        """True when any team has active chat and at least one LLM is playing."""
        return bool(self.team_chat_teams) and bool(self._llm_player_ids())

    def play_tick(self) -> None:
        """Execute one two-phase tick.

        Flow:
        1. Run scripted agents immediately (instant, no I/O)
        2. Run text agents in parallel if multiple (LLM calls are I/O-bound)
        3. Pass all orders to engine.tick()
        """
        all_orders: Dict[int, List[Dict[str, Any]]] = {}

        # Separate agents by type (skip defeated players entirely)
        defeated_ids = {p.id for p in self.engine.state.players if p.defeated}
        for agent in self.agents.values():
            if isinstance(agent, LLMAgent) and agent.config.team_mode:
                agent.set_defeated_player_ids(defeated_ids)

        text_agents: Dict[int, Agent] = {}
        for player in self.engine.state.players:
            pid = player.id
            if player.defeated:
                all_orders[pid] = []
                continue
            agent = self.agents[pid]
            if isinstance(agent, ScriptedAgent):
                all_orders[pid] = self._run_scripted_agent(pid, agent)
            else:
                text_agents[pid] = agent

        # Run text agents in parallel if there are multiple
        if len(text_agents) > 1:
            with ThreadPoolExecutor(max_workers=len(text_agents)) as executor:
                futures = {
                    executor.submit(self._run_text_agent, pid, agent): pid
                    for pid, agent in text_agents.items()
                }
                for future in as_completed(futures):
                    pid = futures[future]
                    all_orders[pid] = future.result()
        elif text_agents:
            # Single text agent — no thread pool overhead
            pid, agent = next(iter(text_agents.items()))
            all_orders[pid] = self._run_text_agent(pid, agent)

        # Store raw orders before passing to engine
        self.last_tick_orders = dict(all_orders)

        # Pass orders to engine
        self.engine.tick(all_orders)

        if self.team_chat_active:
            tick = self.engine.state.tick
            for pid in self._llm_player_ids():
                if not self.team_chat_enabled_for(pid):
                    continue
                player = self.engine.state.get_player(pid)
                if player.defeated:
                    continue
                agent = self.agents[pid]
                assert isinstance(agent, LLMAgent)
                if agent.last_team_message:
                    team_id = get_player_team_id(self.engine.state, pid)
                    self.team_chat.add_message(
                        team_id, tick, pid, agent.last_team_message
                    )

    def _run_text_agent(
        self, pid: int, agent: Agent
    ) -> List[Dict[str, Any]]:
        """Run full two-phase turn for a text-based agent. Thread-safe."""
        frame = self._frames[pid]
        state_text = render_state(
            self.engine.state,
            pid,
            show_enemy_unit_ids=self.show_enemy_unit_ids,
            include_memory=(
                agent.config.enable_memory
                if isinstance(agent, LLMAgent)
                else True
            ),
            frame=frame,
        )

        if isinstance(agent, LLMAgent) and self.team_chat_enabled_for(pid):
            team_id = get_player_team_id(self.engine.state, pid)
            chat_text = self.team_chat.render_history(
                team_id,
                self.player_conversation_history_windows.get(
                    pid, self.conversation_history_window
                ),
                viewer_player_id=pid,
                current_tick=self.engine.state.tick,
            )
            agent.set_team_chat_context(chat_text)
        elif isinstance(agent, LLMAgent):
            agent.set_team_chat_context("")

        return frame.orders_to_world(agent.get_orders(state_text))

    def _run_scripted_agent(
        self, pid: int, agent: ScriptedAgent
    ) -> List[Dict[str, Any]]:
        """Run full turn for a scripted agent."""
        return agent.get_orders(self.engine.state, pid)
