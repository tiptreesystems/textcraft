"""Abstract agent interfaces."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List


class Agent(ABC):
    """Base class for text-based agents (LLM agents).

    Receives rendered text state and returns order dicts.
    """

    @abstractmethod
    def get_orders(self, state: str) -> List[Dict[str, Any]]:
        """
        Given the rendered text state, return a list of order dicts
        conforming to the command schema.
        """
        ...


class ScriptedAgent(ABC):
    """Base class for scripted agents (bots).

    Receives raw GameState and player_id.
    """

    @abstractmethod
    def get_orders(
        self, game_state: Any, player_id: int
    ) -> List[Dict[str, Any]]:
        """
        Given the raw game state and the player ID,
        return a list of order dicts conforming to the command schema.
        """
        ...
