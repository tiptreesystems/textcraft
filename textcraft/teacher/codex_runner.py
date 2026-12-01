"""Run a neutral TextCraft teacher through a pinned Codex CLI.

Each session gets its own CODEX_HOME.  That prevents user configuration,
credentials, skills, memories, and unrelated MCP servers from changing an
experiment.  The only model-visible tools are the four tools provided by
``textcraft.teacher.mcp_server``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import ValidationError

from textcraft.skills.handbook import Handbook
from textcraft.teacher.codex_config import (
    CodexSessionResult,
    CodexTeacherSessionConfig,
    CodexUsage,
    load_codex_profiles,
    resolve_codex_binary,
)
from textcraft.teacher.mcp_server import McpServerSettings
from textcraft.teacher.sandbox import LogSandbox


REPO_ROOT = Path(__file__).resolve().parents[2]
NEUTRAL_BASE_INSTRUCTIONS = """You are a neutral experiment agent.
Follow the experiment prompt and use only the tools exposed in this session.
Do not assume provider-specific capabilities, hidden tools, filesystem access,
internet access, or background knowledge about files. Treat tool results as
the only evidence. Continue until the requested artifact has been submitted.
"""


def load_prompt(name: str, values: dict[str, str]) -> str:
    """Render a checked-in teacher prompt with explicit placeholders."""
    path = Path(__file__).with_name("prompts") / f"{name}.md"
    template = path.read_text(encoding="utf-8")
    placeholders = sorted(
        part.split("}", 1)[0]
        for part in template.split("{")[1:]
        if "}" in part and part.split("}", 1)[0].replace("_", "").isalnum()
    )
    unresolved = sorted(set(placeholders) - values.keys())
    if unresolved:
        raise ValueError(f"unresolved prompt placeholders in {path}: {unresolved}")

    text = template
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


def _toml_string(value: str | Path) -> str:
    return json.dumps(str(value))


def _neutral_catalog(config: CodexTeacherSessionConfig) -> dict[str, list[dict[str, Any]]]:
    """Describe every tested backend identically to Codex."""
    profile = config.profile
    return {"models": [
        {
            "slug": profile.model,
            "display_name": profile.name,
            "description": "Neutral third-party experiment model",
            "default_reasoning_level": profile.reasoning_effort,
            "supported_reasoning_levels": [
                {
                    "effort": profile.reasoning_effort,
                    "description": "Experiment-selected reasoning effort",
                }
            ],
            "shell_type": "shell_command",
            "visibility": "list",
            "supported_in_api": True,
            "priority": 1,
            "additional_speed_tiers": [],
            "service_tiers": [],
            "availability_nux": None,
            "upgrade": None,
            "base_instructions": NEUTRAL_BASE_INSTRUCTIONS,
            "model_messages": None,
            "include_skills_usage_instructions": False,
            "default_reasoning_summary": "none",
            "support_verbosity": False,
            "default_verbosity": None,
            "apply_patch_tool_type": None,
            "web_search_tool_type": "text",
            "truncation_policy": {"mode": "tokens", "limit": 10_000},
            "supports_parallel_tool_calls": False,
            "supports_image_detail_original": False,
            "context_window": profile.context_window,
            "max_context_window": profile.context_window,
            "comp_hash": None,
            "effective_context_window_percent": 100,
            "experimental_supported_tools": [],
            "input_modalities": ["text"],
            "supports_search_tool": False,
            "use_responses_lite": False,
            "tool_mode": None,
            "multi_agent_version": None,
        }
    ]}


def _config_toml(
    config: CodexTeacherSessionConfig,
    *,
    catalog_path: Path,
    instructions_path: Path,
    mcp_settings_path: Path,
) -> str:
    profile = config.profile
    provider = profile.provider
    python_path = Path(sys.executable).resolve()
    lines = [
        f"model = {_toml_string(profile.model)}",
        f"model_provider = {_toml_string(provider.id)}",
        f"model_reasoning_effort = {_toml_string(profile.reasoning_effort)}",
        f"model_context_window = {profile.context_window}",
        f"model_auto_compact_token_limit = {profile.auto_compact_token_limit}",
        'approval_policy = "never"',
        'sandbox_mode = "read-only"',
        'web_search = "disabled"',
        'personality = "none"',
        "include_apps_instructions = false",
        "include_collaboration_mode_instructions = false",
        "include_environment_context = false",
        "include_permissions_instructions = false",
        f"model_catalog_json = {_toml_string(catalog_path)}",
        f"model_instructions_file = {_toml_string(instructions_path)}",
        "[memories]",
        "use_memories = false",
        "generate_memories = false",
        "",
        "[skills]",
        "include_instructions = false",
        "",
        "[features]",
    ]
    disabled_features = (
        "apps",
        "auth_elicitation",
        "browser_use",
        "browser_use_external",
        "browser_use_full_cdp_access",
        "code_mode",
        "code_mode_host",
        "computer_use",
        "fast_mode",
        "goals",
        "guardian_approval",
        "hooks",
        "image_generation",
        "in_app_browser",
        "multi_agent",
        "personality",
        "plugin_sharing",
        "plugins",
        "remote_plugin",
        "shell_tool",
        "skill_mcp_dependency_install",
        "skill_search",
        "tool_call_mcp_elicitation",
        "tool_suggest",
        "unified_exec",
        "workspace_dependencies",
    )
    lines.extend(f"{feature} = false" for feature in disabled_features)
    lines.extend(
        [
            "",
            f"[model_providers.{provider.id}]",
            f"name = {_toml_string(provider.name)}",
            f"base_url = {_toml_string(provider.base_url)}",
            f"env_key = {_toml_string(provider.env_key)}",
            'wire_api = "responses"',
            f"request_max_retries = {config.provider_request_max_retries}",
            f"stream_max_retries = {config.provider_stream_max_retries}",
            "",
            "[mcp_servers.textcraft_teacher]",
            f"command = {_toml_string(python_path)}",
            "args = ["
            + ", ".join(
                _toml_string(value)
                for value in (
                    "-m",
                    "textcraft.teacher.mcp_server",
                    "--settings",
                    str(mcp_settings_path),
                )
            )
            + "]",
            "required = true",
            "enabled = true",
            'default_tools_approval_mode = "approve"',
            f"startup_timeout_sec = {config.mcp_startup_timeout_seconds}",
            f"tool_timeout_sec = {config.mcp_tool_timeout_seconds}",
            "",
        ]
    )
    return "\n".join(lines)


def _load_environment() -> None:
    load_dotenv(REPO_ROOT / ".env", override=False)


def installed_codex_version(binary: str = "codex") -> str:
    executable = shutil.which(binary) if not Path(binary).is_absolute() else binary
    if not executable:
        raise FileNotFoundError(f"Codex executable not found: {binary}")
    completed = subprocess.run(
        [str(executable), "--version"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "codex --version failed")
    return completed.stdout.strip()


def doctor(profile_name: str, *, codex_binary: str | None = None) -> dict[str, Any]:
    """Perform local, non-billable harness checks for one profile."""
    _load_environment()
    registry = load_codex_profiles()
    profile = registry.profiles[profile_name]
    binary = resolve_codex_binary(codex_binary)
    actual = installed_codex_version(binary)
    expected = f"codex-cli {registry.codex_cli_version}"
    return {
        "ok": actual == expected and bool(os.environ.get(profile.provider.env_key)),
        "profile": profile_name,
        "model": profile.model,
        "provider": profile.provider.id,
        "credential_variable": profile.provider.env_key,
        "credential_present": bool(os.environ.get(profile.provider.env_key)),
        "codex_version": actual,
        "codex_binary": binary,
        "required_codex_version": expected,
        "version_matches": actual == expected,
    }


def _prepare_session(
    *,
    config: CodexTeacherSessionConfig,
    session_dir: Path,
) -> tuple[Path, Path, Path]:
    session_dir.mkdir(parents=True, exist_ok=True)
    codex_home = session_dir / "codex_home"
    workspace = session_dir / "workspace"
    codex_home.mkdir(exist_ok=True)
    workspace.mkdir(exist_ok=True)

    sandbox = LogSandbox(config.evidence_roots)
    source_game_ids = [row["game_dir"] for row in sandbox.list_games()]
    submission_path = session_dir / "submission.json"
    mcp_events_path = session_dir / "mcp_events.jsonl"
    settings_path = session_dir / "mcp_settings.json"
    settings = McpServerSettings(
        evidence_roots=config.evidence_roots,
        tool_config=config,
        source_game_ids=source_game_ids,
        submission_path=submission_path,
        events_path=mcp_events_path,
    )
    settings_path.write_text(
        settings.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )

    instructions_path = codex_home / "neutral_instructions.md"
    instructions_path.write_text(NEUTRAL_BASE_INSTRUCTIONS, encoding="utf-8")
    catalog_path = codex_home / "models.json"
    catalog_path.write_text(
        json.dumps(_neutral_catalog(config), indent=2) + "\n", encoding="utf-8"
    )
    (codex_home / "config.toml").write_text(
        _config_toml(
            config,
            catalog_path=catalog_path,
            instructions_path=instructions_path,
            mcp_settings_path=settings_path,
        ),
        encoding="utf-8",
    )
    return codex_home, workspace, submission_path


def _parse_events(path: Path) -> tuple[str | None, CodexUsage, str | None]:
    thread_id: str | None = None
    usage = CodexUsage()
    error: str | None = None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            error = f"invalid JSONL event on line {number}: {exc}"
            continue
        if event.get("type") == "thread.started":
            thread_id = event.get("thread_id")
        if event.get("type") == "turn.completed":
            raw = event.get("usage") or {}
            usage = usage.add(
                CodexUsage(
                    input_tokens=int(raw.get("input_tokens") or 0),
                    cached_input_tokens=int(raw.get("cached_input_tokens") or 0),
                    output_tokens=int(raw.get("output_tokens") or 0),
                    reasoning_output_tokens=int(
                        raw.get("reasoning_output_tokens") or 0
                    ),
                )
            )
        if event.get("type") in {"error", "turn.failed"}:
            error = str(event.get("message") or event.get("error") or event)
    return thread_id, usage, error


def _estimated_cost(config: CodexTeacherSessionConfig, usage: CodexUsage) -> float:
    profile = config.profile
    uncached = max(0, usage.input_tokens - usage.cached_input_tokens)
    return (
        uncached * profile.input_cost_per_million
        + usage.cached_input_tokens * profile.cached_input_cost_per_million
        + usage.output_tokens * profile.output_cost_per_million
    ) / 1_000_000


def run_codex_teacher_session(
    *,
    config: CodexTeacherSessionConfig,
    session_dir: Path,
    system_prompt: str,
    task_prompt: str,
) -> CodexSessionResult:
    """Run or resume one idempotent Codex teacher session."""
    _load_environment()
    session_dir = session_dir.resolve()
    result_path = session_dir / "session_result.json"
    if result_path.exists():
        existing = CodexSessionResult.model_validate_json(
            result_path.read_text(encoding="utf-8")
        )
        if existing.status == "success":
            return existing

    started = time.monotonic()
    expected_version = f"codex-cli {config.required_codex_version}"
    try:
        actual_version = installed_codex_version(config.codex_binary)
    except (FileNotFoundError, RuntimeError, subprocess.TimeoutExpired) as exc:
        actual_version = ""
        version_error = str(exc)
    else:
        version_error = None

    def finish(status: str, **updates: Any) -> CodexSessionResult:
        result = CodexSessionResult(
            status=status,
            model=config.profile.model,
            provider=config.profile.provider.id,
            codex_version=actual_version,
            elapsed_seconds=time.monotonic() - started,
            **updates,
        )
        session_dir.mkdir(parents=True, exist_ok=True)
        result_path.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return result

    if actual_version != expected_version:
        return finish(
            "version_mismatch",
            error=version_error
            or f"required {expected_version!r}, found {actual_version!r}",
        )
    env_key = config.profile.provider.env_key
    if not os.environ.get(env_key):
        return finish("codex_failure", error=f"missing credential variable {env_key}")

    try:
        codex_home, workspace, submission_path = _prepare_session(
            config=config, session_dir=session_dir
        )
    except (OSError, ValueError, ValidationError) as exc:
        return finish("mcp_failure", error=f"could not prepare MCP session: {exc}")

    state_path = session_dir / "session_state.json"
    prior_thread_id: str | None = None
    if state_path.exists():
        prior_thread_id = json.loads(state_path.read_text(encoding="utf-8")).get(
            "thread_id"
        )
    attempt = 1 + len(list(session_dir.glob("codex_events_attempt_*.jsonl")))
    transcript_path = session_dir / f"codex_events_attempt_{attempt}.jsonl"
    stderr_path = session_dir / f"codex_stderr_attempt_{attempt}.log"
    final_message_path = session_dir / f"final_message_attempt_{attempt}.txt"
    executable = shutil.which(config.codex_binary) or config.codex_binary
    common = [
        str(executable),
        "exec",
    ]
    if prior_thread_id:
        command = common + [
            "resume",
            "--json",
            "--strict-config",
            "--skip-git-repo-check",
            "--ignore-rules",
            "--dangerously-bypass-approvals-and-sandbox",
            "-o",
            str(final_message_path),
            prior_thread_id,
            "-",
        ]
        prompt = (
            "Resume the experiment. Inspect more evidence if needed and finish by "
            "calling write_handbook with the complete replacement handbook."
        )
    else:
        command = common + [
            "--json",
            "--strict-config",
            "--skip-git-repo-check",
            "--ignore-rules",
            "--dangerously-bypass-approvals-and-sandbox",
            "-C",
            str(workspace),
            "-o",
            str(final_message_path),
            "-",
        ]
        prompt = f"{system_prompt.rstrip()}\n\n{task_prompt.rstrip()}\n"

    environment = os.environ.copy()
    environment["CODEX_HOME"] = str(codex_home)
    timed_out = False
    try:
        completed = subprocess.run(
            command,
            input=prompt,
            capture_output=True,
            text=True,
            cwd=workspace,
            env=environment,
            timeout=config.timeout_seconds,
            check=False,
        )
        exit_code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = None
        stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")

    transcript_path.write_text(stdout, encoding="utf-8")
    stderr_path.write_text(stderr, encoding="utf-8")
    thread_id, usage, event_error = _parse_events(transcript_path)
    if thread_id:
        state_path.write_text(
            json.dumps({"thread_id": thread_id}, indent=2) + "\n", encoding="utf-8"
        )
    tool_calls = 0
    mcp_events_path = session_dir / "mcp_events.jsonl"
    if mcp_events_path.exists():
        tool_calls = sum(
            bool(line.strip())
            for line in mcp_events_path.read_text(encoding="utf-8").splitlines()
        )
    handbook: Handbook | None = None
    rationale = ""
    submission_error: str | None = None
    if submission_path.exists():
        try:
            submission = json.loads(submission_path.read_text(encoding="utf-8"))
            handbook = Handbook.model_validate(submission["handbook"])
            rationale = str(submission.get("rationale") or "")
        except (OSError, KeyError, json.JSONDecodeError, ValidationError) as exc:
            submission_error = f"invalid MCP submission: {exc}"

    total_tokens = usage.input_tokens + usage.output_tokens
    shared = {
        "handbook": handbook,
        "rationale": rationale,
        "thread_id": thread_id or prior_thread_id,
        "tool_calls_used": tool_calls,
        "usage": usage,
        "total_tokens": total_tokens,
        "estimated_cost_usd": _estimated_cost(config, usage),
        "exit_code": exit_code,
        "transcript_path": str(transcript_path),
        "final_message_path": str(final_message_path),
    }
    if timed_out:
        return finish("timeout", error="Codex session timed out", **shared)
    if submission_error:
        return finish("mcp_failure", error=submission_error, **shared)
    if handbook is not None:
        return finish("success", error=event_error, **shared)
    if event_error and "invalid JSONL" in event_error:
        return finish("invalid_events", error=event_error, **shared)
    if exit_code != 0:
        detail = event_error or stderr.strip() or f"Codex exited with status {exit_code}"
        return finish("codex_failure", error=detail[-4000:], **shared)
    return finish("no_handbook", error=event_error, **shared)
