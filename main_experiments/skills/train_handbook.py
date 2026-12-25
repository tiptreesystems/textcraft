#!/usr/bin/env python3
"""Teach a model to play better with a skill handbook, and evaluate the result.

``train`` repeats three steps: the student plays its opponents, a teacher model
reads all of the student's games so far, and the teacher writes a new handbook.
``evaluate`` plays a student with or without a handbook against any opponent.

Rerunning a command with the same --out-dir continues where it stopped.
"""

from __future__ import annotations

import argparse
import json
import sys
from importlib.resources import files
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from dotenv import load_dotenv

from textcraft.config.prompt import render_balance
from textcraft.skills.handbook import (
    Handbook,
    HandbookRef,
    load_handbook,
    save_handbook_generation,
)
from textcraft.teacher.codex_config import codex_session_config, load_codex_profiles
from textcraft.teacher.codex_runner import doctor, run_codex_teacher_session
from textcraft.teacher.litellm_runner import (
    LiteLLMTeacherSessionConfig,
    litellm_doctor,
    run_litellm_teacher_session,
)
from textcraft.teacher.session import (
    load_or_create_anonymizer_config,
    prepare_teacher_session,
    remap_handbook_sources,
)
from textcraft.tournament.config import MatchConfig
from textcraft.tournament.match import run_match
from textcraft.tournament.players import (
    PlayerConfig,
    PlayerMatchSettings,
    load_players_file,
    resolve_player_settings,
)
from textcraft.tournament.runner import run_parallel

LINEAGE_ID = "student"
BOTS = ["random", "economy", "rush", "defensive"]


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def player_settings(name: str, roster: list[PlayerConfig]) -> PlayerMatchSettings:
    """Resolve a roster id, a LiteLLM model name or a scripted bot name."""
    in_roster = any(player.id == name for player in roster)
    return resolve_player_settings(
        name,
        players=roster if in_roster else None,
        history_window=1,
        order_history_window=0,
        enable_scratchpad=False,
        temperature=1.0,
        prompt_cache_mode="auto",
        max_tokens=10_240,
        max_retries=4,
        max_turn_time=600.0,
    )


def play_game(
    args: argparse.Namespace,
    *,
    opponent: str,
    seed: int,
    seat: int,
    handbook: Path | None,
    game_dir: Path,
) -> dict[str, Any]:
    """Play one game, or return its saved result."""
    result_path = game_dir / "result.json"
    if result_path.exists():
        return json.loads(result_path.read_text(encoding="utf-8"))

    student = player_settings(args.student, args.roster)
    rival = player_settings(opponent, args.roster)
    players = (student, rival) if seat == 1 else (rival, student)
    skills = HandbookRef(path=str(handbook)) if handbook else None
    config = MatchConfig(
        map_name=args.map,
        max_ticks=args.max_ticks,
        tick_timeout=300.0,
        seed=seed,
        log_dir=str(game_dir),
        save_replay_dir=str(game_dir),
        skills_p1=skills if seat == 1 else None,
        skills_p2=skills if seat == 2 else None,
    )
    result = run_match(
        players[0].model,
        players[1].model,
        config,
        player_p1=players[0],
        player_p2=players[1],
    )
    if result.winner is None:
        outcome = "draw"
    else:
        outcome = "win" if result.winner == seat else "loss"
    row = {
        **result.model_dump(exclude={"tick_log"}),
        "skilled_seat": seat,
        "skilled_outcome": outcome,
        "opponent": opponent,
        "configured_max_ticks": args.max_ticks,
    }
    write_json(result_path, row)
    print(
        f"  {opponent}: seed {seed}, student P{seat}, {outcome} "
        f"at tick {result.final_tick}",
        flush=True,
    )
    return row


def record(rows: list[dict[str, Any]]) -> str:
    """Wins, losses and draws as W-L-D."""
    return "-".join(
        str(sum(row["skilled_outcome"] == outcome for row in rows))
        for outcome in ("win", "loss", "draw")
    )


def check_settings(args: argparse.Namespace, keys: tuple[str, ...]) -> None:
    """Refuse to continue a saved run with different settings."""
    settings = {key: getattr(args, key) for key in keys}
    path = args.out_dir / "settings.json"
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved != settings:
            raise SystemExit(
                f"{path} has different settings; use a new --out-dir.\n"
                f"saved:     {saved}\nrequested: {settings}"
            )
    else:
        write_json(path, settings)


def handbook_path(out_dir: Path, generation: int) -> Path:
    return out_dir / "handbooks" / LINEAGE_ID / f"gen_{generation}.json"


