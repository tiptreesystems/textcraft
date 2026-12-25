"""Unit tests for the native LiteLLM teacher runner and CLI backend selection."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import main_experiments.skills.train_handbook as train_handbook
from textcraft.teacher.litellm_runner import (
    LiteLLMTeacherSessionConfig,
    litellm_doctor,
    run_litellm_teacher_session,
)


def _make_fake_evidence(root: Path) -> Path:
    game_dir = root / "game_001"
    game_dir.mkdir(parents=True)
    (game_dir / "result.json").write_text(
        json.dumps(
            {
                "winner": 2,
                "final_tick": 95,
                "skilled_seat": 1,
                "skilled_outcome": "loss",
                "opponent": "bot_alpha",
            }
        ),
        encoding="utf-8",
    )
    (game_dir / "digest.md").write_text(
        "# Game 001\nStudent delayed barracks until tick 45.\n",
        encoding="utf-8",
    )
    return root


def _fake_completion_response(
    *,
    content: str = "",
    tool_calls: list[dict] | None = None,
    prompt_tokens: int = 100,
    completion_tokens: int = 40,
) -> SimpleNamespace:
    wrapped_calls = []
    for tc in tool_calls or []:
        wrapped_calls.append(
            SimpleNamespace(
                id=tc["id"],
                function=SimpleNamespace(
                    name=tc["name"],
                    arguments=json.dumps(tc["arguments"]),
                ),
            )
        )
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=content,
                    tool_calls=wrapped_calls,
                )
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            prompt_tokens_details=SimpleNamespace(cached_tokens=10),
            completion_tokens_details=SimpleNamespace(reasoning_tokens=5),
        ),
    )


def test_run_litellm_teacher_session_end_to_end(tmp_path: Path) -> None:
    evidence_root = _make_fake_evidence(tmp_path / "evidence")
    session_dir = tmp_path / "session"
    config = LiteLLMTeacherSessionConfig(
        model="anthropic/claude-sonnet-4-5",
        model_route="anthropic/claude-sonnet-4-5",
        lineage_id="student",
        generation=1,
        evidence_roots=[evidence_root],
        max_tool_calls=10,
        handbook_char_cap=4000,
        max_skills=4,
    )

    responses = [
        _fake_completion_response(
            tool_calls=[{"id": "tc_1", "name": "list_games", "arguments": {}}]
        ),
        _fake_completion_response(
            tool_calls=[
                {
                    "id": "tc_2",
                    "name": "read_file",
                    "arguments": {"path": "game_001/digest.md", "start_line": 1, "end_line": 20},
                }
            ]
        ),
        _fake_completion_response(
            content="Submitting handbook.",
            tool_calls=[
                {
                    "id": "tc_3",
                    "name": "write_handbook",
                    "arguments": {
                        "skills": {
                            "timely barracks": "Build a barracks around tick 18 after saturating workers."
                        },
                        "rationale": "Game 001 lost due to late barracks.",
                    },
                }
            ],
        ),
    ]

    with (
        patch("textcraft.teacher.litellm_runner.litellm.completion", side_effect=responses) as mock_comp,
        patch("textcraft.teacher.litellm_runner.litellm.completion_cost", return_value=0.012),
    ):
        result = run_litellm_teacher_session(
            config=config,
            session_dir=session_dir,
            system_prompt="You are a strategy teacher.",
            task_prompt="Review the games and call write_handbook.",
        )

    assert mock_comp.call_count == 3
    assert result.status == "success"
    assert result.backend == "litellm"
    assert result.provider == "anthropic"
    assert result.tool_calls_used == 3
    assert result.handbook is not None
    assert len(result.handbook.skills) == 1
    assert result.handbook.skills[0].name == "skill_timely_barracks"
    assert (session_dir / "submission.json").is_file()
    assert (session_dir / "session_result.json").is_file()
    assert (session_dir / "mcp_events.jsonl").is_file()

    # Second call should resume idempotently without calling litellm again.
    with patch("textcraft.teacher.litellm_runner.litellm.completion") as mock_comp_again:
        resumed = run_litellm_teacher_session(
            config=config,
            session_dir=session_dir,
            system_prompt="You are a strategy teacher.",
            task_prompt="Review the games and call write_handbook.",
        )
    assert mock_comp_again.call_count == 0
    assert resumed.status == "success"


def test_resolve_teacher_backend_and_doctor() -> None:
    backend, target = train_handbook.resolve_teacher_backend(
        "anthropic/claude-sonnet-4-5", "auto"
    )
    assert backend == "litellm"
    assert target == "anthropic/claude-sonnet-4-5"

    backend2, target2 = train_handbook.resolve_teacher_backend("sol", "litellm")
    assert backend2 == "litellm"
    assert target2 == "openrouter/openai/gpt-5.6-sol"

    check = litellm_doctor("ollama/qwen3:8b")
    assert check["ok"] is True
    assert check["backend"] == "litellm"
