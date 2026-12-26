"""Read-only example for a normalized course-score export (no platform credentials)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def summarize(data: dict) -> dict:
    items = data.get("items")
    if not isinstance(items, list):
        raise ValueError("input must contain an items array")
    scored = [item for item in items if isinstance(item, dict) and isinstance(item.get("score"), (int, float))]
    passed = [item for item in scored if item.get("passed") is True]
    return {"items": len(items), "scored": len(scored), "passed": len(passed), "average": round(sum(i["score"] for i in scored) / len(scored), 2) if scored else None}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="path to a user-provided normalized JSON export")
    args = parser.parse_args()
    data = json.loads(args.export.read_text(encoding="utf-8"))
    print(json.dumps(summarize(data), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