def resolve_teacher_backend(
    teacher: str,
    requested_backend: str = "auto",
) -> tuple[str, str]:
    """Return ``(backend, resolved_target)`` for a teacher specification.

    ``backend`` is either ``"codex"`` (where ``resolved_target`` is a profile
    name in ``codex_profiles.json``) or ``"litellm"`` (where
    ``resolved_target`` is a LiteLLM model string).
    """
    profiles = load_codex_profiles().profiles
    is_profile = teacher in profiles

    if requested_backend == "codex":
        if not is_profile:
            raise SystemExit(
                f"unknown Codex teacher profile {teacher!r}; available: "
                f"{', '.join(sorted(profiles))}. Use --teacher-backend litellm "
                "for arbitrary LiteLLM models."
            )
        return "codex", teacher

    if requested_backend == "litellm":
        if is_profile:
            profile = profiles[teacher]
            model = profile.model
            if profile.provider.id == "openrouter" and not model.startswith("openrouter/"):
                model = f"openrouter/{model}"
            return "litellm", model
        return "litellm", teacher

    # auto: prefer Codex when a named profile is requested and Codex CLI matches;
    # otherwise use LiteLLM directly (no pinned Codex CLI required).
    if is_profile:
        try:
            check = doctor(teacher)
            if check.get("version_matches"):
                return "codex", teacher
        except (OSError, RuntimeError):
            pass
        profile = profiles[teacher]
        model = profile.model
        if profile.provider.id == "openrouter" and not model.startswith("openrouter/"):
            model = f"openrouter/{model}"
        return "litellm", model
    return "litellm", teacher


def teach(args: argparse.Namespace, generation: int) -> Handbook:
    """Write handbook ``generation`` from every training game played so far."""
    target = handbook_path(args.out_dir, generation)
    if target.exists():
        return load_handbook(target)

    rules = files("textcraft").joinpath("agents/system_prompt.md")
    session_dir = args.out_dir / "teacher_sessions" / f"gen_{generation:02d}"
    prepared = prepare_teacher_session(
        training_dir=args.out_dir / "training",
        session_dir=session_dir,
        anonymizer_config=load_or_create_anonymizer_config(
            args.out_dir / "anonymizer.json",
            real_opponent_names=args.opponents,
        ),
        real_opponent_names=args.opponents,
        student_system_prompt=render_balance(rules.read_text(encoding="utf-8")),
        handbook_char_cap=args.handbook_chars,
        max_skills=args.max_skills,
        max_tool_calls=args.teacher_tool_calls,
        max_total_tokens=250_000,
        max_usd=12.0,
    )
    backend, resolved_target = resolve_teacher_backend(
        args.teacher, getattr(args, "teacher_backend", "auto")
    )
    if backend == "codex":
        config = codex_session_config(
            resolved_target,
            lineage_id=LINEAGE_ID,
            generation=generation,
            evidence_roots=[prepared.evidence_root],
            timeout_seconds=args.teacher_timeout,
        ).model_copy(
            update={
                "max_tool_calls": args.teacher_tool_calls,
                "handbook_char_cap": args.handbook_chars,
                "max_skills": args.max_skills,
            }
        )
        result = run_codex_teacher_session(
            config=config,
            session_dir=session_dir,
            system_prompt=prepared.system_prompt,
            task_prompt=prepared.task_prompt,
        )
    else:
        config = LiteLLMTeacherSessionConfig(
            model=resolved_target,
            model_route=resolved_target,
            lineage_id=LINEAGE_ID,
            generation=generation,
            evidence_roots=[prepared.evidence_root],
            timeout_seconds=args.teacher_timeout,
            max_tool_calls=args.teacher_tool_calls,
            handbook_char_cap=args.handbook_chars,
            max_skills=args.max_skills,
        )
        result = run_litellm_teacher_session(
            config=config,
            session_dir=session_dir,
            system_prompt=prepared.system_prompt,
            task_prompt=prepared.task_prompt,
        )
    if result.status != "success" or result.handbook is None:
        raise SystemExit(
            f"teacher session failed ({result.status}): {result.error}\n"
            "Rerun the same command to try again."
        )
    print(
        f"  teacher ({result.backend}): {result.tool_calls_used} tool calls, "
        f"about ${result.estimated_cost_usd:.2f}"
    )
    return save_handbook_generation(
        remap_handbook_sources(result.handbook, prepared.source_game_mapping),
        store_dir=args.out_dir / "handbooks",
        char_cap=args.handbook_chars,
    )


def check_teacher(args: argparse.Namespace) -> None:
    """Check teacher readiness without making model calls."""
    backend, resolved_target = resolve_teacher_backend(
        args.teacher, getattr(args, "teacher_backend", "auto")
    )
    if backend == "codex":
        try:
            check = doctor(resolved_target)
        except (OSError, RuntimeError) as exc:
            raise SystemExit(f"could not run the Codex CLI: {exc}") from exc
        if not check["ok"]:
            raise SystemExit(f"teacher is not ready:\n{json.dumps(check, indent=2)}")
        print(f"teacher is ready: {check['model']} on {check['codex_version']}")
        return

    check = litellm_doctor(resolved_target)
    if not check["ok"]:
        raise SystemExit(f"teacher is not ready:\n{json.dumps(check, indent=2)}")
    print(f"teacher is ready: {check['model']} on litellm")


