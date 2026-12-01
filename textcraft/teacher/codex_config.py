"""Pinned, neutral configuration for Codex-backed teacher sessions."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from dotenv import load_dotenv

from textcraft.skills.handbook import Handbook
from textcraft.teacher.config import TeacherToolConfig


PROFILES_PATH = Path(__file__).with_name("codex_profiles.json")
REPO_ROOT = Path(__file__).resolve().parents[2]


def resolve_codex_binary(binary: str | None = None) -> str:
    """Select an explicit executable, TEXTCRAFT_CODEX_BINARY, or codex on PATH."""
    if binary:
        return binary
    load_dotenv(REPO_ROOT / ".env", override=False)
    return os.environ.get("TEXTCRAFT_CODEX_BINARY", "").strip() or "codex"


class CodexProviderProfile(BaseModel):
    id: str
    name: str
    base_url: str
    env_key: str


class CodexTeacherProfile(BaseModel):
    name: str
    model: str
    provider: CodexProviderProfile
    reasoning_effort: Literal[
        "none", "minimal", "low", "medium", "high", "xhigh", "max"
    ] = "low"
    context_window: int = 400_000
    auto_compact_token_limit: int = 360_000
    input_cost_per_million: float = 0.0
    cached_input_cost_per_million: float = 0.0
    output_cost_per_million: float = 0.0


class CodexProfileRegistry(BaseModel):
    codex_cli_version: str
    profiles: dict[str, CodexTeacherProfile]


class CodexTeacherSessionConfig(TeacherToolConfig):
    """All inputs needed to run one reproducible Codex teacher session."""

    profile: CodexTeacherProfile
    evidence_roots: list[Path]
    codex_binary: str = Field(default_factory=resolve_codex_binary)
    required_codex_version: str = "0.146.1"
    timeout_seconds: float | None = None
    mcp_startup_timeout_seconds: float = 20.0
    mcp_tool_timeout_seconds: float = 60.0
    provider_request_max_retries: int = 4
    provider_stream_max_retries: int = 5

class CodexUsage(BaseModel):
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_output_tokens: int = 0

    def add(self, other: "CodexUsage") -> "CodexUsage":
        return CodexUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            cached_input_tokens=self.cached_input_tokens + other.cached_input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            reasoning_output_tokens=(
                self.reasoning_output_tokens + other.reasoning_output_tokens
            ),
        )


class CodexSessionResult(BaseModel):
    status: Literal[
        "success",
        "no_handbook",
        "codex_failure",
        "timeout",
        "invalid_events",
        "version_mismatch",
        "mcp_failure",
    ]
    handbook: Handbook | None = None
    rationale: str = ""
    backend: str = "codex_cli"
    codex_version: str = ""
    thread_id: str | None = None
    model: str
    provider: str
    tool_calls_used: int = 0
    usage: CodexUsage = Field(default_factory=CodexUsage)
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    elapsed_seconds: float = 0.0
    exit_code: int | None = None
    transcript_path: str = ""
    final_message_path: str = ""
    error: str | None = None


def load_codex_profiles(path: Path = PROFILES_PATH) -> CodexProfileRegistry:
    """Load the checked-in registry and expand its shared defaults."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    provider = CodexProviderProfile(**raw["provider"])
    defaults = raw["defaults"]
    profiles = {
        name: CodexTeacherProfile(
            name=name,
            provider=provider,
            **{**defaults, **profile},
        )
        for name, profile in raw["profiles"].items()
    }
    return CodexProfileRegistry(
        codex_cli_version=raw["codex_cli_version"], profiles=profiles
    )


def codex_session_config(
    profile_name: str,
    *,
    lineage_id: str,
    generation: int,
    evidence_roots: list[Path],
    timeout_seconds: float | None = None,
    codex_binary: str | None = None,
) -> CodexTeacherSessionConfig:
    registry = load_codex_profiles()
    try:
        profile = registry.profiles[profile_name]
    except KeyError as exc:
        raise ValueError(
            f"unknown Codex teacher profile {profile_name!r}; available: "
            f"{', '.join(sorted(registry.profiles))}"
        ) from exc
    return CodexTeacherSessionConfig(
        model_route=profile.model,
        lineage_id=lineage_id,
        generation=generation,
        profile=profile,
        evidence_roots=evidence_roots,
        codex_binary=resolve_codex_binary(codex_binary),
        required_codex_version=registry.codex_cli_version,
        timeout_seconds=timeout_seconds,
    )
