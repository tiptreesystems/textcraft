"""Core game loop: tick orchestration, movement, win condition."""

from __future__ import annotations

import random
from typing import Any, Dict, List, Optional, Set, Tuple

from textcraft.config.game_config import (
    MAX_TICKS,
    WORKERS_PER_COMMAND_CENTER,
    STARTING_RESOURCES,
    STRUCTURE_STATS,
    UNIT_STATS,
    StructureType,
    UnitType,
)
from textcraft.engine.entities import GameState, Player, Structure, Unit
from textcraft.engine.map import is_passable, load_map_from_dict
from textcraft.engine.movement import (
    apply_point_transform,
    infer_point_transform,
    placement_toward,
    resolve_attack_movement,
    resolve_non_attack_movement,
    resolve_repair_adjacent,
    structure_blocking_cells,
    unit_occupancy,
)

from textcraft.engine.orders import release_abandoned_reservations, validate_and_apply_orders
from textcraft.engine.combat import resolve_combat
from textcraft.engine.economy import resolve_economy
from textcraft.engine.production import resolve_construction, resolve_production
from textcraft.engine.orbital import resolve_orbital_strikes
from textcraft.engine.teams import (
    apply_surrenders,
    apply_team_defeats,
    assign_player_teams,
    teams_from_map,
)
from textcraft.engine.vision import compute_visible_cells, generate_vision_alerts, update_memory
from textcraft.engine.pursuit import clear_observed_deaths, refresh_tracks


