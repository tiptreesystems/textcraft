"""Canonical ordering for unordered model pairs (slots, DB, replays)."""

from __future__ import annotations


def canonical_pair(model_a: str, model_b: str) -> tuple[str, str]:
    """Return (first, second) with first < second lexicographically."""
    if model_a < model_b:
        return model_a, model_b
    return model_b, model_a
