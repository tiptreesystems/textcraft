"""Jailed stdio MCP server used by the Codex teacher harness."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel

from textcraft.teacher.config import TeacherToolConfig
from textcraft.teacher.sandbox import LogSandbox
from textcraft.teacher.tools import ToolDispatcher


class McpServerSettings(BaseModel):
    evidence_roots: list[Path]
    tool_config: TeacherToolConfig
    source_game_ids: list[str]
    submission_path: Path
    events_path: Path


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
        temp_path = Path(handle.name)
    os.replace(temp_path, path)


def _append_event(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **payload,
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, separators=(",", ":")) + "\n")


def create_server(settings: McpServerSettings) -> FastMCP:
    """Build the four-tool server; useful directly from protocol tests."""
    sandbox = LogSandbox(settings.evidence_roots)
    dispatcher = ToolDispatcher(
        sandbox=sandbox,
        config=settings.tool_config,
        source_game_ids=settings.source_game_ids,
    )
    server = FastMCP(
        "textcraft_teacher",
        instructions=(
            "Inspect only the provided TextCraft training evidence. Finish by "
            "submitting the complete replacement handbook with write_handbook."
        ),
    )

    def invoke(name: str, arguments: dict[str, Any]) -> str:
        calls_used = 0
        if settings.events_path.exists():
            calls_used = sum(
                bool(line.strip())
                for line in settings.events_path.read_text(encoding="utf-8").splitlines()
            )
        if calls_used >= settings.tool_config.max_tool_calls:
            content = (
                f"ERROR: tool-call budget exhausted "
                f"({settings.tool_config.max_tool_calls} calls)."
            )
            _append_event(
                settings.events_path,
                {
                    "tool": name,
                    "arguments": arguments,
                    "is_error": True,
                    "content": content,
                },
            )
            return content
        outcome = dispatcher.dispatch(name, json.dumps(arguments))
        _append_event(
            settings.events_path,
            {
                "tool": name,
                "arguments": arguments,
                "is_error": outcome.is_error,
                "content": outcome.content,
            },
        )
        if outcome.handbook is not None:
            _atomic_write_json(
                settings.submission_path,
                {
                    "handbook": outcome.handbook.model_dump(exclude={"rendered"}),
                    "rationale": outcome.rationale,
                },
            )
        return outcome.content

    @server.tool()
    def list_games() -> str:
        """List all training games available inside the evidence jail."""
        return invoke("list_games", {})

    @server.tool()
    def read_file(
        path: str,
        start_line: int = 1,
        end_line: int | None = None,
    ) -> str:
        """Read a bounded line range from one evidence file."""
        arguments: dict[str, Any] = {"path": path, "start_line": start_line}
        if end_line is not None:
            arguments["end_line"] = end_line
        return invoke("read_file", arguments)

    @server.tool()
    def grep_logs(
        pattern: str,
        path_glob: str = "**/*.json",
        max_matches: int = 20,
    ) -> str:
        """Regex-search evidence files and return bounded context windows."""
        return invoke(
            "grep_logs",
            {
                "pattern": pattern,
                "path_glob": path_glob,
                "max_matches": max_matches,
            },
        )

    @server.tool()
    def write_handbook(
        skills: dict[str, str],
        rationale: str = "",
    ) -> str:
        """Validate and submit the complete replacement skill handbook."""
        return invoke(
            "write_handbook", {"skills": skills, "rationale": rationale}
        )

    return server


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--settings", type=Path, required=True)
    args = parser.parse_args()
    settings = McpServerSettings(
        **json.loads(args.settings.read_text(encoding="utf-8"))
    )
    create_server(settings).run(transport="stdio")


if __name__ == "__main__":
    main()
