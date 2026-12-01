"""Named, resumable 2v2 match sets with independent team-position swaps.

This deliberately does not use the round-robin count-based resume filter: a
saved game must match its map, repetition, side, and both teams' player orders.
The existing team engine, player resolution, and tournament database are reused.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
import fcntl
import json
from pathlib import Path
import re
from typing import Any, Callable

from pydantic import ConfigDict, Field, model_validator

from textcraft.tournament.config import DEFAULT_4P_MAP_POOL, TournamentConfig
from textcraft.tournament.db import TournamentDB
from textcraft.tournament.match import GameResult, load_map_data, run_team_match
from textcraft.tournament.reporting import game_llm_cost_usd
from textcraft.tournament.resume import normalize_resume_max_tokens
from textcraft.tournament.schedule import ScheduledGame, scheduled_team_to_match_config
from textcraft.tournament.teams import TeamConfig


class TeamMatchupConfig(TournamentConfig):
    model_config = ConfigDict(extra="forbid")

    teams: list[TeamConfig] = Field(min_length=2, max_length=2)
    map_pool: list[str] = Field(default_factory=lambda: list(DEFAULT_4P_MAP_POOL))
    games_per_map: int = Field(default=1, ge=1)
    concurrency: int = Field(default=2, ge=1)
    swap_team_players: bool = False
    skip_existing_games: bool = True

    @model_validator(mode="after")
    def validate_matchup(self) -> "TeamMatchupConfig":
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", self.name):
            raise ValueError("name must be a safe filename: letters, digits, _, - or .")
        if self.players is not None:
            raise ValueError("use exactly two team configs, not top-level players")
        if len({team.id for team in self.teams}) != 2:
            raise ValueError("team ids must be unique")
        ids = [player.id for team in self.teams for player in team.players]
        if len(set(ids)) != 4:
            raise ValueError("player ids must be unique across both teams")
        if not self.map_pool or len(set(self.map_pool)) != len(self.map_pool):
            raise ValueError("maps must be a non-empty list without duplicates")
        if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) for name in self.map_pool):
            raise ValueError("map names must be safe filenames")
        if self.max_ticks < 1 or self.tick_timeout <= 0 or self.max_turn_time <= 0:
            raise ValueError("max_ticks, tick_timeout, and max_turn_time must be positive")
        if not self.skip_existing_games:
            raise ValueError("use a new name for a fresh run; forced recomputation is unsupported")
        return self


def load_team_file(path: str | Path) -> TeamConfig:
    """One JSON team object, with the same fields as an existing teams-file entry."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("a team file must contain one object with id and players")
    unknown = set(raw) - set(TeamConfig.model_fields)
    if unknown:
        raise ValueError(f"unknown team settings: {sorted(unknown)}")
    for player in raw.get("players", []):
        if isinstance(player, dict):
            from textcraft.tournament.players import PlayerConfig

            unknown = set(player) - set(PlayerConfig.model_fields)
            if unknown:
                raise ValueError(f"unknown player settings: {sorted(unknown)}")
    return TeamConfig.model_validate(raw)


@dataclass(frozen=True)
class TeamGameSlot:
    map_name: str
    repetition: int
    swapped_sides: bool
    swapped_team1_players: bool
    swapped_team2_players: bool
    seed: int

    def metadata(self) -> dict[str, Any]:
        return dict(vars(self))

    def relative_dir(self) -> Path:
        side = "sides_swapped" if self.swapped_sides else "sides_original"
        order1 = "reversed" if self.swapped_team1_players else "original"
        order2 = "reversed" if self.swapped_team2_players else "original"
        return Path(self.map_name) / side / f"team1_{order1}__team2_{order2}" / f"rep_{self.repetition:03d}"


def generate_team_matchup_schedule(config: TeamMatchupConfig) -> list[TeamGameSlot]:
    slots = []
    for map_index, map_name in enumerate(config.map_pool):
        for rep in range(config.games_per_map):
            # Cantor pairing keeps (map index, repetition) seeds stable when
            # repetitions grow or maps are appended. Always reserve eight seats.
            pair_index = (map_index + rep) * (map_index + rep + 1) // 2 + rep
            for side in ([False, True] if config.swap_sides else [False]):
                for order1 in ([False, True] if config.swap_team_players else [False]):
                    for order2 in ([False, True] if config.swap_team_players else [False]):
                        slot_index = 8 * pair_index + 4 * int(side) + 2 * int(order1) + int(order2)
                        slots.append(TeamGameSlot(
                            map_name, rep, side, order1, order2,
                            config.base_seed + 9973 * slot_index,
                        ))
    return slots


def resolve_team_game(slot: TeamGameSlot, config: TeamMatchupConfig, **paths):
    teams = deepcopy(config.teams)
    for team, reverse in zip(teams, (slot.swapped_team1_players, slot.swapped_team2_players)):
        if reverse:
            team.players.reverse()
    ordered_config = config.model_copy(update={"teams": teams})
    game = ScheduledGame(teams[0].id, teams[1].id, slot.map_name, slot.seed, slot.swapped_sides, 0)
    return scheduled_team_to_match_config(game, ordered_config, **paths)


