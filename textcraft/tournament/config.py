"""Tournament and match configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from textcraft.skills.handbook import HandbookRef, PlaceboRef
from textcraft.tournament.players import PlayerConfig
from textcraft.tournament.teams import TeamConfig


DEFAULT_MAP_POOL = [
    "simple_2p",
    "simple_map_control_2p",
    "bottleneck_2p",
    "simple_mounds_2p",
    "king_of_the_hill_2p",
]

DEFAULT_4P_MAP_POOL = [
    "simple_4p",
    "simple_map_control_4p",
    "king_of_the_hill_4p",
]

DEFAULT_MODEL_POOL = [
    "random",
    "vertex_ai/claude-haiku-4-5",
    "vertex_ai/claude-sonnet-4-6",
]

MAPS_DIR = Path(__file__).resolve().parents[1] / "maps" / "pool"


class MatchConfig(BaseModel):
    """Settings for a single game."""

    map_name: str
    max_ticks: int = 500
    # End as a draw as soon as no side can still destroy the other's Command Centers before
    # max_ticks (textcraft/engine/dead_game.py).
    end_when_no_win_possible: bool = True
    tick_timeout: float = 30.0
    swap_sides: bool = False
    history_window: int = 1
    order_history_window: int = 0
    seed: Optional[int] = None
    temperature: Optional[float] = 1.0
    max_tokens: Optional[int] = 8192
    urge_action_max_tokens: int = Field(default=0, ge=0)
    max_retries: int = 1
    retry_initial_seconds: float = 4.0
    retry_max_time: float = 64.0
    max_turn_time: float = 300.0
    prompt_cache_mode: Literal["off", "auto", "force"] = "auto"
    # Render each LLM's observation (and accept its orders) in a frame where
    # its own base is toward (0,0): P2 sees the map rotated 180°. Default on;
    # automatically disabled for team or non-2-player games.
    player_relative_coordinates: bool = True
    log_dir: Optional[str] = None
    save_replay_dir: Optional[str] = None  # if set, write replay.json here
    save_replay_html: bool = True  # also render HTML when saving a replay
    skills_p1: Optional[Union[HandbookRef, PlaceboRef]] = None
    skills_p2: Optional[Union[HandbookRef, PlaceboRef]] = None
    anonymous: bool = True  # hide opponent model names in LLM Match info; False shows them
    # Per map team_id (1-based): whether allies share vision/observations.
    # Missing keys default to True.
    shared_ally_observations: Dict[int, bool] = Field(default_factory=dict)
    # Map team ids (1/2) for which team chat is requested.
    team_chat_teams: List[int] = Field(default_factory=list)
    conversation_history_window: int = 1
    # Player ids present in the match (omit vacant seats for 2v1). None = all seats.
    occupied_player_ids: Optional[List[int]] = None


class TournamentConfig(BaseModel):
    """Settings for a full round-robin (or subset) tournament."""

    name: str = "tournament"
    models: List[str] = Field(
        default_factory=lambda: ["random", "random"],
        description="Player ids for round-robin (defaults to model names when no players file)",
    )
    players: Optional[List[PlayerConfig]] = Field(
        default=None,
        description="Per-player settings; when set, models list is derived from player ids",
    )
    teams: Optional[List[TeamConfig]] = Field(
        default=None,
        description="2v2 team configs; when set, schedule/ELO use team ids",
    )
    map_pool: List[str] = Field(default_factory=lambda: list(DEFAULT_MAP_POOL))
    games_per_map: int = 2
    max_ticks: int = 500
    tick_timeout: float = 30.0
    swap_sides: bool = False
    history_window: int = 1
    order_history_window: int = 0
    enable_scratchpad: bool = True
    enable_memory: bool = True
    player_relative_coordinates: bool = True
    temperature: Optional[float] = 1.0
    prompt_cache_mode: Literal["off", "auto", "force"] = "auto"
    max_tokens: Optional[int] = 8192
    urge_action_max_tokens: int = Field(default=0, ge=0)
    max_retries: int = 1
    retry_initial_seconds: float = 4.0
    retry_max_time: float = 64.0
    max_turn_time: float = 300.0
    anonymous: bool = True  # hide opponent model names in LLM prompts; False shows them
    base_seed: int = 42
    concurrency: int = 2
    db_path: str = "data/tournaments.db"
    report_dir: str = "data/reports"
    replay_dir: str = "data/replays"
    log_dir: Optional[str] = None
    store_replays: bool = True
    store_tick_log: bool = True
    skip_existing_games: bool = True

    def player_ids(self) -> List[str]:
        """Entrant ids for schedule/ELO — team ids in team mode, else player ids."""
        if self.teams:
            return [t.id for t in self.teams]
        if self.players:
            return [p.id for p in self.players]
        return list(self.models)

    def is_team_mode(self) -> bool:
        return bool(self.teams)

    def map_path(self, map_name: str) -> Path:
        return MAPS_DIR / f"{map_name}.json"


class SwissTournamentConfig(TournamentConfig):
    """Settings for a score-paired Swiss-system tournament."""

    model_config = ConfigDict(extra="forbid")

    models: List[str] = Field(
        default_factory=lambda: list(DEFAULT_MODEL_POOL),
        description=(
            "Entrant ids in initial Swiss order (defaults to model names when no "
            "players file is supplied)"
        ),
    )
    rounds: int = 3
    pairing_window: int = 5
    shuffle_players: bool = False
    parallel_matchups: bool = False
    resume_interrupted: bool = True
    # Swiss reuse is scoped to one named tournament because each round depends
    # on the accumulated scores from every earlier round.
    skip_existing_games: bool = False

    @model_validator(mode="after")
    def _validate_swiss_settings(self) -> "SwissTournamentConfig":
        if not self.name.strip():
            raise ValueError("Swiss tournament name must not be empty")
        entrants = self.player_ids()
        if len(entrants) < 2:
            raise ValueError("Swiss tournaments require at least 2 entrants")
        if len(entrants) != len(set(entrants)):
            raise ValueError(
                "Swiss entrant ids must be unique; use a players file when "
                "multiple entrants share one model"
            )
        if not self.map_pool:
            raise ValueError("Swiss tournaments require at least one map")
        if self.games_per_map < 1:
            raise ValueError("games_per_map must be at least 1")
        if self.rounds < 1:
            raise ValueError("rounds must be at least 1")
        if self.pairing_window < 1:
            raise ValueError("pairing_window must be at least 1")
        if self.concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        if self.skip_existing_games:
            raise ValueError(
                "round-robin skip_existing_games is not supported for Swiss tournaments"
            )
        return self
