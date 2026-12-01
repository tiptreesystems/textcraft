"""Path-jailed read access to training-game evidence directories.

The sandbox is the information-hygiene boundary: a teacher session can only
read files beneath the configured roots, so probe and evaluation logs stay
invisible by construction.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Sequence


class SandboxViolation(ValueError):
    """Raised when a tool argument tries to reach outside the sandbox roots."""


class LogSandbox:
    """Read-only file access restricted to a set of evidence root directories."""

    def __init__(self, roots: Sequence[Path | str]):
        resolved = [Path(root).resolve() for root in roots]
        if not resolved:
            raise ValueError("LogSandbox requires at least one root directory")
        for root in resolved:
            if not root.is_dir():
                raise ValueError(f"sandbox root is not a directory: {root}")
        self.roots = resolved

    def resolve(self, rel_path: str) -> Path:
        """Resolve a relative path inside one of the roots or raise."""
        candidate = Path(rel_path)
        if candidate.is_absolute():
            raise SandboxViolation(f"absolute paths are not allowed: {rel_path}")
        if any(part == ".." for part in candidate.parts):
            raise SandboxViolation(f"path traversal is not allowed: {rel_path}")
        for root in self.roots:
            resolved = (root / candidate).resolve()
            if not resolved.is_relative_to(root):
                # A symlink inside the root pointed outside it.
                raise SandboxViolation(f"path escapes the evidence directory: {rel_path}")
            if resolved.is_file():
                return resolved
        raise SandboxViolation(f"file not found in the evidence directory: {rel_path}")

    def list_games(self) -> list[dict[str, Any]]:
        """One metadata row per game (a directory containing result.json)."""
        games: list[dict[str, Any]] = []
        for root in self.roots:
            for result_path in sorted(root.glob("**/result.json")):
                game_dir = result_path.parent
                try:
                    row = json.loads(result_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    row = {}
                seat = row.get("skilled_seat")
                outcome = row.get("skilled_outcome")
                opponent = row.get("opponent")
                if opponent is None and seat in (1, 2):
                    opponent = row.get("model_player2" if seat == 1 else "model_player1")
                call_logs = (
                    len(list((game_dir / f"p{seat}").glob("call_*.json"))) if seat else 0
                )
                games.append(
                    {
                        "game_dir": game_dir.relative_to(root).as_posix(),
                        "opponent_bot": opponent,
                        "student_seat": seat,
                        "student_outcome": outcome,
                        "final_tick": row.get("final_tick"),
                        "handbook_generation": row.get("handbook_generation"),
                        "has_digest": (game_dir / "digest.md").is_file(),
                        "has_replay": (game_dir / "replay.json").is_file(),
                        "call_log_count": call_logs,
                    }
                )
        return sorted(games, key=lambda item: item["game_dir"])

    def read_lines(
        self,
        rel_path: str,
        *,
        start_line: int = 1,
        end_line: int | None = None,
        max_lines: int,
        max_line_chars: int,
    ) -> str:
        """Return a numbered line range of a file, truncating long lines."""
        path = self.resolve(rel_path)
        if start_line < 1:
            raise SandboxViolation("start_line must be >= 1")
        stop = start_line + max_lines - 1
        if end_line is not None:
            if end_line < start_line:
                raise SandboxViolation("end_line must be >= start_line")
            stop = min(stop, end_line)

        rendered: list[str] = []
        total_lines = 0
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for number, line in enumerate(handle, start=1):
                total_lines = number
                if number < start_line or number > stop:
                    continue
                text = line.rstrip("\n")
                if len(text) > max_line_chars:
                    text = text[:max_line_chars] + " …[line truncated]"
                rendered.append(f"{number}: {text}")
        if not rendered:
            return f"(no lines in range {start_line}-{stop}; file has {total_lines} lines)"
        header = f"{rel_path} lines {start_line}-{min(stop, total_lines)} of {total_lines}"
        body = "\n".join(rendered)
        if total_lines > stop and (end_line is None or end_line > stop):
            body += f"\n…[{total_lines - stop} more lines; raise start_line to continue]"
        return f"{header}\n{body}"

    def grep(
        self,
        pattern: str,
        *,
        path_glob: str = "**/*.json",
        max_matches: int,
        window_chars: int,
        max_line_chars: int,
    ) -> str:
        """Regex-search files matching a relative glob; return context windows."""
        try:
            regex = re.compile(pattern)
        except re.error as exc:
            raise SandboxViolation(f"invalid regex: {exc}") from exc
        glob_path = Path(path_glob)
        if glob_path.is_absolute() or any(part == ".." for part in glob_path.parts):
            raise SandboxViolation(f"invalid path_glob: {path_glob}")

        matches: list[str] = []
        truncated = False
        for root in self.roots:
            for path in sorted(root.glob(path_glob)):
                if not path.is_file() or not path.resolve().is_relative_to(root):
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                rel = path.relative_to(root).as_posix()
                for match in regex.finditer(text):
                    if len(matches) >= max_matches:
                        truncated = True
                        break
                    start = max(0, match.start() - window_chars)
                    end = min(len(text), match.end() + window_chars)
                    window = text[start:end].replace("\n", "\\n")
                    if len(window) > max_line_chars:
                        window = window[:max_line_chars] + " …[window truncated]"
                    matches.append(f"{rel}:{match.start()}: …{window}…")
                if truncated:
                    break
            if truncated:
                break
        if not matches:
            return f"(no matches for {pattern!r} in {path_glob})"
        body = "\n".join(matches)
        if truncated:
            body += f"\n…[stopped at {max_matches} matches; narrow the pattern or glob]"
        return body
