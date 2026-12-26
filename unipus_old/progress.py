"""旧版课程进度读取：识别必修任务、已完成状态，并缓存到 state/。"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .core import SafeError

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROGRESS_LEAFS = ROOT / "state" / "progress_leafs.json"
DEFAULT_REQUIRED_TASKS = ROOT / "state" / "required-tasks.json"


def load_cached_progress(path=None):
    p = Path(path or DEFAULT_PROGRESS_LEAFS)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_required_ids(path=None):
    p = Path(path or DEFAULT_REQUIRED_TASKS)
    if not p.exists():
        return set()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {str(x) for x in data}
        return {str(x) for x in (data.get("required_ids") or [])}
    except (OSError, ValueError, AttributeError):
        return set()


def fetch_progress(api, catalog_data):
    """读取每个 unit 的 leaf 进度；返回 (leafs, required_ids, unit_flags)。"""

    course_id = catalog_data.get("course_id")
    if not course_id:
        raise SafeError("课程目录缺少 course_id")
    api.refresh_token()
    units = []
    for task in catalog_data.get("tasks") or []:
        up = task.get("url_path") or []
        if up and str(up[0]).lower().startswith("u") and up[0] not in units:
            units.append(up[0])
    leafs = {}
    unit_flags = {}
    for unit in units:
        url = f"https://ucontent.unipus.cn/course/api/v2/course_progress{course_id}/{unit}/{api.open_id}/default/"
        response = api.http.request(
            "GET", url, headers={"X-Annotator-Auth-Token": api.token}, timeout=25
        )
        try:
            body = response.json()
        except Exception:
            continue
        if not isinstance(body, dict) or body.get("code") not in (0, None):
            continue
        rt = body.get("rt") or {}
        leaf_set = rt.get("leafs") or {}
        leafs.update(leaf_set)
        unit_flags[unit] = (rt.get("state") or {}).get("pass")
    if not leafs:
        raise SafeError("未读取到旧版课程进度；登录态可能已失效，请重新登录")
    required = sorted(
        str(k) for k, v in leafs.items() if (v.get("strategies") or {}).get("required")
    )
    return leafs, required, unit_flags


def save_progress(leafs, required, unit_flags, leafs_path=None, required_path=None):
    leafs_path = Path(leafs_path or DEFAULT_PROGRESS_LEAFS)
    required_path = Path(required_path or DEFAULT_REQUIRED_TASKS)
    leafs_path.parent.mkdir(parents=True, exist_ok=True)
    leafs_path.write_text(json.dumps(leafs, ensure_ascii=False), encoding="utf-8")
    required_path.write_text(
        json.dumps({"required_ids": list(required), "unit_flags": unit_flags}, ensure_ascii=False),
        encoding="utf-8",
    )


def sum_progress(leafs, required, unit_flags=None):
    req_passed = [
        k for k in required if (leafs.get(k, {}).get("state") or {}).get("pass")
    ]
    all_passed = [
        k for k, v in leafs.items() if (v.get("state") or {}).get("pass")
    ]
    by_unit = Counter(k.split("g")[0] for k in required)
    passed_by_unit = Counter(k.split("g")[0] for k in req_passed)
    return {
        "total_leafs": len(leafs),
        "passed_leafs": len(all_passed),
        "required_total": len(required),
        "required_passed": len(req_passed),
        "required_remaining": [k for k in required if k not in set(req_passed)],
        "by_unit": {u: {"total": by_unit[u], "passed": passed_by_unit[u]} for u in sorted(by_unit)},
        "unit_flags": unit_flags or {},
    }
