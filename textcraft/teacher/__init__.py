"""Neutral Codex teacher harness for TextCraft evidence-driven skills.

A teacher LLM reads student game logs through a small sandboxed toolset and
writes the student's next skill handbook. The default preparation is stateless
and anonymized; the harness is identical for every teacher model: same prompts,
same tools, same budgets.
"""

from textcraft.teacher.codex_config import (
    CodexSessionResult,
    CodexTeacherSessionConfig,
    codex_session_config,
    load_codex_profiles,
)
from textcraft.teacher.config import TeacherToolConfig
from textcraft.teacher.litellm_runner import (
    LiteLLMTeacherSessionConfig,
    litellm_doctor,
    run_litellm_teacher_session,
)
from textcraft.teacher.sandbox import LogSandbox, SandboxViolation
from textcraft.teacher.session import (
    PreparedTeacherSession,
    load_or_create_anonymizer_config,
    prepare_teacher_session,
    remap_handbook_sources,
)
from textcraft.teacher.tools import ToolDispatcher, ToolOutcome

__all__ = [
    "LiteLLMTeacherSessionConfig",
    "LogSandbox",
    "PreparedTeacherSession",
    "SandboxViolation",
    "CodexSessionResult",
    "CodexTeacherSessionConfig",
    "TeacherToolConfig",
    "ToolDispatcher",
    "ToolOutcome",
    "codex_session_config",
    "litellm_doctor",
    "load_or_create_anonymizer_config",
    "load_codex_profiles",
    "prepare_teacher_session",
    "remap_handbook_sources",
    "run_litellm_teacher_session",
]
