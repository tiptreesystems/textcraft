"""Tool schemas and dispatcher for the neutral teacher session.

Four tools, identical for every teacher model: list_games, read_file,
grep_logs, and write_handbook. The dispatcher never raises — every failure
becomes an error result fed back to the model, which retries within budget.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from pydantic import BaseModel

from textcraft.skills.handbook import Handbook, build_skill_entry, enforce_char_cap
from textcraft.teacher.config import TeacherToolConfig
from textcraft.teacher.sandbox import LogSandbox, SandboxViolation


class ToolOutcome(BaseModel):
    """Result of one dispatched tool call."""

    content: str
    is_error: bool = False
    handbook: Optional[Handbook] = None
    rationale: str = ""


class ToolDispatcher:
    """Executes tool calls against the sandbox; never raises."""

    def __init__(
        self,
        *,
        sandbox: LogSandbox,
        config: TeacherToolConfig,
        source_game_ids: list[str],
    ):
        self.sandbox = sandbox
        self.config = config
        self.source_game_ids = list(source_game_ids)

    def dispatch(self, name: str, arguments_raw: str) -> ToolOutcome:
        try:
            arguments = json.loads(arguments_raw) if arguments_raw.strip() else {}
        except json.JSONDecodeError as exc:
            return ToolOutcome(content=f"ERROR: tool arguments are not valid JSON: {exc}", is_error=True)
        if not isinstance(arguments, dict):
            return ToolOutcome(content="ERROR: tool arguments must be a JSON object", is_error=True)

        handler = {
            "list_games": self._list_games,
            "read_file": self._read_file,
            "grep_logs": self._grep_logs,
            "write_handbook": self._write_handbook,
        }.get(name)
        if handler is None:
            return ToolOutcome(
                content=f"ERROR: unknown tool {name!r}; available: list_games, read_file, grep_logs, write_handbook",
                is_error=True,
            )
        try:
            outcome = handler(arguments)
        except SandboxViolation as exc:
            outcome = ToolOutcome(content=f"ERROR: {exc}", is_error=True)
        except (TypeError, ValueError, OSError) as exc:
            outcome = ToolOutcome(content=f"ERROR: {type(exc).__name__}: {exc}", is_error=True)
        return self._clip(outcome)

    def _clip(self, outcome: ToolOutcome) -> ToolOutcome:
        cap = self.config.tool_result_max_chars
        if len(outcome.content) > cap:
            outcome = outcome.model_copy(
                update={
                    "content": outcome.content[:cap]
                    + f"\n[TRUNCATED: result exceeded {cap} chars]"
                }
            )
        return outcome

    def _list_games(self, arguments: dict[str, Any]) -> ToolOutcome:
        return ToolOutcome(content=render_games_listing(self.sandbox))

    def _read_file(self, arguments: dict[str, Any]) -> ToolOutcome:
        path = arguments.get("path")
        if not isinstance(path, str) or not path.strip():
            return ToolOutcome(content="ERROR: read_file requires a string 'path'", is_error=True)
        start_line = _as_int(arguments.get("start_line", 1), "start_line")
        end_line_raw = arguments.get("end_line")
        end_line = None if end_line_raw is None else _as_int(end_line_raw, "end_line")
        content = self.sandbox.read_lines(
            path,
            start_line=start_line,
            end_line=end_line,
            max_lines=self.config.read_file_max_lines,
            max_line_chars=self.config.max_line_chars,
        )
        return ToolOutcome(content=content)

    def _grep_logs(self, arguments: dict[str, Any]) -> ToolOutcome:
        pattern = arguments.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            return ToolOutcome(content="ERROR: grep_logs requires a string 'pattern'", is_error=True)
        path_glob = arguments.get("path_glob", "**/*.json")
        if not isinstance(path_glob, str) or not path_glob:
            return ToolOutcome(content="ERROR: path_glob must be a non-empty string", is_error=True)
        max_matches = _as_int(arguments.get("max_matches", 20), "max_matches")
        content = self.sandbox.grep(
            pattern,
            path_glob=path_glob,
            max_matches=max(1, min(max_matches, self.config.grep_max_matches)),
            window_chars=self.config.grep_window_chars,
            max_line_chars=self.config.max_line_chars,
        )
        return ToolOutcome(content=content)

    def _write_handbook(self, arguments: dict[str, Any]) -> ToolOutcome:
        skills = arguments.get("skills")
        if not isinstance(skills, dict) or not skills:
            return ToolOutcome(
                content="ERROR: write_handbook requires a non-empty 'skills' object of name -> instruction",
                is_error=True,
            )
        if len(skills) > self.config.max_skills:
            return ToolOutcome(
                content=f"ERROR: {len(skills)} skills submitted; the maximum is {self.config.max_skills}",
                is_error=True,
            )
        entries = []
        for name, instruction in skills.items():
            if not isinstance(name, str) or not name.strip():
                return ToolOutcome(content="ERROR: every skill name must be a non-empty string", is_error=True)
            if not isinstance(instruction, str) or not instruction.strip():
                return ToolOutcome(
                    content=f"ERROR: skill {name!r} has an empty instruction",
                    is_error=True,
                )
            entries.append(
                build_skill_entry(
                    name,
                    instruction,
                    source_game_ids=self.source_game_ids,
                    extractor_model=self.config.model_route,
                    created_at_generation=self.config.generation,
                )
            )
        handbook = Handbook(
            lineage_id=self.config.lineage_id,
            generation=self.config.generation,
            skills=entries,
            parent_generation=self.config.generation - 1 if self.config.generation > 0 else None,
        ).with_updated_char_count()
        capped, dropped, truncated = enforce_char_cap(
            handbook, char_cap=self.config.handbook_char_cap
        )
        if truncated:
            return ToolOutcome(
                content=(
                    f"ERROR: rendered handbook is {handbook.char_count} chars; the cap is "
                    f"{self.config.handbook_char_cap}. Skills that would be dropped: "
                    f"{', '.join(dropped)}. Shorten the instructions and resubmit the "
                    "complete handbook."
                ),
                is_error=True,
            )
        rationale = arguments.get("rationale")
        return ToolOutcome(
            content=(
                f"Handbook accepted: {len(capped.skills)} skills, "
                f"{capped.char_count} rendered chars."
            ),
            handbook=capped,
            rationale=rationale if isinstance(rationale, str) else "",
        )


def render_games_listing(sandbox: LogSandbox) -> str:
    """Human/model-readable table of the games available in the sandbox."""
    games = sandbox.list_games()
    if not games:
        return "(no games found in the evidence directory)"
    lines = []
    for game in games:
        files = []
        if game["has_digest"]:
            files.append("digest.md")
        files.append("result.json")
        if game["has_replay"]:
            files.append("replay.json (single line; grep only)")
        if game["call_log_count"]:
            files.append(f"p{game['student_seat']}/call_0001..{game['call_log_count']:04d}.json")
        lines.append(
            f"- {game['game_dir']}: vs {game['opponent_bot']}, student seat "
            f"P{game['student_seat']}, outcome {game['student_outcome']}, "
            f"final tick {game['final_tick']}, files: {', '.join(files)}"
        )
    return f"{len(games)} training games available:\n" + "\n".join(lines)


def _as_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be an integer")
    return int(value)
