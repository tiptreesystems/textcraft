"""Team helpers for multi-player team games."""

from __future__ import annotations

from typing import Dict, List, Optional

from textcraft.engine.entities import GameMap, GameState, Player


def default_teams(player_ids: List[int]) -> List[List[int]]:
    """One player per team — backward compatible 1v1 layout."""
    return [[pid] for pid in sorted(player_ids)]


def normalize_teams(
    player_ids: List[int], raw_teams: Optional[List[List[int]]]
) -> List[List[int]]:
    """Validate map teams or fall back to one-player teams."""
    ids = sorted(player_ids)
    if not raw_teams:
        return default_teams(ids)

    seen: set[int] = set()
    normalized: List[List[int]] = []
    for team in raw_teams:
        members = sorted({int(pid) for pid in team if int(pid) in ids})
        if not members:
            continue
        for pid in members:
            if pid in seen:
                raise ValueError(f"player {pid} appears in multiple teams")
            seen.add(pid)
        normalized.append(members)

    missing = [pid for pid in ids if pid not in seen]
    if missing:
        raise ValueError(f"teams config missing players: {missing}")
    return normalized


def assign_player_teams(players: List[Player], teams: List[List[int]]) -> None:
    """Set team_id on each player from team membership lists."""
    team_by_player: Dict[int, int] = {}
    for team_idx, members in enumerate(teams, start=1):
        for pid in members:
            team_by_player[pid] = team_idx
    for player in players:
        player.team_id = team_by_player[player.id]


def get_player_team_id(game_state: GameState, player_id: int) -> int:
    return game_state.get_player(player_id).team_id


def is_same_team(game_state: GameState, player_a: int, player_b: int) -> bool:
    if player_a == player_b:
        return True
    team_a = get_player_team_id(game_state, player_a)
    team_b = get_player_team_id(game_state, player_b)
    # Unassigned team_id (0) — each player is their own team.
    if team_a == 0 or team_b == 0:
        return False
    return team_a == team_b


def is_enemy(game_state: GameState, player_a: int, player_b: int) -> bool:
    return not is_same_team(game_state, player_a, player_b)


def ally_player_ids(game_state: GameState, player_id: int) -> List[int]:
    team_id = get_player_team_id(game_state, player_id)
    if team_id == 0:
        return []
    return [
        p.id
        for p in game_state.players
        if p.team_id == team_id and p.id != player_id
    ]


def enemy_player_ids(game_state: GameState, player_id: int) -> List[int]:
    team_id = get_player_team_id(game_state, player_id)
    if team_id == 0:
        return [p.id for p in game_state.players if p.id != player_id]
    return [p.id for p in game_state.players if p.team_id != team_id]


def team_player_ids(game_state: GameState, team_id: int) -> List[int]:
    return [p.id for p in game_state.players if p.team_id == team_id]


def is_team_game(game_state: GameState) -> bool:
    """True when at least one team has multiple players (e.g. 2v2)."""
    counts: Dict[int, int] = {}
    for player in game_state.players:
        if player.team_id <= 0:
            continue
        counts[player.team_id] = counts.get(player.team_id, 0) + 1
    return any(n > 1 for n in counts.values())


def player_has_command_center(player: Player) -> bool:
    from textcraft.config.game_config import StructureType

    return any(
        s.structure_type == StructureType.COMMAND_CENTER and not s.is_dead
        for s in player.structures
    )


def eliminate_player(game_state: GameState, player_id: int) -> None:
    """Mark a player defeated and remove all their units and structures."""
    from textcraft.engine.replay_events import record_death

    player = game_state.get_player(player_id)
    if player.defeated:
        return

    player.defeated = True
    player.defeated_at_tick = game_state.tick
    for unit in list(player.units):
        if not unit.is_dead:
            unit.is_dead = True
            unit.current_order = None
            record_death(
                game_state, unit.id, unit.position, "unit", owner=unit.owner
            )
    for structure in list(player.structures):
        if not structure.is_dead:
            structure.is_dead = True
            record_death(
                game_state,
                structure.id,
                structure.position,
                "structure",
                owner=structure.owner,
            )
    # Clear observed target losses before the eliminated entities disappear.
    # Hidden losses must retain the pursuer's last sighting instead.
    from textcraft.engine.pursuit import clear_observed_deaths

    clear_observed_deaths(game_state)
    player.units = []
    player.structures = []
    player.groups.clear()


def apply_surrenders(game_state: GameState) -> None:
    """Eliminate players who issued a surrender order this tick (before win check)."""
    for player in game_state.players:
        if player.defeated or not player.pending_surrender:
            continue
        player.pending_surrender = False
        player.surrendered = True
        eliminate_player(game_state, player.id)


def apply_team_defeats(game_state: GameState) -> None:
    """When a player's CC is gone in a team game, eliminate them if their ally continues."""
    if not is_team_game(game_state):
        return
    for player in game_state.players:
        if player.defeated:
            continue
        if not player_has_command_center(player):
            eliminate_player(game_state, player.id)


def teams_from_map(game_map: GameMap, player_ids: List[int]) -> List[List[int]]:
    raw = getattr(game_map, "teams", None) or []
    return normalize_teams(player_ids, raw)


def winning_team_players(game_state: GameState, team_id: int) -> List[Player]:
    return [p for p in game_state.players if p.team_id == team_id]
