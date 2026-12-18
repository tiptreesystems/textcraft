"""Extend a read-only Swiss leaderboard with one database per additional player."""

from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
import fcntl
import json
import math
from pathlib import Path
from typing import Callable

from textcraft.config.balance import balance_hash
from textcraft.tournament.adaptive_pairing import (
    DEFAULT_MAX_GAMES_PER_OPPONENT, select_adaptive_pair, validate_game_limits,
)
from textcraft.tournament.config import TournamentConfig
from textcraft.tournament.extension_store import ExtensionStore, fingerprint, load_swiss_baseline
from textcraft.tournament.gaussian_bradley_terry import fit_gaussian_bradley_terry
from textcraft.tournament.match import GameResult, _resolve_scripted_model, load_map_data
from textcraft.tournament.players import PlayerConfig, players_from_model_list
from textcraft.tournament.schedule import ScheduledGame
from textcraft.tournament.tournament import run_scheduled_game
from textcraft.version import GAME_VERSION

EXTENSION_VERSION = 2
SEED_STRIDE = 9973


@dataclass
class ExtensionPlan:
    baseline: dict
    newcomer: str
    output_dir: Path
    config: TournamentConfig
    cost_per_game: dict[str, float]
    cost_sources: dict[str, str]
    prior_sd: float
    shortlist_tolerance: float
    games_per_map_visit: int
    max_games_per_opponent: int
    signature: dict
    use_saved_cap: bool = False
    other_results: dict[str, list[dict]] = field(default_factory=dict)
    other_reserved_games: Counter[str] = field(default_factory=Counter)
    own_reserved_games: Counter[str] = field(default_factory=Counter)

    @property
    def cumulative_dir(self) -> Path:
        return self.output_dir.parent / "cumulative"

    @property
    def reference_games(self) -> list[dict]:
        return self.baseline["games"] + [g for games in self.other_results.values() for g in games]

    @property
    def maximum_new_games(self) -> int:
        # A later entrant may have used a higher cap. Always honor previously reserved seats.
        return sum(max(self.own_reserved_games[p], self.max_games_per_opponent - self.other_reserved_games[p])
                   for p in self.config.player_ids() if p != self.newcomer)


def _validate_result(result: dict, players: list[str]) -> None:
    if (result["model_player1"] not in players or result["model_player2"] not in players
            or result["model_player1"] == result["model_player2"]):
        raise ValueError("game result contains invalid player identities")
    outcome = result["result"]
    if outcome not in {"p1_win", "p2_win", "draw"}:
        raise ValueError("game result must be p1_win, p2_win or draw")
    expected_winner = {"p1_win": 1, "p2_win": 2, "draw": None}[outcome]
    if bool(result["draw"]) != (outcome == "draw") or result["winner"] != expected_winner:
        raise ValueError("game outcome, draw and winner disagree")
    if result["final_tick"] < 0:
        raise ValueError("game result has a negative final tick")


def _cost_estimates(
    players: list[PlayerConfig], games: list[dict], overrides: dict[str, float], *,
    fallbacks: dict[str, float] | None = None,
) -> tuple[dict[str, float], dict[str, str]]:
    ids = {p.id for p in players}
    if set(overrides) - ids:
        raise ValueError("cost overrides contain unknown player ids")
    samples: dict[str, list[float]] = defaultdict(list)
    for game in games:
        stats = game["metrics"].get("llm_stats") or {}
        for side in (1, 2):
            entry = stats.get(str(side), stats.get(side, {})) or {}
            value = entry.get("total_cost_usd")
            if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
                samples[game[f"model_player{side}"]].append(float(value))
    costs, sources = {}, {}
    for player in players:
        if player.id in overrides:
            value = float(overrides[player.id])
            source = "explicit USD per player-game estimate"
        elif _resolve_scripted_model(player.model) is not None:
            value, source = 0.0, "scripted bot (no API cost)"
        elif samples[player.id]:
            value = sum(samples[player.id]) / len(samples[player.id])
            source = f"mean of {len(samples[player.id])} positive logged player-game costs"
        elif fallbacks and player.id in fallbacks:
            value, source = fallbacks[player.id], "estimate saved in the player's extension"
        else:
            raise ValueError(
                f"no cost estimate for {player.id!r}; provide its USD per game in cost_per_game "
                "or set new_player_cost_per_game for the newcomer"
            )
        if not math.isfinite(value) or value < 0:
            raise ValueError("cost estimates must be finite and nonnegative")
        costs[player.id], sources[player.id] = value, source
    return costs, sources


