"""Tournament team definitions and config file loading."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List

from pydantic import BaseModel, Field, model_validator

from textcraft.tournament.players import PlayerConfig


class TeamConfig(BaseModel):
    """One 2v2 tournament team — two players plus shared-vision setting."""

    id: str = Field(description="Unique team identity (ELO, DB slots, replay paths)")
    shared_ally_observations: bool = True
    enable_team_chat: bool = False
    conversation_history_window: int = Field(
        default=1,
        ge=0,
        description="Default team chat history window (ticks) for this team's seats",
    )
    players: List[PlayerConfig] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def _unique_player_ids(self) -> "TeamConfig":
        ids = [p.id for p in self.players]
        if len(ids) != len(set(ids)):
            raise ValueError(f"duplicate player id within team {self.id!r}")
        return self


def load_teams_file(path: str | Path) -> List[TeamConfig]:
    """Load teams from a JSON (or YAML) file."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "PyYAML is required for .yaml team files; use .json or install pyyaml"
            ) from exc
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)

    if isinstance(data, dict) and "teams" in data:
        raw = data["teams"]
    elif isinstance(data, list):
        raw = data
    else:
        raise ValueError("teams file must be a list or {\"teams\": [...]}")

    teams = [TeamConfig.model_validate(entry) for entry in raw]
    ids = [t.id for t in teams]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate team id in teams file")
    player_ids = [p.id for t in teams for p in t.players]
    if len(player_ids) != len(set(player_ids)):
        raise ValueError("duplicate player id across teams file")
    if len(teams) < 2:
        raise ValueError("teams file must define at least 2 teams")
    return teams


def team_by_id(teams: List[TeamConfig], team_id: str) -> TeamConfig:
    for t in teams:
        if t.id == team_id:
            return t
    raise KeyError(f"unknown team id {team_id!r}")
