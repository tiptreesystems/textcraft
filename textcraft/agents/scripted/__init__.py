"""Scripted bot registry."""

from __future__ import annotations

from typing import Dict, Type

from textcraft.agents.base import ScriptedAgent
from textcraft.agents.scripted.defensive_bot import DefensiveBot
from textcraft.agents.scripted.economy_bot import EconomyBot
from textcraft.agents.scripted.random_bot import RandomBot
from textcraft.agents.scripted.rush_bot import RushBot
from textcraft.agents.scripted.two_v_one_bots import (
    TwoVOneDefensiveBot,
    TwoVOneEconomyBot,
    TwoVOneRandomBot,
    TwoVOneRushBot,
)


SCRIPTED_AGENT_REGISTRY: Dict[str, Type[ScriptedAgent]] = {
    RandomBot.name: RandomBot,
    RushBot.name: RushBot,
    DefensiveBot.name: DefensiveBot,
    EconomyBot.name: EconomyBot,
    TwoVOneRandomBot.name: TwoVOneRandomBot,
    TwoVOneRushBot.name: TwoVOneRushBot,
    TwoVOneDefensiveBot.name: TwoVOneDefensiveBot,
    TwoVOneEconomyBot.name: TwoVOneEconomyBot,
}


def scripted_agent_names() -> tuple[str, ...]:
    """Return supported scripted bot names."""
    return tuple(sorted(SCRIPTED_AGENT_REGISTRY))


def is_scripted_agent_name(name: str) -> bool:
    """Return whether *name* identifies a registered scripted bot."""
    return name.lower() in SCRIPTED_AGENT_REGISTRY


def make_scripted_agent(name: str, seed: int = 0) -> ScriptedAgent:
    """Create a scripted bot by registry name."""
    key = name.lower()
    try:
        agent_cls = SCRIPTED_AGENT_REGISTRY[key]
    except KeyError as exc:
        valid = ", ".join(scripted_agent_names())
        raise ValueError(f"unknown scripted agent '{name}' (valid: {valid})") from exc
    return agent_cls(seed=seed)


__all__ = [
    "DefensiveBot",
    "EconomyBot",
    "RandomBot",
    "RushBot",
    "TwoVOneDefensiveBot",
    "TwoVOneEconomyBot",
    "TwoVOneRandomBot",
    "TwoVOneRushBot",
    "SCRIPTED_AGENT_REGISTRY",
    "is_scripted_agent_name",
    "make_scripted_agent",
    "scripted_agent_names",
]