def _protect_baseline(output: Path, baseline: dict) -> None:
    """Reject nesting/aliases into baseline storage, including symlink aliases."""
    protected = [Path(baseline["source_db"]).parent]
    for field in ("report_dir", "replay_dir", "log_dir"):
        if baseline["config"].get(field):
            protected.append(Path(baseline["config"][field]).resolve())
    for path in protected:
        if output == path or output.is_relative_to(path) or path.is_relative_to(output):
            raise ValueError("extension output must be separate from baseline database/log/replay/report directories")
    # Artifact subdirectories must not resolve outside the isolated output root.
    for name in ("extension.sqlite", "reports", "logs", "replays", ".extension.lock"):
        if not (output / name).resolve().is_relative_to(output):
            raise ValueError("extension output contains a symlink outside its directory")
    database = output / "extension.sqlite"
    if database.exists() and database.samefile(baseline["source_db"]):
        raise ValueError("extension database cannot alias the source database")


def prepare_extension(
    source_db: str | Path, source_name: str, newcomer: PlayerConfig,
    output_dir: str | Path, *, cost_per_game: dict[str, float] | None = None,
    prior_sd: float = 400.0, shortlist_tolerance: float = 0.1,
    games_per_map_visit: int = 2,
    max_games_per_opponent: int | None = None,
    concurrency: int = 2, seed: int | None = None,
) -> ExtensionPlan:
    """Validate and plan without creating files or calling model providers."""
    use_saved_cap = max_games_per_opponent is None
    if max_games_per_opponent is None:
        max_games_per_opponent = DEFAULT_MAX_GAMES_PER_OPPONENT
    validate_game_limits(games_per_map_visit, max_games_per_opponent)
    if concurrency not in (1, 2):
        raise ValueError("concurrency must be 1 or 2; batches are sequential")
    if not math.isfinite(shortlist_tolerance) or not 0 <= shortlist_tolerance < 1:
        raise ValueError("shortlist_tolerance must be in [0, 1)")
    baseline = load_swiss_baseline(source_db, source_name)
    saved = baseline["config"]
    players = ([PlayerConfig.model_validate(p) for p in saved["players"]]
               if saved.get("players") else players_from_model_list(saved["models"]))
    if newcomer.id in {p.id for p in players}:
        raise ValueError("newcomer must have a new unique id; existing entrants cannot be reconfigured")
    if not newcomer.id.strip() or not newcomer.model.strip():
        raise ValueError("newcomer id and model must not be empty")
    players.append(newcomer)
    output = Path(output_dir).resolve()
    _protect_baseline(output, baseline)
    if output.name == "cumulative":
        raise ValueError("the cumulative directory is reserved for shared leaderboard reports")
    _protect_baseline(output.parent / "cumulative", baseline)
    fields = {k: v for k, v in saved.items() if k in TournamentConfig.model_fields}
    fields.update(
        name=f"{source_name}_extension", models=[p.id for p in players], players=players,
        teams=None, swap_sides=True, games_per_map=1, concurrency=concurrency,
        base_seed=seed if seed is not None else int(saved["base_seed"]) + 1_000_003,
        db_path=str(output / "extension.sqlite"), report_dir=str(output / "reports"),
        log_dir=str(output / "logs"), replay_dir=str(output / "replays"), skip_existing_games=False,
    )
    config = TournamentConfig.model_validate(fields)
    if not 0 <= config.base_seed < 2**62:
        raise ValueError("seed must be a nonnegative 62-bit integer")
    if not config.map_pool or len(set(config.map_pool)) != len(config.map_pool):
        raise ValueError("baseline map pool must be nonempty and unique")
    for map_name in config.map_pool:
        if Path(map_name).name != map_name:
            raise ValueError("invalid map name")
        data = load_map_data(map_name)
        if len(data.get("start_positions", [])) != 2:
            raise ValueError(f"{map_name!r} is not a two-player map")
    ids = config.player_ids()
    for game in baseline["games"]:
        _validate_result(game, ids[:-1])
    overrides = cost_per_game or {}
    costs, sources = _cost_estimates(players, baseline["games"],
                                     {p: cost for p, cost in overrides.items() if p in ids})
    # Validates the prior even when no match is requested.
    fit_gaussian_bradley_terry(ids, [], prior_sd=prior_sd)
    identity = config.model_dump(mode="json", exclude={"concurrency"})
    if set(overrides) - set(ids):
        identity["extension_cost_overrides"] = {p: c for p, c in overrides.items() if p not in ids}
    identity.update(
        algorithm_version=EXTENSION_VERSION, source_fingerprint=baseline["fingerprint"],
        newcomer=newcomer.id, prior_sd=prior_sd, shortlist_tolerance=shortlist_tolerance,
        games_per_map_visit=games_per_map_visit, max_games_per_opponent=max_games_per_opponent,
        cost_per_game=costs, game_version=GAME_VERSION, balance_hash=balance_hash(),
        map_hashes={m: fingerprint(load_map_data(m)) for m in config.map_pool},
    )
    plan = ExtensionPlan(baseline, newcomer.id, output, config, costs, sources,
                         prior_sd, shortlist_tolerance, games_per_map_visit, max_games_per_opponent,
                         identity, use_saved_cap=use_saved_cap)
    return _with_extensions(plan)


