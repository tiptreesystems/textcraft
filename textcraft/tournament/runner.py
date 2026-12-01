"""Parallel execution of scheduled tournament games."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, List, Optional, TypeVar

T = TypeVar("T")
R = TypeVar("R")


def run_parallel(
    items: List[T],
    fn: Callable[[T], R],
    *,
    max_workers: int = 2,
    on_complete: Optional[Callable[[int, R], None]] = None,
) -> List[R]:
    """Run fn(item) for each item in a thread pool, preserving input order."""
    if max_workers <= 1 or len(items) <= 1:
        results = []
        for i, item in enumerate(items):
            r = fn(item)
            results.append(r)
            if on_complete:
                on_complete(i, r)
        return results

    results: List[Optional[R]] = [None] * len(items)
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(fn, item): i for i, item in enumerate(items)}
        for future in as_completed(futures):
            i = futures[future]
            r = future.result()
            results[i] = r
            if on_complete:
                on_complete(i, r)
    return [r for r in results if r is not None]