def validate_team_maps(config: TeamMatchupConfig) -> None:
    for name in config.map_pool:
        data = load_map_data(name)
        starts = data.get("start_positions", [])
        if len(starts) != 4 or data.get("teams") != [[1, 2], [3, 4]]:
            raise ValueError(f"{name}: expected four seats grouped as [[1,2],[3,4]]")
        if not (starts[0][1] < starts[1][1] and starts[2][1] < starts[3][1]
                and max(starts[0][0], starts[1][0]) < min(starts[2][0], starts[3][0])):
            raise ValueError(f"{name}: expected P1/P2 top/bottom left and P3/P4 top/bottom right")


_COVERAGE_FIELDS = {"map_pool", "games_per_map", "swap_sides", "swap_team_players"}
_OPERATIONAL_FIELDS = {
    "concurrency", "db_path", "report_dir", "replay_dir", "log_dir",
    "store_replays", "store_tick_log", "skip_existing_games", "models",
    "tick_timeout", "max_turn_time", "max_retries", "retry_initial_seconds",
    "retry_max_time", "max_tokens", "urge_action_max_tokens",
}


def team_matchup_signature(config: TeamMatchupConfig) -> dict[str, Any]:
    signature = normalize_resume_max_tokens(config.model_dump(exclude=_OPERATIONAL_FIELDS | _COVERAGE_FIELDS))
    for team in signature["teams"]:
        for player in team["players"]:
            player.pop("max_retries", None)
            player.pop("max_turn_time", None)
    return {"format_version": 1, "game_settings": signature}


def _check_coverage(previous: dict[str, Any], config: TeamMatchupConfig) -> None:
    maps = previous["map_pool"]
    if config.map_pool[:len(maps)] != maps:
        raise ValueError("resume allows appended maps, not removal or reordering of existing maps")
    if config.games_per_map < previous["games_per_map"]:
        raise ValueError("cannot reduce games_per_map for an existing matchup")
    for flag in ("swap_sides", "swap_team_players"):
        if previous[flag] and not getattr(config, flag):
            raise ValueError(f"cannot disable {flag} after it was scheduled")


@contextmanager
def _database_lock(path: str):
    """Prevent duplicate games from simultaneous launches against one database."""
    lock = Path(str(Path(path).resolve()) + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"a matchup manager is already using database {path}") from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _attempt_paths(slot: TeamGameSlot, config: TeamMatchupConfig) -> dict[str, str | None]:
    roots = {
        "save_replay_dir": Path(config.replay_dir) if config.store_replays else None,
        "log_dir": Path(config.log_dir) if config.log_dir else (Path(config.replay_dir) if config.store_replays else None),
    }
    bases = {key: root / config.name / slot.relative_dir() if root else None for key, root in roots.items()}
    index = 0
    while any(base is not None and (base / f"attempt_{index:03d}").exists() for base in bases.values()):
        index += 1
    paths = {key: str(base / f"attempt_{index:03d}") if base else None for key, base in bases.items()}
    for value in paths.values():
        if value:
            Path(value).mkdir(parents=True, exist_ok=True)
    return paths


def run_team_game(slot: TeamGameSlot, config: TeamMatchupConfig) -> GameResult:
    match, left, right, seats = resolve_team_game(slot, config, **_attempt_paths(slot, config))
    return run_team_match(left.id, right.id, match, seats, shared_ally_observations=match.shared_ally_observations)


def _run_pending(slots, config, game_runner, on_complete):
    """Cancel queued work on failure; persist successful in-flight games too."""
    with ThreadPoolExecutor(max_workers=config.concurrency) as pool:
        futures = {pool.submit(game_runner, slot, config): slot for slot in slots}
        processed = set()
        try:
            for future in as_completed(futures):
                processed.add(future)
                result = future.result()
                on_complete(futures[future], result)
        except BaseException:
            for future in futures:
                future.cancel()
            for future, slot in futures.items():
                if future in processed:
                    continue
                try:
                    result = future.result()
                except BaseException:
                    continue
                on_complete(slot, result)
            raise


def _validated_saved_games(db, tournament_id, schedule, config):
    expected = {slot.seed: slot for slot in schedule}
    saved = {}
    for game in db.list_games(tournament_id):
        seed = game["seed"]
        slot = expected.get(seed)
        if slot is None or seed in saved:
            raise ValueError(f"unexpected or duplicate saved seed {seed}")
        _match, left, right, seats = resolve_team_game(slot, config)
        if (game["map_name"] != slot.map_name or game["model_player1"] != left.id
                or game["model_player2"] != right.id
                or game["metrics"].get("team_matchup_slot") != slot.metadata()
                or game["metrics"].get("team_matchup_seats") != {str(pid): seat.player_id for pid, seat in seats.items()}):
            raise ValueError(f"saved game {game['id']} does not match its scheduled seats/settings")
        saved[seed] = game
    return saved