def _with_extensions(plan: ExtensionPlan) -> ExtensionPlan:
    """Rebuild the live roster. The immutable signature covers only Swiss + this entrant."""
    original = [PlayerConfig.model_validate(p) for p in plan.signature["players"]]
    known = {p.id for p in original}
    entrants, results, estimates = [], {}, {}
    reserved = Counter()
    if plan.cumulative_dir.is_symlink():
        raise ValueError("cumulative output cannot be a symlink")
    for path in sorted(plan.output_dir.parent.glob("*/extension.sqlite")):
        if path.parent == plan.output_dir:
            continue
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"extension database cannot be a symlink: {path}")
        with closing(ExtensionStore(path, readonly=True)) as store:
            signature = store.get("signature")
            if not signature:  # An empty database has no committed games.
                continue
            for key in ("source_fingerprint", "game_version", "balance_hash", "map_hashes", "prior_sd"):
                if signature.get(key) != plan.signature[key]:
                    raise ValueError(f"incompatible extension {path} ({key}); use a separate parent directory")
            player = signature["newcomer"]
            if player in known:
                raise ValueError(f"duplicate entrant {player!r} in {path}; resume its existing directory")
            known.add(player)
            batches, slots = store.batches(), store.slots()
            _validate_schedule(player, signature["base_seed"], plan.config.map_pool, batches, slots)
            # Reserve both seats even if only one game in a pair has finished.
            reserved[player] = 2 * sum(b["opponent"] == plan.newcomer for b in batches)
            games = [json.loads(s["result_json"]) for s in slots if s["result_json"] is not None]
            if not games:
                continue
            saved = [p for p in signature["players"] if p["id"] == player]
            if len(saved) != 1:
                raise ValueError(f"missing or ambiguous player configuration in {path}")
            entrants.append(PlayerConfig.model_validate(saved[0]))
            results[player] = games
            estimates[player] = signature["cost_per_game"][player]

    players = original[:-1] + entrants + original[-1:]
    ids = [p.id for p in players]
    config = plan.config.model_copy(update={"players": players, "models": ids})
    games = [game for group in results.values() for game in group]
    for game in games:
        _validate_result(game, ids)
    costs, sources = _cost_estimates(entrants, games, plan.signature.get("extension_cost_overrides", {}),
                                     fallbacks=estimates)
    return replace(plan, config=config, other_results=results, other_reserved_games=reserved,
                   cost_per_game={**plan.signature["cost_per_game"], **costs},
                   cost_sources={**{p.id: plan.cost_sources[p.id] for p in original}, **sources})


