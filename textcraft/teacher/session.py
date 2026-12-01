"""Default preparation for isolated TextCraft teacher sessions.

The default teacher is stateless: every session receives a freshly rebuilt,
unordered, anonymized view of the accumulated training games and writes a
complete handbook from evidence alone.  Callers should use
``prepare_teacher_session`` instead of pointing a teacher directly at raw game
directories or rendering prompts themselves.
"""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from textcraft.skills.handbook import Handbook
from textcraft.teacher.anonymize import (
    AnonymizerConfig,
    assert_view_leak_free,
    bot_pseudonyms_for,
    build_anonymized_view,
    render_anonymized_games_listing,
)
from textcraft.teacher.codex_runner import load_prompt


@dataclass(frozen=True)
class PreparedTeacherSession:
    """Model-visible inputs and private provenance for one teacher session."""

    evidence_root: Path
    system_prompt: str
    task_prompt: str
    source_game_mapping: dict[str, str]
    game_count: int


def load_or_create_anonymizer_config(
    state_path: Path,
    *,
    real_opponent_names: Iterable[str],
) -> AnonymizerConfig:
    """Load a stable per-run salt, creating it on the first session.

    Only the salt is persisted.  Pseudonyms are deterministically rebuilt so a
    resumed run can add opponents without changing existing assignments unless
    its declared opponent set changes.
    """
    state_path = Path(state_path)
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        salt = str(state["anonymizer_salt"])
    else:
        salt = secrets.token_hex(16)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({"anonymizer_salt": salt}, indent=2) + "\n",
            encoding="utf-8",
        )
    names = sorted(set(real_opponent_names))
    return AnonymizerConfig(
        salt=salt,
        bot_pseudonyms=bot_pseudonyms_for(names, salt),
        include_rules_message=False,
        redact_student_skill_mentions=True,
    )


def prepare_teacher_session(
    *,
    training_dir: Path,
    session_dir: Path,
    anonymizer_config: AnonymizerConfig,
    real_opponent_names: Iterable[str],
    student_system_prompt: str,
    handbook_char_cap: int,
    max_skills: int,
    max_tool_calls: int,
    max_total_tokens: int,
    max_usd: float,
) -> PreparedTeacherSession:
    """Prepare the default stateless, anonymized teacher session.

    The provenance mapping is stored outside the evidence jail.  The returned
    prompts contain no generation number or previous-handbook contents.
    """
    session_dir = Path(session_dir)
    view = build_anonymized_view(
        training_dir=training_dir,
        view_dir=session_dir / "evidence",
        config=anonymizer_config,
    )
    opponent_names = sorted(set(real_opponent_names))
    assert_view_leak_free(view.view_dir, real_bot_names=opponent_names)

    system_prompt = load_prompt(
        "system_stateless",
        {
            "student_system_prompt": student_system_prompt,
            "handbook_char_cap": str(handbook_char_cap),
            "max_skills": str(max_skills),
            "max_tool_calls": str(max_tool_calls),
            "max_total_tokens": str(max_total_tokens),
            "max_usd": f"{max_usd:.2f}",
        },
    )
    task_prompt = load_prompt(
        "task_stateless",
        {
            "game_count": str(view.game_count),
            "games_listing": render_anonymized_games_listing(view.view_dir),
        },
    )
    return PreparedTeacherSession(
        evidence_root=view.view_dir.resolve(),
        system_prompt=system_prompt,
        task_prompt=task_prompt,
        source_game_mapping=view.mapping,
        game_count=view.game_count,
    )


def remap_handbook_sources(
    handbook: Handbook,
    source_game_mapping: dict[str, str],
) -> Handbook:
    """Replace jailed anonymous game ids with private real provenance ids."""
    return handbook.model_copy(
        update={
            "skills": [
                skill.model_copy(
                    update={
                        "source_game_ids": sorted(
                            source_game_mapping[game_id]
                            for game_id in skill.source_game_ids
                            if game_id in source_game_mapping
                        )
                    }
                )
                for skill in handbook.skills
            ]
        }
    )
