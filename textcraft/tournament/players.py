"""Tournament player definitions and config file loading."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, model_validator

from textcraft.skills.handbook import HandbookRef, PlaceboRef


class PlayerConfig(BaseModel):
    """One tournament entrant — may share a model with others but differs by settings."""

    id: str = Field(description="Unique tournament identity (ELO, DB slots, replay paths)")
    model: str = Field(description="LiteLLM model id or scripted bot name")
    history_window: Optional[int] = Field(
        default=None,
        description="Observation history window; None inherits tournament default",
    )
    order_history_window: Optional[int] = Field(
        default=None,
        description="Order recap length (recent tick summaries); None inherits tournament default",
    )
    enable_scratchpad: Optional[bool] = Field(
        default=None,
        description="Scratchpad on/off; None inherits tournament default",
    )
    enable_memory: Optional[bool] = Field(
        default=None,
        description="Include MEMORY section in observations; None inherits tournament default",
    )
    anonymous: Optional[bool] = Field(
        default=None,
        description=(
            "Hide model names in this player's Match info; None inherits tournament default"
        ),
    )
    enable_team_chat: Optional[bool] = Field(
        default=None,
        description=(
            "Enable team chat prompts for this seat in 2v2; None inherits team default"
        ),
    )
    conversation_history_window: Optional[int] = Field(
        default=None,
        ge=0,
        description="Team chat history window in ticks; None inherits team/tournament default",
    )
    scratchpad_char_cap: Optional[int] = Field(
        default=None,
        description="Scratchpad size cap; None uses agent default (2000)",
    )
    skills: Optional[Union[HandbookRef, PlaceboRef]] = None
    temperature: Optional[float] = None
    prompt_cache_mode: Optional[Literal["off", "auto", "force"]] = None
    max_tokens: Optional[int] = None
    output_token_limit_param: Optional[
        Literal["max_tokens", "max_completion_tokens"]
    ] = Field(
        default=None,
        description=(
            "Provider request field used for output limits; None uses max_tokens"
        ),
    )
    urge_action_max_tokens: Optional[int] = Field(
        default=None,
        ge=0,
        description="Capped-response recovery allowance; None inherits tournament default",
    )
    max_retries: Optional[int] = Field(
        default=None,
        description="Retries after first attempt across timeout/provider/temperature/parse; None inherits",
    )
    max_turn_time: Optional[float] = Field(
        default=None,
        description="Maximum elapsed seconds for one turn; None inherits tournament default",
    )
    handicap: Optional[bool] = Field(
        default=None,
        description="LLM call-skipping handicap; None means off",
    )
    handicap_period: Optional[int] = Field(
        default=None,
        ge=2,
        description="Cycle length x: x-1 LLM calls then 1 no-op; required when handicap is true",
    )
    litellm_extras: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Extra kwargs merged into litellm.completion (e.g. thinking, reasoning_effort)",
    )

    @model_validator(mode="after")
    def _validate_handicap(self) -> "PlayerConfig":
        if self.handicap and self.handicap_period is not None and self.handicap_period < 2:
            raise ValueError("handicap_period must be >= 2 when set")
        return self


class PlayerMatchSettings(BaseModel):
    """Fully resolved settings for one seat in a match."""

    player_id: str
    model: str
    history_window: int = 1
    order_history_window: int = 0
    enable_scratchpad: bool = True
    enable_memory: bool = True
    anonymous: bool = True  # used when set explicitly; otherwise MatchConfig.anonymous decides
    enable_team_chat: bool = False
    conversation_history_window: int = 1
    scratchpad_char_cap: int = 2000
    temperature: Optional[float] = 1.0
    prompt_cache_mode: Literal["off", "auto", "force"] = "auto"
    max_tokens: Optional[int] = 8192
    output_token_limit_param: Literal[
        "max_tokens", "max_completion_tokens"
    ] = "max_tokens"
    urge_action_max_tokens: int = 0
    max_retries: int = 1
    max_turn_time: float = 300.0
    skills: Optional[Union[HandbookRef, PlaceboRef]] = None
    handicap: bool = False
    handicap_period: int = 2
    litellm_extras: Dict[str, Any] = Field(default_factory=dict)


def load_players_file(path: str | Path) -> List[PlayerConfig]:
    """Load players from a JSON (or YAML) file."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "PyYAML is required for .yaml player files; use .json or install pyyaml"
            ) from exc
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)

    if isinstance(data, dict) and "players" in data:
        raw = data["players"]
    elif isinstance(data, list):
        raw = data
    else:
        raise ValueError("player file must be a list or {\"players\": [...]}")

    players = [PlayerConfig.model_validate(entry) for entry in raw]
    ids = [p.id for p in players]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate player id in players file")
    if len(players) < 2:
        raise ValueError("players file must define at least 2 players")
    return players