def _resume_plan(plan: ExtensionPlan, store: ExtensionStore, target: int) -> ExtensionPlan:
    saved = store.get("signature")
    if saved is None:
        return plan
    if plan.use_saved_cap and "max_games_per_opponent" in saved:
        cap = saved["max_games_per_opponent"]
        validate_game_limits(plan.games_per_map_visit, cap)
        plan = replace(plan, max_games_per_opponent=cap,
                       signature=dict(plan.signature, max_games_per_opponent=cap))
    if not store.matches_signature(plan.signature):
        raise ValueError("extension resume mismatch: source, entrant, game or selection settings changed")
    if target < store.get("target_games"):
        raise ValueError("extension game target cannot decrease")
    batches, slots = store.batches(), store.slots()
    counts = Counter(b["opponent"] for b in batches)
    own = Counter({p: 2 * count for p, count in counts.items()})
    reserved = max(own.values(), default=0)
    if plan.max_games_per_opponent < saved.get("max_games_per_opponent", DEFAULT_MAX_GAMES_PER_OPPONENT):
        reserved = max((own + plan.other_reserved_games).values(), default=0)
    if reserved > plan.max_games_per_opponent:
        raise ValueError(f"max_games_per_opponent must be at least {reserved} to cover already scheduled games")
    _validate_schedule(plan.newcomer, plan.config.base_seed, plan.config.map_pool, batches, slots)
    if any(b["opponent"] not in plan.config.player_ids()[:-1] for b in batches):
        raise ValueError("missing opponent in the cumulative leaderboard")
    return replace(plan, own_reserved_games=own)


