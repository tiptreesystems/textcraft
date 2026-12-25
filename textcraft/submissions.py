"""Validate and benchmark community ScriptedAgent bots and skill handbooks."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from textcraft.agents.base import ScriptedAgent
from textcraft.agents.scripted import make_scripted_agent
from textcraft.engine.game import initialize_game
from textcraft.engine.turn_manager import TurnManager
from textcraft.skills.handbook import HandbookRef, resolve_skill_prompt_ref
from textcraft.tournament.match import load_map_data
from textcraft.version import GAME_VERSION


DEFAULT_OPPONENTS = ("random", "economy", "defensive", "rush")
DEFAULT_MAPS = ("simple_2p", "bottleneck_2p")
MAX_MEAN_TICK_MS = 200.0


class SubmissionManifest(BaseModel):
    """Metadata and entrypoint for one community submission."""

    name: str
    authors: list[str] = Field(min_length=1)
    type: Literal["scripted_bot", "skill_handbook"]
    description: str
    game_version: str = GAME_VERSION

    # scripted_bot fields
    entrypoint: str | None = None

    # skill_handbook fields
    handbook_path: str | None = None
    recommended_student: str | None = None
    char_cap: int = 8000

    @model_validator(mode="after")
    def _validate_type_fields(self) -> "SubmissionManifest":
        if self.type == "scripted_bot":
            if not self.entrypoint or ":" not in self.entrypoint:
                raise ValueError(
                    "scripted_bot submissions require entrypoint='file.py:ClassName'"
                )
        elif self.type == "skill_handbook":
            if not self.handbook_path:
                raise ValueError(
                    "skill_handbook submissions require handbook_path='handbook.skill.md'"
                )
        return self


@dataclass
class OpponentStats:
    wins: int = 0
    losses: int = 0
    draws: int = 0
    total_ticks: int = 0

    @property
    def games(self) -> int:
        return self.wins + self.losses + self.draws

    @property
    def score(self) -> float:
        return (self.wins + 0.5 * self.draws) / self.games if self.games else 0.0


@dataclass
class SubmissionEvalReport:
    slug: str
    manifest: SubmissionManifest
    valid: bool
    summary: str
    char_count: int | None = None
    by_opponent: dict[str, OpponentStats] = field(default_factory=dict)
    total_games: int = 0
    total_wins: int = 0
    total_losses: int = 0
    total_draws: int = 0
    mean_tick_ms: float = 0.0
    max_tick_ms: float = 0.0

    @property
    def win_rate(self) -> float:
        return (
            (self.total_wins + 0.5 * self.total_draws) / self.total_games
            if self.total_games
            else 0.0
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.manifest.name,
            "authors": self.manifest.authors,
            "type": self.manifest.type,
            "valid": self.valid,
            "summary": self.summary,
            "char_count": self.char_count,
            "total_games": self.total_games,
            "total_wins": self.total_wins,
            "total_losses": self.total_losses,
            "total_draws": self.total_draws,
            "score": round(self.win_rate, 4),
            "mean_tick_ms": round(self.mean_tick_ms, 3),
            "max_tick_ms": round(self.max_tick_ms, 3),
            "by_opponent": {
                opp: {
                    "wins": s.wins,
                    "losses": s.losses,
                    "draws": s.draws,
                    "score": round(s.score, 4),
                    "mean_ticks": round(s.total_ticks / s.games, 1) if s.games else 0.0,
                }
                for opp, s in self.by_opponent.items()
            },
        }


class _TimedAgent(ScriptedAgent):
    """Wraps a ScriptedAgent to measure per-tick wall-clock latency."""

    def __init__(self, inner: ScriptedAgent):
        self.inner = inner
        self.tick_ms: list[float] = []

    def get_orders(self, game_state: Any, player_id: int) -> list[dict[str, Any]]:
        t0 = time.perf_counter()
        orders = self.inner.get_orders(game_state, player_id)
        self.tick_ms.append((time.perf_counter() - t0) * 1000.0)
        if not isinstance(orders, list):
            raise TypeError(
                f"{type(self.inner).__name__}.get_orders must return a list, got {type(orders).__name__}"
            )
        return orders


def _safe_subpath(root: Path, rel: str) -> Path:
    resolved_root = root.resolve()
    target = (resolved_root / rel).resolve()
    if resolved_root != target and resolved_root not in target.parents:
        raise ValueError(f"path {rel!r} escapes submission directory {resolved_root}")
    return target


def load_scripted_bot_class(submission_dir: Path, entrypoint: str) -> type[ScriptedAgent]:
    file_rel, class_name = entrypoint.split(":", 1)
    module_path = _safe_subpath(submission_dir, file_rel)
    if not module_path.is_file():
        raise FileNotFoundError(f"bot entrypoint file not found: {module_path}")

    mod_name = f"textcraft_submission_{submission_dir.name}_{module_path.stem}"
    spec = importlib.util.spec_from_file_location(mod_name, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"could not load module spec from {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)

    cls = getattr(module, class_name, None)
    if not isinstance(cls, type) or not issubclass(cls, ScriptedAgent):
        raise TypeError(
            f"{entrypoint!r} must resolve to a ScriptedAgent subclass"
        )
    return cls


def _instantiate_bot(cls: type[ScriptedAgent], seed: int) -> ScriptedAgent:
    try:
        return cls(seed=seed)
    except TypeError:
        return cls()


def validate_submission(submission_dir: Path) -> tuple[SubmissionManifest, int | None]:
    """Load and validate a submission directory; returns (manifest, char_count)."""
    manifest_path = submission_dir / "submission.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"missing {manifest_path}")
    manifest = SubmissionManifest.model_validate_json(
        manifest_path.read_text(encoding="utf-8")
    )

    if manifest.type == "scripted_bot":
        assert manifest.entrypoint is not None
        bot_cls = load_scripted_bot_class(submission_dir, manifest.entrypoint)
        bot = _instantiate_bot(bot_cls, seed=1)
        map_data = load_map_data("simple_2p")
        engine = initialize_game(map_data, seed=1)
        orders = bot.get_orders(engine.state, 1)
        if not isinstance(orders, list):
            raise TypeError("bot.get_orders must return a list of order dicts")
        for order in orders:
            if not isinstance(order, dict):
                raise TypeError("every order returned by bot.get_orders must be a dict")
        return manifest, None

    assert manifest.handbook_path is not None
    hb_path = _safe_subpath(submission_dir, manifest.handbook_path)
    if not hb_path.is_file():
        raise FileNotFoundError(f"handbook file not found: {hb_path}")
    resolved = resolve_skill_prompt_ref(HandbookRef(path=str(hb_path)))
    if resolved is None or not resolved.text.strip():
        raise ValueError(f"handbook file is empty: {hb_path}")
    char_count = len(resolved.text)
    if char_count > manifest.char_cap:
        raise ValueError(
            f"handbook length {char_count} exceeds char_cap {manifest.char_cap}"
        )
    return manifest, char_count


def evaluate_submission(
    submission_dir: Path,
    *,
    opponents: tuple[str, ...] = DEFAULT_OPPONENTS,
    maps: tuple[str, ...] = DEFAULT_MAPS,
    seeds: int = 2,
    max_ticks: int = 200,
    max_mean_tick_ms: float = MAX_MEAN_TICK_MS,
) -> SubmissionEvalReport:
    """Validate a submission and (for scripted_bot) run the CPU gauntlet."""
    slug = submission_dir.name
    manifest, char_count = validate_submission(submission_dir)

    if manifest.type == "skill_handbook":
        assert char_count is not None
        student_note = (
            f" (target: {manifest.recommended_student})"
            if manifest.recommended_student
            else ""
        )
        return SubmissionEvalReport(
            slug=slug,
            manifest=manifest,
            valid=True,
            char_count=char_count,
            summary=f"Valid handbook: {char_count}/{manifest.char_cap} chars{student_note}",
        )

    assert manifest.entrypoint is not None
    bot_cls = load_scripted_bot_class(submission_dir, manifest.entrypoint)
    by_opponent = {opp: OpponentStats() for opp in opponents}
    all_tick_ms: list[float] = []

    for map_name in maps:
        map_data = load_map_data(map_name)
        for opp in opponents:
            stats = by_opponent[opp]
            for seed_idx in range(seeds):
                game_seed = 1000 + seed_idx
                for seat in (1, 2):
                    challenger = _TimedAgent(_instantiate_bot(bot_cls, seed=game_seed + seat))
                    opponent_agent = make_scripted_agent(opp, seed=game_seed + (3 - seat))
                    engine = initialize_game(map_data, seed=game_seed)
                    agents = (
                        {1: challenger, 2: opponent_agent}
                        if seat == 1
                        else {1: opponent_agent, 2: challenger}
                    )
                    tm = TurnManager(engine, agents)
                    for _ in range(max_ticks):
                        if engine.state.game_over:
                            break
                        tm.play_tick()
                    all_tick_ms.extend(challenger.tick_ms)
                    stats.total_ticks += engine.state.tick
                    if engine.state.winner is None:
                        stats.draws += 1
                    elif engine.state.winner == seat:
                        stats.wins += 1
                    else:
                        stats.losses += 1

    total_wins = sum(s.wins for s in by_opponent.values())
    total_losses = sum(s.losses for s in by_opponent.values())
    total_draws = sum(s.draws for s in by_opponent.values())
    total_games = total_wins + total_losses + total_draws
    mean_ms = sum(all_tick_ms) / len(all_tick_ms) if all_tick_ms else 0.0
    max_ms = max(all_tick_ms) if all_tick_ms else 0.0
    within_budget = mean_ms <= max_mean_tick_ms

    report = SubmissionEvalReport(
        slug=slug,
        manifest=manifest,
        valid=within_budget,
        by_opponent=by_opponent,
        total_games=total_games,
        total_wins=total_wins,
        total_losses=total_losses,
        total_draws=total_draws,
        mean_tick_ms=mean_ms,
        max_tick_ms=max_ms,
        summary=(
            f"{total_wins}-{total_losses}-{total_draws} "
            f"({100.0 * (total_wins + 0.5 * total_draws) / max(1, total_games):.1f}% score, "
            f"{mean_ms:.2f} ms/tick)"
        ),
    )
    if not within_budget:
        report.summary += f" [EXCEEDED {max_mean_tick_ms:.0f} ms/tick latency cap]"
    return report


def render_markdown_report(reports: list[SubmissionEvalReport]) -> str:
    lines = ["## TextCraft Submission Evaluation", ""]
    if not reports:
        lines.append("No submissions found.")
        return "\n".join(lines) + "\n"

    lines.append("| Submission | Type | Authors | Status | Result |")
    lines.append("| --- | --- | --- | --- | --- |")
    for r in reports:
        status = "PASS" if r.valid else "FAIL"
        authors = ", ".join(r.manifest.authors)
        lines.append(
            f"| `{r.slug}` ({r.manifest.name}) | `{r.manifest.type}` | {authors} | {status} | {r.summary} |"
        )

    bot_reports = [r for r in reports if r.manifest.type == "scripted_bot"]
    for r in bot_reports:
        lines.extend(
            [
                "",
                f"### `{r.slug}` vs Built-in Bots",
                "",
                "| Opponent | W-L-D | Score | Avg Ticks |",
                "| --- | --- | ---: | ---: |",
            ]
        )
        for opp, s in r.by_opponent.items():
            avg_ticks = s.total_ticks / s.games if s.games else 0.0
            lines.append(
                f"| `{opp}` | {s.wins}-{s.losses}-{s.draws} | {100.0 * s.score:.1f}% | {avg_ticks:.1f} |"
            )
    return "\n".join(lines) + "\n"


def discover_submissions(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        p.parent for p in root.glob("*/submission.json") if p.is_file()
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate and benchmark community TextCraft submissions."
    )
    parser.add_argument(
        "submission_dir",
        nargs="?",
        type=Path,
        help="Path to one submission directory containing submission.json",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Evaluate every submission under --submissions-root",
    )
    parser.add_argument(
        "--submissions-root",
        type=Path,
        default=Path("submissions"),
        help="Root directory scanned by --all (default: submissions)",
    )
    parser.add_argument(
        "--maps",
        nargs="+",
        default=list(DEFAULT_MAPS),
        help=f"Maps for scripted_bot gauntlet (default: {' '.join(DEFAULT_MAPS)})",
    )
    parser.add_argument(
        "--opponents",
        nargs="+",
        default=list(DEFAULT_OPPONENTS),
        help=f"Built-in bot opponents (default: {' '.join(DEFAULT_OPPONENTS)})",
    )
    parser.add_argument(
        "--seeds",
        type=int,
        default=2,
        help="Seeds per map/opponent, each played from both seats (default: 2)",
    )
    parser.add_argument(
        "--max-ticks",
        type=int,
        default=200,
        help="Maximum ticks per gauntlet game (default: 200)",
    )
    parser.add_argument("--json-out", type=Path, help="Write JSON report to this path")
    parser.add_argument(
        "--markdown-out", type=Path, help="Write Markdown scorecard to this path"
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if args.all:
        targets = discover_submissions(args.submissions_root)
    elif args.submission_dir is not None:
        targets = [args.submission_dir]
    else:
        raise SystemExit("Pass a submission directory or --all.")

    reports: list[SubmissionEvalReport] = []
    for target in targets:
        report = evaluate_submission(
            target,
            opponents=tuple(args.opponents),
            maps=tuple(args.maps),
            seeds=args.seeds,
            max_ticks=args.max_ticks,
        )
        reports.append(report)

    md = render_markdown_report(reports)
    print(md, end="")

    if args.markdown_out:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(md, encoding="utf-8")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps([r.to_dict() for r in reports], indent=2) + "\n",
            encoding="utf-8",
        )

    if any(not r.valid for r in reports):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