def train(args: argparse.Namespace) -> None:
    check_teacher(args)
    check_settings(
        args,
        (
            "student",
            "opponents",
            "map",
            "max_ticks",
            "seed",
            "teacher",
            "handbook_chars",
            "max_skills",
        ),
    )
    for generation in range(args.generations):
        handbook = handbook_path(args.out_dir, generation) if generation else None
        print(f"Generation {generation + 1}/{args.generations}")
        rows = run_parallel(
            list(enumerate(args.opponents)),
            lambda item: play_game(
                args,
                opponent=item[1],
                seed=args.seed + generation * len(args.opponents) + item[0],
                seat=1 + (generation + item[0]) % 2,
                handbook=handbook,
                game_dir=args.out_dir
                / "training"
                / f"gen_{generation:02d}"
                / f"game_{item[0]:02d}",
            ),
            max_workers=args.concurrency,
        )
        print(f"  training record (W-L-D): {record(rows)}")
        new = teach(args, generation + 1)
        print(f"  handbook {generation + 1}: {len(new.skills)} skills")
    print(f"Handbooks are in {args.out_dir / 'handbooks' / LINEAGE_ID}")


def evaluate(args: argparse.Namespace) -> None:
    if args.handbook and not Path(args.handbook).is_file():
        raise SystemExit(f"handbook not found: {args.handbook}")
    check_settings(args, ("student", "opponent", "handbook", "map", "max_ticks", "seed"))
    games = [(args.seed + i, seat) for i in range(args.seeds) for seat in (1, 2)]
    rows = run_parallel(
        games,
        lambda game: play_game(
            args,
            opponent=args.opponent,
            seed=game[0],
            seat=game[1],
            handbook=Path(args.handbook) if args.handbook else None,
            game_dir=args.out_dir / f"seed_{game[0]}_p{game[1]}",
        ),
        max_workers=args.concurrency,
    )
    print(f"{args.student} vs {args.opponent} (W-L-D): {record(rows)}")


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--student", required=True, help="Player id from --players-file, or a LiteLLM model"
    )
    shared.add_argument("--players-file", help="Roster with player settings (JSON or YAML)")
    shared.add_argument("--map", default="simple_2p")
    shared.add_argument("--max-ticks", type=positive_int, default=200)
    shared.add_argument("--seed", type=int, default=1000)
    shared.add_argument("--concurrency", type=positive_int, default=4)
    shared.add_argument("--out-dir", type=Path, required=True)

    teacher = argparse.ArgumentParser(add_help=False)
    teacher.add_argument(
        "--teacher",
        default="sol",
        help=(
            "Profile in textcraft/teacher/codex_profiles.json "
            f"({', '.join(sorted(load_codex_profiles().profiles))}) "
            "or any LiteLLM provider/model identifier (default: sol)"
        ),
    )
    teacher.add_argument(
        "--teacher-backend",
        default="auto",
        choices=("auto", "codex", "litellm"),
        help=(
            "Teacher runtime: 'litellm' calls LiteLLM directly (no Codex CLI "
            "required), 'codex' requires pinned Codex CLI 0.146.1, 'auto' "
            "uses Codex for named profiles when installed and LiteLLM otherwise"
        ),
    )

    check = commands.add_parser(
        "check", parents=[teacher], help="Check the teacher setup without model calls"
    )
    check.set_defaults(run=check_teacher)

    run = commands.add_parser("train", parents=[shared, teacher], help="Train handbooks")
    run.add_argument(
        "--opponents",
        nargs="+",
        default=BOTS,
        help=f"One game each per generation (default: {' '.join(BOTS)})",
    )
    run.add_argument("--generations", type=positive_int, default=12)
    run.add_argument("--teacher-tool-calls", type=positive_int, default=100)
    run.add_argument("--teacher-timeout", type=float, default=1800.0)
    run.add_argument("--handbook-chars", type=positive_int, default=8000)
    run.add_argument("--max-skills", type=positive_int, default=8)
    run.set_defaults(run=train)

    test = commands.add_parser("evaluate", parents=[shared], help="Evaluate a student")
    test.add_argument("--opponent", required=True, help="Player id, model or bot")
    test.add_argument(
        "--handbook",
        help="Handbook .json or .md file; omit to play without one",
    )
    test.add_argument(
        "--seeds", type=positive_int, default=10, help="Seeds, each played from both seats"
    )
    test.set_defaults(run=evaluate)
    return parser


def main() -> None:
    load_dotenv()
    args = build_parser().parse_args()
    players_file = getattr(args, "players_file", None)
    args.roster = load_players_file(players_file) if players_file else []
    args.run(args)


if __name__ == "__main__":
    main()