def players_from_model_list(models: List[str]) -> List[PlayerConfig]:
    """Legacy mode: each model string is both id and model."""
    return [PlayerConfig(id=m, model=m) for m in models]


def resolve_player_settings(
    player_id: str,
    *,
    players: Optional[List[PlayerConfig]],
    history_window: int,
    order_history_window: int,
    enable_scratchpad: bool,
    enable_memory: bool = True,
    anonymous: bool = True,
    enable_team_chat: bool = False,
    conversation_history_window: int = 1,
    temperature: Optional[float],
    prompt_cache_mode: Literal["off", "auto", "force"],
    max_tokens: Optional[int],
    urge_action_max_tokens: int = 0,
    max_retries: int = 1,
    max_turn_time: float = 300.0,
) -> PlayerMatchSettings:
    """Merge per-player overrides with tournament defaults."""
    cfg: Optional[PlayerConfig] = None
    if players:
        by_id = {p.id: p for p in players}
        cfg = by_id.get(player_id)
        if cfg is None:
            raise KeyError(f"unknown player id {player_id!r}")

    scratchpad_cap = 2000
    if cfg and cfg.scratchpad_char_cap is not None:
        scratchpad_cap = cfg.scratchpad_char_cap

    return PlayerMatchSettings(
        player_id=player_id,
        model=cfg.model if cfg else player_id,
        history_window=(
            cfg.history_window if cfg and cfg.history_window is not None else history_window
        ),
        order_history_window=(
            cfg.order_history_window
            if cfg and cfg.order_history_window is not None
            else order_history_window
        ),
        enable_scratchpad=(
            cfg.enable_scratchpad
            if cfg and cfg.enable_scratchpad is not None
            else enable_scratchpad
        ),
        enable_memory=(
            cfg.enable_memory
            if cfg and cfg.enable_memory is not None
            else enable_memory
        ),
        anonymous=(
            cfg.anonymous if cfg and cfg.anonymous is not None else anonymous
        ),
        enable_team_chat=(
            cfg.enable_team_chat
            if cfg and cfg.enable_team_chat is not None
            else enable_team_chat
        ),
        conversation_history_window=(
            cfg.conversation_history_window
            if cfg and cfg.conversation_history_window is not None
            else conversation_history_window
        ),
        scratchpad_char_cap=scratchpad_cap,
        temperature=cfg.temperature if cfg and cfg.temperature is not None else temperature,
        prompt_cache_mode=(
            cfg.prompt_cache_mode
            if cfg and cfg.prompt_cache_mode is not None
            else prompt_cache_mode
        ),
        max_tokens=cfg.max_tokens if cfg and cfg.max_tokens is not None else max_tokens,
        output_token_limit_param=(
            cfg.output_token_limit_param
            if cfg and cfg.output_token_limit_param is not None
            else "max_tokens"
        ),
        urge_action_max_tokens=(
            cfg.urge_action_max_tokens
            if cfg and cfg.urge_action_max_tokens is not None
            else urge_action_max_tokens
        ),
        max_retries=(
            cfg.max_retries if cfg and cfg.max_retries is not None else max_retries
        ),
        max_turn_time=(
            cfg.max_turn_time
            if cfg and cfg.max_turn_time is not None
            else max_turn_time
        ),
        skills=cfg.skills if cfg else None,
        handicap=bool(cfg and cfg.handicap),
        handicap_period=(
            cfg.handicap_period if cfg and cfg.handicap_period is not None else 2
        ),
        litellm_extras=dict(cfg.litellm_extras) if cfg and cfg.litellm_extras else {},
    )
