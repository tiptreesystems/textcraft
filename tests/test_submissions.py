"""Unit tests for community bot and skill handbook submission validation."""

from __future__ import annotations

from pathlib import Path

from textcraft.submissions import (
    discover_submissions,
    evaluate_submission,
    render_markdown_report,
    validate_submission,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
SUBMISSIONS_ROOT = REPO_ROOT / "submissions"


def test_discover_and_validate_example_submissions() -> None:
    found = discover_submissions(SUBMISSIONS_ROOT)
    slugs = [p.name for p in found]
    assert "example_flank_bot" in slugs
    assert "example_opening_handbook" in slugs

    hb_manifest, char_count = validate_submission(
        SUBMISSIONS_ROOT / "example_opening_handbook"
    )
    assert hb_manifest.type == "skill_handbook"
    assert char_count is not None and 0 < char_count <= hb_manifest.char_cap


def test_evaluate_example_bot_and_handbook() -> None:
    bot_report = evaluate_submission(
        SUBMISSIONS_ROOT / "example_flank_bot",
        opponents=("random", "economy"),
        maps=("simple_2p",),
        seeds=1,
        max_ticks=80,
    )
    assert bot_report.valid is True
    assert bot_report.total_games == 4
    assert bot_report.mean_tick_ms < 200.0

    hb_report = evaluate_submission(SUBMISSIONS_ROOT / "example_opening_handbook")
    assert hb_report.valid is True
    assert hb_report.char_count is not None

    md = render_markdown_report([bot_report, hb_report])
    assert "example_flank_bot" in md
    assert "example_opening_handbook" in md