class GameEngine:
    """Orchestrates the full game tick cycle."""

    def __init__(self, game_state: GameState, seed: int = 42):
        self.state = game_state
        self.rng = random.Random(seed)

    def tick(
        self,
        orders_by_player: Dict[int, List[Dict[str, Any]]] | List[Dict[str, Any]] | None = None,
        p2_orders: List[Dict[str, Any]] | None = None,
    ) -> None:
        """Execute one full game tick.

        Accepts either a player-id -> orders mapping, or legacy (p1_orders, p2_orders).
        """
        if isinstance(orders_by_player, dict):
            orders_map = orders_by_player
        else:
            p1_orders = orders_by_player or []
            orders_map = {
                self.state.players[0].id: p1_orders,
                self.state.players[1].id: p2_orders or [],
            }

        if self.state.game_over:
            return

        self.state.tick += 1
        for player in self.state.players:
            player.alerts = []
        from textcraft.engine.replay_events import clear_replay_events

        clear_replay_events(self.state)
        # Retain previous action bookkeeping for consumers of the game state.
        self.state.acted_unit_ids_prev = set(self.state.acted_unit_ids)
        # Replace the set (more robust than mutating in-place with Pydantic models)
        self.state.acted_unit_ids = set()
        self.state.fired_unit_ids = set()
        self.state.kill_attributions = {}

        # Phase 1: Queued production/research and ability cooldowns.
        resolve_production(self.state)

        # Phase 2: Order assignment (defeated players cannot influence the game)
        for player in self.state.players:
            if player.defeated:
                continue
            validate_and_apply_orders(
                orders_map.get(player.id, []),
                self.state,
                player.id,
            )

        # Phase 3: Construction work, then movement and foundation placement.
        # Orders (including cancellation) take effect before this tick's work;
        # pending sites left without builders get their reserved cost back.
        release_abandoned_reservations(self.state)
        resolve_construction(self.state)
        self._resolve_movement()

        # Phase 4: Combat
        # Units and automatic structure defenses can attack only when ready.
        for player in self.state.players:
            for unit in player.units:
                if unit.is_dead:
                    continue
                if unit.attack_cooldown_remaining > 0:
                    unit.attack_cooldown_remaining -= 1
            for structure in player.structures:
                if not structure.is_dead and structure.attack_cooldown_remaining > 0:
                    structure.attack_cooldown_remaining -= 1
        resolve_combat(self.state, self.rng)

        # Phase 5: Economy
        resolve_economy(self.state)

        # Phase 6: Orbital strikes
        resolve_orbital_strikes(self.state, self.rng)

        # Phase 7: Cleanup
        self._cleanup()
        # Phase 7b: Player wipeouts (surrender, then CC-loss in team games)
        # must run before the win-condition check — same ordering as combat
        # destroying a CC then eliminating that seat.
        apply_surrenders(self.state)
        apply_team_defeats(self.state)

        # Phase 8: Vision (recalculate after cleanup)
        self._update_vision()

        # Phase 9: Win condition
        self._check_win_condition()

    # ------------------------------------------------------------------
    # Movement
    # ------------------------------------------------------------------

    def _resolve_movement(self) -> None:
        """Move units in two phases: non-attack orders, then attack pursuit."""
        from textcraft.engine.replay_events import record_move

        refresh_tracks(self.state)
        non_attack_moves = resolve_non_attack_movement(self.state, self.rng)
        for unit_id, start_pos, end_pos in non_attack_moves:
            self.state.acted_unit_ids.add(unit_id)
            record_move(self.state, unit_id, start_pos, end_pos)

        attack_moves = resolve_attack_movement(self.state, self.rng)
        for unit_id, start_pos, end_pos in attack_moves:
            record_move(self.state, unit_id, start_pos, end_pos)

        resolve_repair_adjacent(self.state)

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    def _cleanup(self) -> None:
        """Remove dead units and structures."""
        from textcraft.engine.combat import generate_death_alerts
        from textcraft.engine.replay_events import record_death

        generate_death_alerts(self.state)
        clear_observed_deaths(self.state)

        for player in self.state.players:
            for unit in player.units:
                if unit.is_dead:
                    record_death(
                        self.state, unit.id, unit.position, "unit", owner=unit.owner
                    )
            dead_struct_ids = {s.id for s in player.structures if s.is_dead}
            for unit in player.units:
                order = unit.current_order
                if (
                    order is not None
                    and getattr(order, "action", None) == "build"
                    and order.structure_id in dead_struct_ids
                ):
                    unit.current_order = None
            for structure in player.structures:
                if structure.is_dead:
                    record_death(
                        self.state,
                        structure.id,
                        structure.position,
                        "structure",
                        owner=structure.owner,
                    )

            # Remove dead units from groups
            dead_ids = {u.id for u in player.units if u.is_dead}
            for gname in list(player.groups.keys()):
                player.groups[gname] = [
                    uid for uid in player.groups[gname] if uid not in dead_ids
                ]
                if not player.groups[gname]:
                    del player.groups[gname]

            player.units = [u for u in player.units if not u.is_dead]
            player.structures = [s for s in player.structures if not s.is_dead]

    # ------------------------------------------------------------------
    # Vision
    # ------------------------------------------------------------------

    def _update_vision(self) -> None:
        """Recalculate vision for all players and update memory."""
        from textcraft.engine.teams import is_same_team

        refresh_tracks(self.state)
        for player in self.state.players:
            visible = compute_visible_cells(player, self.state.map, self.state)
            update_memory(player, self.state, visible)
            generate_vision_alerts(player, self.state, visible)

        # Teammates share explored territory when that team shares observations.
        for player in self.state.players:
            visible = compute_visible_cells(player, self.state.map, self.state)
            for cell in visible:
                key = f"{cell[0]},{cell[1]}"
                player.explored.add(key)
                if not self.state.team_shares_ally_observations(player.team_id):
                    continue
                for ally in self.state.players:
                    if ally.id != player.id and is_same_team(
                        self.state, ally.id, player.id
                    ):
                        ally.explored.add(key)

    # ------------------------------------------------------------------
    # Win condition
    # ------------------------------------------------------------------

    def _check_win_condition(self) -> None:
        """Check map-defined win condition."""
        from textcraft.engine.teams import team_player_ids

        win_cond = getattr(self.state.map, "win_condition", "command_center_destruction")
        uses_teams = all(p.team_id > 0 for p in self.state.players)

        if win_cond == "kill_all_enemy_units":
            if uses_teams:
                alive_by_team: Dict[int, int] = {}
                for p in self.state.players:
                    alive_by_team[p.team_id] = alive_by_team.get(p.team_id, 0) + sum(
                        1 for u in p.units if not u.is_dead
                    )
                alive_teams = [tid for tid, cnt in alive_by_team.items() if cnt > 0]
                if len(alive_teams) == 1:
                    self.state.game_over = True
                    self.state.winning_team = alive_teams[0]
                    members = team_player_ids(self.state, alive_teams[0])
                    self.state.winner = members[0] if members else None
                    return
                if len(alive_teams) == 0:
                    self.state.game_over = True
                    self.state.winner = None
                    self.state.winning_team = None
                    return
            else:
                alive_by_player: Dict[int, int] = {}
                for p in self.state.players:
                    alive_by_player[p.id] = sum(1 for u in p.units if not u.is_dead)
                alive_players = [pid for pid, cnt in alive_by_player.items() if cnt > 0]
                if len(alive_players) == 1:
                    self.state.game_over = True
                    self.state.winner = alive_players[0]
                    return
                if len(alive_players) == 0:
                    self.state.game_over = True
                    self.state.winner = None
                    return

        else:  # command_center_destruction (default) and team variants
            if uses_teams:
                def team_has_cc(team_id: int) -> bool:
                    for pid in team_player_ids(self.state, team_id):
                        player = self.state.get_player(pid)
                        if any(
                            s.structure_type == StructureType.COMMAND_CENTER
                            and not s.is_dead
                            for s in player.structures
                        ):
                            return True
                    return False

                team_ids = sorted({p.team_id for p in self.state.players})
                teams_with_cc = [tid for tid in team_ids if team_has_cc(tid)]

                if len(teams_with_cc) == 1:
                    self.state.game_over = True
                    self.state.winning_team = teams_with_cc[0]
                    members = team_player_ids(self.state, teams_with_cc[0])
                    self.state.winner = members[0] if members else None
                    return
                if len(teams_with_cc) == 0:
                    self.state.game_over = True
                    self.state.winner = None
                    self.state.winning_team = None
                    return
            else:
                for player in self.state.players:
                    has_cc = any(
                        s.structure_type == StructureType.COMMAND_CENTER
                        and not s.is_dead
                        for s in player.structures
                    )
                    if not has_cc:
                        self.state.game_over = True
                        remaining_cc_owners = [
                            other.id
                            for other in self.state.players
                            if any(
                                s.structure_type == StructureType.COMMAND_CENTER
                                and not s.is_dead
                                for s in other.structures
                            )
                        ]
                        self.state.winner = (
                            remaining_cc_owners[0]
                            if len(remaining_cc_owners) == 1
                            else None
                        )
                        return

        # Draw check: max ticks exceeded (for all win conditions)
        if self.state.tick >= MAX_TICKS:
            self.state.game_over = True
            self.state.winner = None


