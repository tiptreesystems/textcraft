"""Team conversation (private chat) configuration for 2v2 matches."""

from __future__ import annotations

from typing import Callable, Dict, List, Literal, Optional, Set, Union

from textcraft.agents.base import Agent, ScriptedAgent
from textcraft.agents.llm_agent import LLMAgent

ConversationMode = Optional[Literal["both", "team1", "team2"]]


def requested_conversation_teams(mode: ConversationMode) -> Set[int]:
    """Teams for which conversation was requested (before LLM eligibility check)."""
    if mode is None:
        return set()
    if mode == "both":
        return {1, 2}
    if mode == "team1":
        return {1}
    if mode == "team2":
        return {2}
    raise ValueError(f"invalid conversation mode: {mode!r}")


def active_team_chat_teams(
    mode: ConversationMode,
    agents: Dict[int, Union[Agent, ScriptedAgent]],
    teams: Optional[List[List[int]]] = None,
) -> Set[int]:
    """Teams with conversation enabled: requested and all members are LLM agents."""
    teams = teams or [[1, 2], [3, 4]]
    requested = requested_conversation_teams(mode)
    active: Set[int] = set()
    for team_idx, members in enumerate(teams, start=1):
        if team_idx not in requested:
            continue
        if all(isinstance(agents.get(pid), LLMAgent) for pid in members):
            active.add(team_idx)
    return active


def active_team_chat_teams_from_specs(
    mode: ConversationMode,
    player_specs: Dict[int, str],
    teams: Optional[List[List[int]]] = None,
    *,
    is_scripted_name: Callable[[str], bool],
) -> Set[int]:
    """Like active_team_chat_teams but keyed by player slot specs (pre-agent build)."""
    teams = teams or [[1, 2], [3, 4]]
    requested = requested_conversation_teams(mode)
    active: Set[int] = set()
    for team_idx, members in enumerate(teams, start=1):
        if team_idx not in requested:
            continue
        if all(not is_scripted_name(player_specs[pid]) for pid in members):
            active.add(team_idx)
    return active


def team_chat_enabled_for_player(
    player_id: int,
    active_teams: Set[int],
    *,
    teams: Optional[List[List[int]]] = None,
) -> bool:
    """Whether *player_id* should receive team-chat prompt/context."""
    teams = teams or [[1, 2], [3, 4]]
    for team_idx, members in enumerate(teams, start=1):
        if player_id in members:
            return team_idx in active_teams
    return False
