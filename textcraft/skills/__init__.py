"""Cross-game skill handbook support for TextCraft agents."""

from textcraft.skills.handbook import (
    DEFAULT_SKILL_MD_CHAR_CAP,
    Handbook,
    HandbookRef,
    PlaceboRef,
    ResolvedSkillPrompt,
    SkillEntry,
    resolve_skill_prompt_ref,
)
from textcraft.skills.injection import render_skill_prompt

__all__ = [
    "DEFAULT_SKILL_MD_CHAR_CAP",
    "Handbook",
    "HandbookRef",
    "PlaceboRef",
    "ResolvedSkillPrompt",
    "SkillEntry",
    "render_skill_prompt",
    "resolve_skill_prompt_ref",
]
