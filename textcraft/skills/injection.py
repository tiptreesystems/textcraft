"""Prompt rendering for cross-game skill handbooks."""

from __future__ import annotations

from typing import Iterable, Protocol


class RenderableSkill(Protocol):
    name: str
    instruction: str


SKILL_PROMPT_PREFIX = (
    "=== SKILL HANDBOOK (learned from previous games) ===\n"
    "These are lessons distilled from previous TextCraft games. They are advice, "
    "not rules.\n"
    "Apply them when relevant, but obey the game rules and current state above "
    "all."
)


def render_skill_prompt(skills: Iterable[RenderableSkill]) -> str:
    """Render skill entries into the exact prompt component given to an agent."""
    parts = [SKILL_PROMPT_PREFIX]
    rendered_any = False
    for skill in skills:
        rendered_any = True
        parts.append(f"\n{skill.name}:\n{skill.instruction.strip()}")
    if not rendered_any:
        parts.append("\n(empty)")
    return "\n".join(parts).rstrip() + "\n"
