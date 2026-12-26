"""Small, dependency-free answer selection policies."""
from __future__ import annotations

import random


def should_skip_record(record: dict, *, skip_completed: bool = True) -> bool:
    """Skip a recording task when it already has a usable completion marker."""
    if not skip_completed or not isinstance(record, dict):
        return False
    return record.get("completed") is True or record.get("status") in {"done", "completed", "passed"}


def choose_by_accuracy(options, target_accuracy: float, *, rng=None):
    """Choose an option while respecting a desired correctness rate (0..1)."""
    if not options:
        raise ValueError("options must not be empty")
    if not 0 <= target_accuracy <= 1:
        raise ValueError("target_accuracy must be between 0 and 1")
    rng = rng or random
    correct = [item for item in options if item[1]]
    other = [item for item in options if not item[1]]
    pool = correct if rng.random() < target_accuracy or not other else other
    return rng.choice(pool)
