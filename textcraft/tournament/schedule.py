"""Tournament game schedule generation."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Dict, List, Optional, Tuple

from textcraft.tournament.config import MatchConfig, TournamentConfig
from textcraft.tournament.pairs import canonical_pair
from textcraft.tournament.players import PlayerConfig, PlayerMatchSettings, resolve_player_settings
from textcraft.tournament.teams import TeamConfig, team_by_id


@dataclass
class ScheduledGame:
    """One scheduled match in a tournament.

    In 1v1 mode, model_a/model_b are player ids.
    In 2v2 team mode, model_a/model_b are team ids (alias team_a/team_b).
    Round-robin schedules store the canonical id order; Swiss schedules store
    the higher-seeded entrant first.
    """

    model_a: str  # canonical first id, or higher-seeded Swiss entrant
    model_b: str  # canonical second id, or lower-seeded Swiss entrant
    map_name: str
    seed: int
    # Relative to the ordered model_a/model_b fields: True puts model_b in P1 / left.
    # Use canonical_swapped for order-invariant DB slots and replay paths.
    swapped: bool
    game_index: int
    replay_rep_index: Optional[int] = None  # set before run (main thread)
    # Sequential-tournament display round, used as a replay/log folder prefix.
    replay_round_number: Optional[int] = None

    @property
    def team_a(self) -> str:
        return self.model_a

    @property
    def team_b(self) -> str:
        return self.model_b

    @property
    def canonical_swapped(self) -> bool:
        """Whether the canonical second entrant occupies P1 / the left seats."""

        slot_a, _slot_b = canonical_pair(self.model_a, self.model_b)
        player1 = self.model_b if self.swapped else self.model_a
        return player1 != slot_a


def generate_schedule(config: TournamentConfig) -> List[ScheduledGame]:
    """Round-robin: each entrant pair × each map × games_per_map × optional side swap."""
    if config.is_team_mode():
        return generate_team_schedule(config)

    schedule: List[ScheduledGame] = []
    player_ids = config.player_ids()
    idx = 0

    for pa, pb in combinations(player_ids, 2):
        slot_a, slot_b = canonical_pair(pa, pb)
        for map_name in config.map_pool:
            for _rep in range(config.games_per_map):
                base_seed = config.base_seed + idx * 9973
                idx += 1

                schedule.append(
                    ScheduledGame(
                        model_a=slot_a,
                        model_b=slot_b,
                        map_name=map_name,
                        seed=base_seed,
                        swapped=False,
                        game_index=len(schedule),
                    )
                )

                if config.swap_sides:
                    schedule.append(
                        ScheduledGame(
                            model_a=slot_a,
                            model_b=slot_b,
                            map_name=map_name,
                            seed=base_seed + 1,
                            swapped=True,
                            game_index=len(schedule),
                        )
                    )

    return schedule


def generate_team_schedule(config: TournamentConfig) -> List[ScheduledGame]:
    """Round-robin over teams: pair × map × reps × optional side swap."""
    if not config.teams:
        raise ValueError("generate_team_schedule requires config.teams")
    schedule: List[ScheduledGame] = []
    team_ids = [t.id for t in config.teams]
    idx = 0

    for ta, tb in combinations(team_ids, 2):
        slot_a, slot_b = canonical_pair(ta, tb)
        for map_name in config.map_pool:
            for _rep in range(config.games_per_map):
                base_seed = config.base_seed + idx * 9973
                idx += 1

                schedule.append(
                    ScheduledGame(
                        model_a=slot_a,
                        model_b=slot_b,
                        map_name=map_name,
                        seed=base_seed,
                        swapped=False,
                        game_index=len(schedule),
                    )
                )

                if config.swap_sides:
                    schedule.append(
                        ScheduledGame(
                            model_a=slot_a,
                            model_b=slot_b,
                            map_name=map_name,
                            seed=base_seed + 1,
                            swapped=True,
                            game_index=len(schedule),
                        )
                    )

    return schedule


def _resolve_seat(player_id: str, config: TournamentConfig) -> PlayerMatchSettings:
    return resolve_player_settings(
        player_id,
        players=config.players,
        history_window=config.history_window,
        order_history_window=config.order_history_window,
        enable_scratchpad=config.enable_scratchpad,
        enable_memory=config.enable_memory,
        anonymous=config.anonymous,
        enable_team_chat=False,
        conversation_history_window=1,
        temperature=config.temperature,
        prompt_cache_mode=config.prompt_cache_mode,
        max_tokens=config.max_tokens,
        urge_action_max_tokens=config.urge_action_max_tokens,
        max_retries=config.max_retries,
        max_turn_time=config.max_turn_time,
    )


def _resolve_team_seat(
    player_cfg: PlayerConfig,
    config: TournamentConfig,
    team: TeamConfig,
) -> PlayerMatchSettings:
    return resolve_player_settings(
        player_cfg.id,
        players=[player_cfg],
        history_window=config.history_window,
        order_history_window=config.order_history_window,
        enable_scratchpad=config.enable_scratchpad,
        enable_memory=config.enable_memory,
        anonymous=config.anonymous,
        enable_team_chat=team.enable_team_chat,
        conversation_history_window=team.conversation_history_window,
        temperature=config.temperature,
        prompt_cache_mode=config.prompt_cache_mode,
        max_tokens=config.max_tokens,
        urge_action_max_tokens=config.urge_action_max_tokens,
        max_retries=config.max_retries,
        max_turn_time=config.max_turn_time,
    )


def scheduled_to_match_config(
    game: ScheduledGame,
    config: TournamentConfig,
    *,
    save_replay_dir: Optional[str] = None,
    log_dir: Optional[str] = None,
) -> Tuple[MatchConfig, PlayerMatchSettings, PlayerMatchSettings]:
    """Return MatchConfig and resolved player settings for engine seats (1v1)."""
    if game.swapped:
        player_p1_id, player_p2_id = game.model_b, game.model_a
    else:
        player_p1_id, player_p2_id = game.model_a, game.model_b

    player_p1 = _resolve_seat(player_p1_id, config)
    player_p2 = _resolve_seat(player_p2_id, config)

    match_cfg = MatchConfig(
        map_name=game.map_name,
        max_ticks=config.max_ticks,
        tick_timeout=config.tick_timeout,
        swap_sides=False,
        history_window=config.history_window,
        seed=game.seed,
        order_history_window=config.order_history_window,
        temperature=config.temperature,
        prompt_cache_mode=config.prompt_cache_mode,
        max_tokens=config.max_tokens,
        urge_action_max_tokens=config.urge_action_max_tokens,
        max_retries=config.max_retries,
        retry_initial_seconds=config.retry_initial_seconds,
        retry_max_time=config.retry_max_time,
        max_turn_time=config.max_turn_time,
        anonymous=config.anonymous,
        player_relative_coordinates=config.player_relative_coordinates,
        save_replay_dir=save_replay_dir,
        log_dir=log_dir if log_dir is not None else save_replay_dir,
        skills_p1=player_p1.skills,
        skills_p2=player_p2.skills,
    )
    return match_cfg, player_p1, player_p2


def scheduled_team_to_match_config(
    game: ScheduledGame,
    config: TournamentConfig,
    *,
    save_replay_dir: Optional[str] = None,
    log_dir: Optional[str] = None,
) -> Tuple[MatchConfig, TeamConfig, TeamConfig, Dict[int, PlayerMatchSettings]]:
    """
    Build MatchConfig and seat settings for a 2v2 team match.

    Seating (engine player ids):
      not swapped: team_left → P1,P2; team_right → P3,P4
      swapped:     team_left = model_b; team_right = model_a
    """
    if not config.teams:
        raise ValueError("scheduled_team_to_match_config requires config.teams")

    if game.swapped:
        left_id, right_id = game.model_b, game.model_a
    else:
        left_id, right_id = game.model_a, game.model_b

    left = team_by_id(config.teams, left_id)
    right = team_by_id(config.teams, right_id)

    seats: Dict[int, PlayerMatchSettings] = {
        1: _resolve_team_seat(left.players[0], config, left),
        2: _resolve_team_seat(left.players[1], config, left),
        3: _resolve_team_seat(right.players[0], config, right),
        4: _resolve_team_seat(right.players[1], config, right),
    }

    # Map team_id 1 = left seats, team_id 2 = right seats.
    shared = {
        1: left.shared_ally_observations,
        2: right.shared_ally_observations,
    }
    team_chat_teams = [
        tid
        for tid, team in ((1, left), (2, right))
        if team.enable_team_chat
    ]
    match_cfg = MatchConfig(
        map_name=game.map_name,
        max_ticks=config.max_ticks,
        tick_timeout=config.tick_timeout,
        swap_sides=game.swapped,
        history_window=config.history_window,
        seed=game.seed,
        order_history_window=config.order_history_window,
        temperature=config.temperature,
        prompt_cache_mode=config.prompt_cache_mode,
        max_tokens=config.max_tokens,
        urge_action_max_tokens=config.urge_action_max_tokens,
        max_retries=config.max_retries,
        retry_initial_seconds=config.retry_initial_seconds,
        retry_max_time=config.retry_max_time,
        max_turn_time=config.max_turn_time,
        anonymous=config.anonymous,
        save_replay_dir=save_replay_dir,
        log_dir=log_dir if log_dir is not None else save_replay_dir,
        shared_ally_observations=shared,
        team_chat_teams=team_chat_teams,
        # Chat windows have already been resolved per seat (player > team).
        # Leave the match-wide fallback at its default instead of taking a max.
        occupied_player_ids=[1, 2, 3, 4],
    )
    return match_cfg, left, right, seats