# ---------------------------------------------------------------------------
# Game initialization
# ---------------------------------------------------------------------------

def initialize_game(
    map_data: Dict[str, Any],
    seed: int = 42,
    starting_resources: Optional[int] = None,
    occupied_player_ids: Optional[Set[int]] = None,
    shared_ally_observations: Optional[Dict[int, bool]] = None,
) -> GameEngine:
    """
    Create a new game from a map dict and return a GameEngine.

    Each occupied player starts with:
    - A Command Center at their start position (solo 2v1 players get both
      of their map team's start CCs)
    - 2 Workers per Command Center
    - Starting resources

    *occupied_player_ids*: if set, only these player ids (1-based seats matching
    ``start_positions`` indices) are created. A map team with a single occupied
    seat receives Command Centers at every start position belonging to that team.
    """
    game_map = load_map_from_dict(map_data)

    # Determine starting resources: explicit arg > map override > global default.
    if starting_resources is not None:
        effective_resources = starting_resources
    elif game_map.starting_resources is not None:
        effective_resources = game_map.starting_resources
    else:
        effective_resources = STARTING_RESOURCES

    game_state = GameState(map=game_map)
    if shared_ally_observations:
        game_state.shared_ally_observations = dict(shared_ally_observations)

    map_teams = game_map.teams or []
    n_starts = len(game_map.start_positions)
    all_seat_ids = list(range(1, n_starts + 1))
    if occupied_player_ids is None:
        # Skirmish maps may have empty start_positions and only starting_units.
        occupied = set(all_seat_ids)
        if game_map.starting_units:
            occupied |= {int(pid) for pid in game_map.starting_units.keys()}
    else:
        occupied = set(occupied_player_ids)
        unknown = occupied - set(all_seat_ids)
        if game_map.starting_units:
            unknown -= {int(pid) for pid in game_map.starting_units.keys()}
        if unknown and all_seat_ids:
            raise ValueError(f"occupied_player_ids not on map: {sorted(unknown)}")

    def _starts_for_player(pid: int) -> List[Tuple[int, int]]:
        """Start positions this player owns (one normally; all team seats if solo)."""
        if not map_teams:
            return [game_map.start_positions[pid - 1]]
        for team in map_teams:
            if pid not in team:
                continue
            filled = [m for m in team if m in occupied]
            if len(filled) == 1 and filled[0] == pid:
                # Solo on this map team: take every teammate start position.
                return [game_map.start_positions[m - 1] for m in team]
            return [game_map.start_positions[pid - 1]]
        return [game_map.start_positions[pid - 1]]

    if game_map.starting_units:
        # Skirmish-style maps: explicit starting armies, no auto CC/workers.
        for pid, units in sorted(game_map.starting_units.items()):
            if pid not in occupied:
                continue
            player = Player(id=pid, resources=effective_resources)
            for spec in units:
                utype = spec["type"]
                pos = tuple(spec["pos"])
                stats = UNIT_STATS[utype]
                unit = Unit(
                    id=game_state.new_id(),
                    owner=player.id,
                    unit_type=utype,
                    hp=stats.hp,
                    max_hp=stats.hp,
                    position=pos,
                )
                player.units.append(unit)
            game_state.players.append(player)
    else:
        # Standard maps: CC + workers from start_positions (possibly dual for solo).
        # Place all CCs first, then workers with symmetry so mirrored starts get
        # mirrored worker clusters (toward-center on the primary start).
        cc_stats = STRUCTURE_STATS[StructureType.COMMAND_CENTER]
        worker_stats = UNIT_STATS[UnitType.WORKER]
        cc_jobs: List[Tuple[Player, Tuple[int, int]]] = []
        for pid in sorted(occupied):
            player = Player(id=pid, resources=effective_resources)
            game_state.players.append(player)
            for start_pos in _starts_for_player(pid):
                cc = Structure(
                    id=game_state.new_id(),
                    owner=player.id,
                    structure_type=StructureType.COMMAND_CENTER,
                    hp=cc_stats.hp,
                    max_hp=cc_stats.hp,
                    position=start_pos,
                )
                player.structures.append(cc)
                cc_jobs.append((player, start_pos))

        starts_needed = [start for _, start in cc_jobs]
        primary_start: Optional[Tuple[int, int]] = None
        for start in game_map.start_positions:
            if start in starts_needed:
                primary_start = start
                break
        if primary_start is None and starts_needed:
            primary_start = starts_needed[0]

        occupied_cells = unit_occupancy(game_state)
        struct_blocked = structure_blocking_cells(game_state)
        workers_by_start: Dict[Tuple[int, int], List[Tuple[int, int]]] = {}

        def _place_workers_near(cc_pos: Tuple[int, int]) -> List[Tuple[int, int]]:
            cells: List[Tuple[int, int]] = []
            for _ in range(WORKERS_PER_COMMAND_CENTER):
                spawn_pos = placement_toward(
                    game_map, cc_pos, occupied_cells, struct_blocked
                )
                occupied_cells.add(spawn_pos)
                cells.append(spawn_pos)
            return cells

        if primary_start is not None:
            workers_by_start[primary_start] = _place_workers_near(primary_start)
            primary_workers = workers_by_start[primary_start]
            for start_pos in starts_needed:
                if start_pos in workers_by_start:
                    continue
                transform = infer_point_transform(
                    primary_start,
                    start_pos,
                    game_map.width,
                    game_map.height,
                )
                if transform is None:
                    workers_by_start[start_pos] = _place_workers_near(start_pos)
                    continue
                cells: List[Tuple[int, int]] = []
                for src in primary_workers:
                    dst = apply_point_transform(
                        src, transform, game_map.width, game_map.height
                    )
                    if (
                        dst in occupied_cells
                        or dst in struct_blocked
                        or not is_passable(game_map, dst[0], dst[1])
                    ):
                        dst = placement_toward(
                            game_map, start_pos, occupied_cells, struct_blocked
                        )
                    occupied_cells.add(dst)
                    cells.append(dst)
                workers_by_start[start_pos] = cells

        for player, start_pos in cc_jobs:
            for spawn_pos in workers_by_start.get(start_pos, []):
                player.units.append(
                    Unit(
                        id=game_state.new_id(),
                        owner=player.id,
                        unit_type=UnitType.WORKER,
                        hp=worker_stats.hp,
                        max_hp=worker_stats.hp,
                        position=spawn_pos,
                    )
                )

    player_ids = [p.id for p in game_state.players]
    # Restrict map teams to players that exist (drops vacant seats).
    if map_teams:
        filtered_teams = [
            [pid for pid in team if pid in occupied] for team in map_teams
        ]
        filtered_teams = [t for t in filtered_teams if t]
        assign_player_teams(game_state.players, filtered_teams)
    else:
        teams = teams_from_map(game_map, player_ids)
        assign_player_teams(game_state.players, teams)

    # Ensure shared_ally_observations has an entry for each present team (default True).
    for p in game_state.players:
        if p.team_id > 0 and p.team_id not in game_state.shared_ally_observations:
            game_state.shared_ally_observations[p.team_id] = True

    engine = GameEngine(game_state, seed=seed)

    # Initial vision calculation
    engine._update_vision()

    return engine