def _write_report(config, tournament_id, schedule, saved, reused):
    records = []
    team1_id, team2_id = [team.id for team in config.teams]
    wins = losses = draws = 0
    for slot in schedule:
        game = saved[slot.seed]
        winner = (game["model_player1"] if game["result"] == "p1_win" else
                  game["model_player2"] if game["result"] == "p2_win" else None)
        wins += winner == team1_id
        losses += winner == team2_id
        draws += winner is None
        records.append({**slot.metadata(), "game_id": game["id"],
                        "seats": game["metrics"]["team_matchup_seats"], "winner_team": winner,
                        "result_left_team": game["result"], "final_tick": game["final_tick"],
                        "logged_cost_usd": game_llm_cost_usd(game["metrics"]),
                        "replay_json_path": game["replay_json_path"],
                        "replay_html_path": game["replay_html_path"]})
    report = {"name": config.name, "tournament_id": tournament_id, "format": "team_matchup",
              "team1": team1_id, "team2": team2_id, "config": config.model_dump(),
              "games_completed": len(records), "games_reused": reused,
              "games_played": len(records) - reused,
              "team1_wld": {"wins": wins, "losses": losses, "draws": draws},
              "team1_score_rate": (wins + 0.5 * draws) / len(records),
              "logged_cost_usd": sum(record["logged_cost_usd"] for record in records),
              "games": records}
    directory = Path(config.report_dir)
    directory.mkdir(parents=True, exist_ok=True)
    stem = directory / f"team_matchup_{config.name}"
    Path(str(stem) + ".json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    lines = [f"2v2 matchup: {config.name}", f"Team 1: {team1_id}", f"Team 2: {team2_id}",
             f"Games: {len(records)}; reused: {reused}; newly played: {len(records) - reused}",
             f"Team 1 W-L-D: {wins}-{losses}-{draws}",
             f"Logged cost (may omit unreported provider costs): ${report['logged_cost_usd']:.6f}", "",
             "Map | rep | sides swapped | team1 reversed | team2 reversed | seed | winner"]
    for record in records:
        lines.append(" | ".join(str(record[key]) for key in
                     ("map_name", "repetition", "swapped_sides", "swapped_team1_players",
                      "swapped_team2_players", "seed", "winner_team")))
    Path(str(stem) + ".txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def run_team_matchup(config: TeamMatchupConfig, *, game_runner: Callable | None = None,
                     progress: Callable | None = None) -> dict[str, Any]:
    """Reuse only exact completed games within this named 2v2 matchup."""
    validate_team_maps(config)
    schedule = generate_team_matchup_schedule(config)
    with _database_lock(config.db_path):
        db = TournamentDB(config.db_path)
        try:
            runs = db.list_tournaments_by_name(config.name)
            signature = team_matchup_signature(config)
            record = {**config.model_dump(), "resume_signature": signature}
            if runs:
                if len(runs) != 1 or runs[0]["tournament_format"] != "team_matchup":
                    raise ValueError("name is ambiguous or belongs to another tournament format; use a new name")
                previous = runs[0]["config"]
                if previous.get("resume_signature") != signature:
                    raise ValueError("team matchup has different game-affecting settings; restore them or use a new name")
                _check_coverage(previous, config)
                tournament_id = runs[0]["id"]
            else:
                tournament_id = db.create_tournament(config.name, record, tournament_format="team_matchup", status="running")
            saved = _validated_saved_games(db, tournament_id, schedule, config)
            reused = len(saved)
            pending = [slot for slot in schedule if slot.seed not in saved]
            db.update_tournament_config_and_status(tournament_id, record, status="running" if pending else "complete")

            def on_complete(slot, result):
                _match, left, right, seats = resolve_team_game(slot, config)
                if (result.seed, result.map_name, result.model_player1, result.model_player2) != (slot.seed, slot.map_name, left.id, right.id):
                    raise ValueError("game runner returned a result for the wrong scheduled game")
                if result.result not in {"p1_win", "p2_win", "draw"} or result.draw != (result.result == "draw"):
                    raise ValueError("game runner returned an invalid W-L-D result")
                result.metrics["team_matchup_slot"] = slot.metadata()
                result.metrics["team_matchup_seats"] = {str(pid): seat.player_id for pid, seat in seats.items()}
                scheduled = ScheduledGame(config.teams[0].id, config.teams[1].id, slot.map_name, slot.seed, slot.swapped_sides, 0)
                db.insert_game(tournament_id, result, slot_model_a=scheduled.model_a,
                               slot_model_b=scheduled.model_b, swapped=scheduled.canonical_swapped,
                               store_tick_log=config.store_tick_log)
                if progress:
                    progress(slot, result)

            _run_pending(pending, config, game_runner or run_team_game, on_complete)
            saved = _validated_saved_games(db, tournament_id, schedule, config)
            if len(saved) != len(schedule):
                raise RuntimeError("not all scheduled games have been saved")
            report = _write_report(config, tournament_id, schedule, saved, reused)
            db.mark_tournament_complete(tournament_id)
            return report
        finally:
            db.close()