def _validate_schedule(newcomer: str, base_seed: int, maps: list[str], batches: list[dict], slots: list[dict]) -> None:
    if [b["number"] for b in batches] != list(range(1, len(batches) + 1)) or len(slots) != 2 * len(batches):
        raise ValueError("corrupted extension schedule")
    for i, slot in enumerate(slots):
        batch = batches[i // 2]
        if (slot["game_index"] != i or slot["batch"] != i // 2 + 1 or slot["swapped"] != i % 2
                or slot["seed"] != base_seed + i * SEED_STRIDE
                or batch["opponent"] == newcomer or batch["map_name"] not in maps):
            raise ValueError("corrupted extension schedule")
        if slot["result_json"]:
            _check_scheduled_result(newcomer, batch, slot, json.loads(slot["result_json"]))
        elif slot["batch"] != len(batches):
            raise ValueError("unfinished batch precedes a later scheduled batch")


def _check_scheduled_result(newcomer: str, batch: dict, slot: dict, result: dict) -> None:
    _validate_result(result, [newcomer, batch["opponent"]])
    seats = (batch["opponent"], newcomer) if slot["swapped"] else (newcomer, batch["opponent"])
    if ((result["model_player1"], result["model_player2"]) != seats
            or result["seed"] != slot["seed"] or result["map_name"] != batch["map_name"]):
        raise ValueError("game result does not match its persisted schedule")


def _decision(plan: ExtensionPlan, results: list[dict], batches: list[dict]) -> dict:
    fit = fit_gaussian_bradley_terry(
        plan.config.player_ids(), plan.reference_games + results, prior_sd=plan.prior_sd,
    )
    selected, candidates = select_adaptive_pair(
        fit, plan.newcomer, plan.config.map_pool,
        [(b["opponent"], b["map_name"]) for b in batches], plan.cost_per_game,
        shortlist_tolerance=plan.shortlist_tolerance,
        other_reserved_games=plan.other_reserved_games,
        games_per_map_visit=plan.games_per_map_visit, max_games_per_opponent=plan.max_games_per_opponent,
    )
    return {"fit": fit.as_dict(), "max_games_per_opponent": plan.max_games_per_opponent,
            "selected": selected.as_dict() if selected else None,
            "candidates": [c.as_dict() for c in candidates]}


def _counts(plan: ExtensionPlan, results: list[dict]) -> dict:
    counts = {p: len(games) for p, games in plan.other_results.items()}
    if results:
        counts[plan.newcomer] = len(results)
    baseline = len(plan.baseline["games"])
    return {"baseline_games": baseline, "games_by_extension": dict(sorted(counts.items())),
            "total_games": baseline + sum(counts.values())}


def _standings(players: list[str], games: list[dict], prior_sd: float) -> dict:
    fit = fit_gaussian_bradley_terry(players, games, prior_sd=prior_sd)
    records = {p: Counter(wins=0, losses=0, draws=0) for p in fit.players}
    for game in games:
        p1, p2 = game["model_player1"], game["model_player2"]
        if game["result"] == "draw":
            records[p1]["draws"] += 1
            records[p2]["draws"] += 1
        else:
            winner, loser = (p1, p2) if game["result"] == "p1_win" else (p2, p1)
            records[winner]["wins"] += 1
            records[loser]["losses"] += 1
    model = fit.as_dict()
    deviations = model["standard_deviations"]
    ranking = [{"rank": i, "player": p, "rating": fit.ratings[p],
                "standard_deviation": deviations[p], **dict(records[p])}
               for i, p in enumerate(sorted(fit.players, key=lambda p: (-fit.ratings[p], p)), 1)]
    return {"ranking": ranking, "bradley_terry": model}


def _report(plan: ExtensionPlan, store: ExtensionStore, target: int) -> dict:
    results, batches = store.results(), store.batches()
    capacity = plan.maximum_new_games
    status = "complete" if len(results) >= target else "exhausted" if len(results) >= capacity else "running"
    return {
        "format": "adaptive_leaderboard_extension", "status": status,
        "source": {k: plan.baseline[k] for k in ("source_db", "source_name", "fingerprint")},
        "newcomer": plan.newcomer, **_counts(plan, results),
        "extension_games_completed": len(results), "target_games": target, "maximum_new_games": capacity,
        "games_per_map_visit": plan.games_per_map_visit, "max_games_per_opponent": plan.max_games_per_opponent,
        "batches_completed": len(results) // 2,
        "cost_per_player_game_usd": plan.cost_per_game, "cost_estimate_sources": plan.cost_sources,
        "selection": "local joint D-optimal gain; half-win draws retained in fit/curvature; no draw prediction",
        **_standings(plan.config.player_ids(), plan.reference_games + results, plan.prior_sd),
        "batches": [{**b, "decision": json.loads(b["decision_json"])} for b in batches],
        "games": results,
    }


def _save_report(plan: ExtensionPlan, store: ExtensionStore, target: int) -> dict:
    report = _report(plan, store, target)
    for b in report["batches"]:
        b.pop("decision_json", None)
    text = [f"Adaptive leaderboard extension: {plan.newcomer}",
            f"Source: {plan.baseline['source_name']} (unchanged)",
            f"New games: {report['extension_games_completed']}/{target}; status: {report['status']}",
            f"Games per map visit: {plan.games_per_map_visit}; maximum per opponent: {plan.max_games_per_opponent}"]
    _write_standings(Path(plan.config.report_dir), "leaderboard_extension", report, text)
    shared = {key: report[key] for key in ("source", "baseline_games", "games_by_extension",
                                           "total_games", "ranking", "bradley_terry")}
    shared["format"] = "cumulative_leaderboard"
    if not report["games"]:
        # Do not rank an entrant whose first game has not finished.
        shared.update(_standings(plan.config.player_ids()[:-1], plan.reference_games, plan.prior_sd))
    _write_standings(plan.cumulative_dir, "leaderboard", shared, [
        f"Cumulative leaderboard: {plan.baseline['source_name']}",
        f"Total games: {report['total_games']} ({report['baseline_games']} Swiss)",
        *(f"  {p}: {n} extension games" for p, n in report["games_by_extension"].items()),
    ])
    return report


def _write_standings(directory: Path, stem: str, report: dict, text: list[str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    text.extend(["Rating and SD use Gaussian-regularized BT with half-win draws.",
                 "SD is an approximate curvature measure, not a calibrated W-L-D interval.", "",
                 "Rank  Player                                      Rating       SD       W-L-D"])
    for row in report["ranking"]:
        text.append(f"{row['rank']:4d}  {row['player']:<42} {row['rating']:9.2f} {row['standard_deviation']:8.2f} "
                    f" {row['wins']}-{row['losses']}-{row['draws']}")
    for name, contents in ((stem + ".json", json.dumps(report, indent=2, allow_nan=False)),
                           (stem + ".txt", "\n".join(text) + "\n")):
        temporary = directory / (name + ".tmp")
        if temporary.is_symlink():
            raise ValueError("temporary report cannot be a symlink")
        temporary.write_text(contents, encoding="utf-8")
        temporary.replace(directory / name)


@contextmanager
def _output_lock(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".extension.lock").open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("another process is already running this extension") from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def run_leaderboard_extension(
    plan: ExtensionPlan, *, games: int, dry_run: bool = False,
    game_runner: Callable | None = None, progress: Callable | None = None,
) -> dict:
    """Run only the newcomer's games. Dry-run performs no writes or API calls."""
    if isinstance(games, bool) or not isinstance(games, int) or games < 2 or games % 2:
        raise ValueError("games must be a positive even target (at least 2)")
    current = load_swiss_baseline(plan.baseline["source_db"], plan.baseline["source_name"])
    if current["fingerprint"] != plan.baseline["fingerprint"]:
        raise ValueError("source changed after planning; prepare the extension again")
    _protect_baseline(plan.output_dir, plan.baseline)
    path = plan.output_dir / "extension.sqlite"
    if plan.output_dir.exists() and not path.exists():
        if any(p.name != ".extension.lock" for p in plan.output_dir.iterdir()):
            raise ValueError("new extension output must be empty")
    if dry_run:
        plan = _with_extensions(plan)
        store = ExtensionStore(path, readonly=True) if path.exists() else None
        try:
            if store:
                plan = _resume_plan(plan, store, games)
            results, batches = (store.results(), store.batches()) if store else ([], [])
            missing = [s for s in store.slots() if s["result_json"] is None] if store else []
            decision = (json.loads(batches[-1]["decision_json"]) if missing else
                        _decision(plan, results, batches) if len(results) < games else None)
            return {"dry_run": True, "newcomer": plan.newcomer, **_counts(plan, results),
                    "opponents": plan.config.player_ids()[:-1],
                    "extension_games_completed": len(results), "target_games": games,
                    "maximum_new_games": plan.maximum_new_games,
                    "games_per_map_visit": plan.games_per_map_visit,
                    "max_games_per_opponent": plan.max_games_per_opponent,
                    "pending_games": len(missing), "next_batch": decision,
                    "cost_estimate_sources": plan.cost_sources,
                    "output_dir": str(plan.output_dir)}
        finally:
            if store:
                store.close()
    runner = game_runner or run_scheduled_game
    # Serialize entrants in the same leaderboard, including updates to shared reports.
    with _output_lock(plan.cumulative_dir), _output_lock(plan.output_dir):
        plan = _with_extensions(plan)
        store = ExtensionStore(path)
        try:
            plan = _resume_plan(plan, store, games)
            store.initialize(plan.signature, plan.baseline, games)
            _save_report(plan, store, games)
            while len(store.results()) < games:
                batches = store.batches()
                missing = [s for s in store.slots() if s["result_json"] is None]
                if not missing:
                    decision = _decision(plan, store.results(), batches)
                    if decision["selected"] is None:
                        break
                    number = len(batches) + 1
                    start = (number - 1) * 2
                    seeds = tuple(plan.config.base_seed + (start + side) * SEED_STRIDE for side in (0, 1))
                    store.reserve(number, decision, seeds)
                    batches = store.batches()
                    missing = [s for s in store.slots() if s["result_json"] is None]
                batch = batches[-1]
                jobs = []
                for slot in missing:
                    attempt = store.begin_attempt(slot["game_index"])
                    game = ScheduledGame(
                        plan.newcomer, batch["opponent"], batch["map_name"], slot["seed"],
                        bool(slot["swapped"]), slot["game_index"], replay_rep_index=0,
                        replay_round_number=batch["number"],
                    )
                    config = plan.config.model_copy(update={
                        "log_dir": str(plan.output_dir / "logs" / f"attempt_{attempt:03d}"),
                        "replay_dir": str(plan.output_dir / "replays" / f"attempt_{attempt:03d}"),
                    })
                    jobs.append((slot, game, config))
                errors = []
                with ThreadPoolExecutor(max_workers=plan.config.concurrency) as pool:
                    futures = {pool.submit(runner, game, cfg): slot for slot, game, cfg in jobs}
                    for future in as_completed(futures):
                        slot = futures[future]
                        try:
                            _, result = future.result()
                            value = result.model_dump(mode="json")
                            _check_scheduled_result(plan.newcomer, batch, slot, value)
                            if not plan.config.store_tick_log:
                                value["tick_log"] = []
                            store.finish(slot["game_index"], value)
                            _save_report(plan, store, games)
                            if progress:
                                progress(len(store.results()), games, result)
                        except Exception as exc:
                            # Drain the other future so a completed partner game is not lost.
                            errors.append(exc)
                if errors:
                    raise RuntimeError("extension batch interrupted; completed games are saved; rerun to resume") from errors[0]
            return _save_report(plan, store, games)
        finally:
            store.close()
