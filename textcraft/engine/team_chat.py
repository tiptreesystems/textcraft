"""Private team chat history for 2v2 LLM matches."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List


@dataclass(frozen=True)
class TeamChatMessage:
    tick: int
    from_player_id: int
    content: str


class TeamChatManager:
    """Stores per-team private chat; opposing teams cannot read each other's history."""

    def __init__(self) -> None:
        self._history: Dict[int, List[TeamChatMessage]] = {}

    def add_message(
        self, team_id: int, tick: int, from_player_id: int, content: str
    ) -> None:
        text = content.strip()
        if not text:
            return
        self._history.setdefault(team_id, []).append(
            TeamChatMessage(tick=tick, from_player_id=from_player_id, content=text)
        )

    def get_history(self, team_id: int, window: int) -> List[TeamChatMessage]:
        """Return messages from the last *window* ticks (inclusive)."""
        if window <= 0:
            return []
        messages = self._history.get(team_id, [])
        if not messages:
            return []
        max_tick = messages[-1].tick
        min_tick = max(0, max_tick - window + 1)
        return [m for m in messages if min_tick <= m.tick <= max_tick]

    def export_messages(self) -> List[dict]:
        """Serialize all team chat messages for replay export."""
        out: List[dict] = []
        for team_id in sorted(self._history):
            for msg in self._history[team_id]:
                out.append(
                    {
                        "tick": msg.tick,
                        "team_id": team_id,
                        "from_player_id": msg.from_player_id,
                        "content": msg.content,
                    }
                )
        out.sort(key=lambda m: (m["tick"], m["team_id"], m["from_player_id"]))
        return out

    def render_history(
        self,
        team_id: int,
        window: int,
        *,
        viewer_player_id: int,
        current_tick: int,
    ) -> str:
        """Render team chat for injection into the game-state prompt."""
        if window <= 0:
            return ""

        messages = self._history.get(team_id, [])
        if not messages:
            return ""

        min_tick = max(0, current_tick - window + 1)
        filtered = [m for m in messages if min_tick <= m.tick <= current_tick]
        if not filtered:
            return ""

        by_tick: Dict[int, List[TeamChatMessage]] = {}
        for msg in filtered:
            by_tick.setdefault(msg.tick, []).append(msg)

        lines = ["TEAM CHAT:"]
        for tick in sorted(by_tick):
            lines.append(f"TICK {tick}:")
            for msg in sorted(by_tick[tick], key=lambda m: m.from_player_id):
                if msg.from_player_id == viewer_player_id:
                    speaker = f"P{msg.from_player_id} (self)"
                else:
                    speaker = f"P{msg.from_player_id}"
                lines.append(f"{speaker}: {msg.content}")
        return "\n".join(lines)
