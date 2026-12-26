"""Dry-run planner for reviewing scored items that may need manual correction."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def plan(data: dict) -> list[dict]:
    items = data.get("items")
    if not isinstance(items, list):
        raise ValueError("input must contain an items array")
    return [
        {"id": item.get("id"), "reason": "score marked incorrect", "current_score": item.get("score")}
        for item in items
        if isinstance(item, dict) and item.get("is_correct") is False
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="path to a user-provided normalized JSON export")
    args = parser.parse_args()
    data = json.loads(args.export.read_text(encoding="utf-8"))
    print(json.dumps({"mode": "dry-run", "proposed_reviews": plan(data), "writes_performed": 0}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
