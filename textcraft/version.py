"""TextCraft game version and build provenance.

``GAME_VERSION`` names the ruleset games are played under (see CHANGELOG.md):
bump the MINOR version for intentional changes to game rules or balance, add a
PATCH version for bug fixes that make the engine match the documented rules or
for changes that do not affect gameplay, and bump MAJOR for breaking format
changes. Releases use all three components in ``vMAJOR.MINOR.PATCH`` tags
(e.g. ``v1.1.0``, ``v1.1.1``).

Replays and tournament reports record :func:`build_info` so every data file
says which rules and code produced it.
"""

from __future__ import annotations

import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

GAME_VERSION = "1.3.2"

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=_REPO_ROOT, capture_output=True, text=True, timeout=5, check=True
    ).stdout


@lru_cache(maxsize=1)
def _git_state() -> Tuple[Optional[str], Optional[bool]]:
    """(commit, dirty) of the checkout; (None, None) outside a git checkout."""
    try:
        commit = _git("rev-parse", "HEAD").strip() or None
        dirty = bool(_git("status", "--porcelain", "--untracked-files=no").strip())
    except (OSError, subprocess.SubprocessError):
        return None, None
    return commit, dirty


def build_info() -> Dict[str, Any]:
    """Game version plus the git commit (and whether tracked files were modified)."""
    commit, dirty = _git_state()
    return {"game_version": GAME_VERSION, "git_commit": commit, "git_dirty": dirty}
