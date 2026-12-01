"""Limits for one teacher session."""

from __future__ import annotations

from pydantic import BaseModel


class TeacherToolConfig(BaseModel):
    """Provider-independent limits and handbook identity used by MCP tools."""

    model_route: str
    lineage_id: str
    generation: int

    max_tool_calls: int = 40
    read_file_max_lines: int = 400
    max_line_chars: int = 2_000
    tool_result_max_chars: int = 20_000
    grep_max_matches: int = 50
    grep_window_chars: int = 160
    handbook_char_cap: int = 4_300
    max_skills: int = 8
