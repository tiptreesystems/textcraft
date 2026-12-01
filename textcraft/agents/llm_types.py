"""LLM-agent configuration and accumulated statistics (publicly re-exported)."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, computed_field


class LLMAgentConfig(BaseModel):
    """Configuration for an LLM agent."""

    model: str = "gpt-4o"
    api_key: Optional[str] = None
    api_base: Optional[str] = None
    system_prompt_path: Optional[str] = None
    temperature: Optional[float] = 1.0  # omit from API request when None
    max_tokens: Optional[int] = 8192
    output_token_limit_param: Literal[
        "max_tokens", "max_completion_tokens"
    ] = "max_tokens"
    urge_action_max_tokens: int = Field(
        default=0,
        ge=0,
        description=(
            "Output-token allowance for one capped-response action recovery; "
            "0 disables recovery"
        ),
    )
    timeout: float = 120.0
    history_window: int = 1
    order_history_window: int = 0
    max_retries: int = 1
    retry_initial_seconds: float = 4.0
    retry_max_time: float = 64.0
    max_turn_time: float = 300.0
    log_dir: Optional[str] = None
    enable_scratchpad: bool = True
    enable_memory: bool = True
    scratchpad_char_cap: int = 2000
    prompt_cache_mode: Literal["off", "auto", "force"] = "auto"
    handicap: bool = False
    handicap_period: int = Field(default=2, ge=2, description="x-1 LLM calls then 1 no-op per cycle")
    skill_handbook_text: Optional[str] = None
    skill_handbook_generation: Optional[int] = None
    skill_lineage_id: Optional[str] = None
    # Optional per-match metadata to append to the system prompt.
    map_name: Optional[str] = None
    map_width: Optional[int] = None
    map_height: Optional[int] = None
    win_condition: Optional[str] = None
    max_ticks: Optional[int] = None
    # Prompt metadata only: the runner opts in when it enforces early draws.
    end_when_no_win_possible: bool = False
    team_mode: bool = False
    shared_ally_observations: bool = True
    player_id: Optional[int] = None
    ally_label: Optional[str] = None
    opponent_labels: List[str] = Field(default_factory=list)
    anonymous: bool = False
    enable_team_chat: bool = False
    conversation_history_window: int = 1
    swap_sides: bool = False
    player_start_positions: Dict[int, tuple[int, int]] = Field(default_factory=dict)
    teams: List[List[int]] = Field(default_factory=list)
    team_player_labels: Dict[int, str] = Field(default_factory=dict)
    litellm_extras: Dict[str, Any] = Field(
        default_factory=dict,
        description="Extra kwargs merged into litellm.completion (provider-specific)",
    )

class LLMAgentStats(BaseModel):
    """Tracks usage statistics for an LLM agent."""

    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_cached_prompt_tokens: int = 0
    total_cache_creation_input_tokens: int = 0
    total_cache_read_input_tokens: int = 0
    total_cost_usd: float = 0.0
    total_calls: int = 0
    retries: int = 0
    parse_failures: int = 0
    skipped_turns: int = 0
    handicap_skipped_turns: int = 0
    timeout_error_count: int = 0
    provider_error_count: int = 0
    temperature_error_count: int = 0
    parse_error_count: int = 0
    output_limit_hits: int = 0
    urge_action_requests: int = 0
    urge_action_successes: int = 0
    urge_action_failures: int = 0
    retry_wait_seconds: float = 0.0
    errors: List[str] = []

    @computed_field  # type: ignore[prop-decorator]
    @property
    def total_tokens(self) -> int:
        return self.total_prompt_tokens + self.total_completion_tokens
