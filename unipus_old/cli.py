"""`python -m unipus_old` 的命令行入口。"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .core import (
    API,
    SafeError,
    enumerate_answer,
    flatten_course,
    load_session,
    read_progress,
    resolve_url,
    save_progress,
)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATE = str(ROOT / "state" / "session.json")
DEFAULT_PROGRESS = str(ROOT / "state" / "progress.json")
DEFAULT_CATALOG = str(ROOT / "state" / "catalog.json")
DEFAULT_SOLVE_HISTORY = str(ROOT / "state" / "solve-history.jsonl")


def _api_from_state(state_path):
    return API(load_session(state_path).get("cookies", []))


def _pct(part, total):
    return round(part * 100 / total, 1) if total else 0.0


def _print_pages(pages):
    for i, page in enumerate(pages, 1):
        rules = Counter(str(x) for x in page.get("rules", []))
        rules_text = ",".join(f"{k}×{v}" for k, v in rules.items()) or "-"
        print(
            f"  {i}/{len(pages)} {page['page']}  qid={page['qid']}  "
            f"题目数={page['total']}  规则={rules_text}"
        )


def _load_catalog(path):
    p = Path(path)
    if not p.exists():
        raise SafeError("还没有课程目录缓存；请先运行 scan <旧版 courseCatalog URL>")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SafeError("目录缓存无法读取或已损坏") from exc


def _target_from_args(args):
    """支持 --url、--task（来自 scan 保存的目录）或直接 --course/--chapter。"""

    if getattr(args, "url", None):
        return resolve_url(args.url)
    task = getattr(args, "task", None)
    if task:
        data = _load_catalog(getattr(args, "catalog", None) or DEFAULT_CATALOG)
        tasks = data.get("tasks", [])
        if str(task).isdigit():
            idx = int(task)
            if not 1 <= idx <= len(tasks):
                raise SafeError("--task 编号超出范围")
            leaf = tasks[idx - 1]["url"]
        else:
            leaf = str(task).strip().strip("/")
            known = {str(t.get("url")) for t in tasks}
            if leaf not in known:
                raise SafeError("目录缓存里找不到这个任务 ID；请重新 scan 或检查拼写")
        cid = str(data.get("course_id") or "")
        if not cid:
            raise SafeError("目录缓存缺少 course_id；请重新 scan")
        if not cid.startswith("/"):
            cid = "/" + cid
        return cid, f"/{leaf}/"
    raise SafeError("请指定 --url、--task，或先 scan 课程目录后用 --task 编号")


def _build_task_page_url(data, obj):
    url_path = obj.get("url_path") or []
    if not url_path:
        raise SafeError("目录缓存是旧版本（缺少 URL 路径）；请重新运行 scan")
    catalog_url = data.get("catalog_url") or ""
    query = parse_qs(urlsplit(catalog_url).query)
    cid = (query.get("classId") or [""])[0]
    school_id = (query.get("school_id") or [""])[0]
    course_id = str(data.get("course_id") or "").lstrip("/")
    if not (cid and school_id and course_id):
        raise SafeError("目录缓存缺少 classId/school_id/course_id；请重新 scan")
    return (
        f"https://ucontent.unipus.cn/_pc_default/pc.html?cid={cid}&appid=5&schId={school_id}"
        f"#/{course_id}/courseware/{'/'.join(url_path)}/p_1"
    )


def _select_solve_targets(args):
    """解析 --task 的 id/序号列表，支持逗号分隔和 'choice'（全部 v3choice）。"""

    data = _load_catalog(getattr(args, "catalog", None) or DEFAULT_CATALOG)
    tasks = data.get("tasks", [])
    raw = getattr(args, "task", None)
    if raw is None:
        raw = []
    if isinstance(raw, str):
        raw = [raw]
    tokens = []
    for item in raw:
        tokens.extend(x for x in re.split(r"[,，;\s]+", str(item).strip()) if x)
    if not tokens:
        raise SafeError("solve 需要 --task <id/序号> 或 --url <旧版任务页URL>")
    selected = []
    seen = set()
    base_aliases = {
        "choice": "v3choice",
        "all-choice": "v3choice",
        "fillblank": "v3fillblank",
        "fill": "v3fillblank",
        "shortanswer": "v3shortanswer",
        "short": "v3shortanswer",
        "vocabulary": "v3vocabulary",
    }
    for token in tokens:
        lower = token.lower()
        if lower.isdigit():
            idx = int(token)
            if not 1 <= idx <= len(tasks):
                raise SafeError("--task 序号超出目录缓存范围")
            candidates = [tasks[idx - 1]]
        else:
            base_filter = base_aliases.get(lower, lower)
            if any(str(t.get("base") or "").lower() == base_filter for t in tasks):
                candidates = [t for t in tasks if str(t.get("base") or "").lower() == base_filter]
            else:
                candidates = [t for t in tasks if str(t.get("url")) == token.strip().strip("/")]
        if not candidates:
            raise SafeError("目录缓存里找不到这个任务 ID；请重新 scan")
        for obj in candidates:
            key = str(obj.get("url"))
            if key not in seen:
                seen.add(key)
                selected.append(obj)
    return data, selected


def _solve_task_urls(args):
    """返回 [(任务页 URL, 任务 id)]；--url 只产生一个目标。"""

    if getattr(args, "url", None):
        return [(args.url, "url")]
    data, selected = _select_solve_targets(args)
    return [(_build_task_page_url(data, obj), str(obj.get("url"))) for obj in selected]


def _task_page_url(args):
    """向后兼容的辅助函数：返回第一个 solve 目标 URL（供测试使用）。"""

    return _solve_task_urls(args)[0][0]


def _cmd_login(args):
    from playwright.sync_api import sync_playwright

    state_path = Path(args.state)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    auto = bool(getattr(args, "auto", False))
    username = password = ""
    if auto:
        cfg_path = Path(args.config)
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SafeError(f"读取账号配置失败：{cfg_path}") from exc
        username = str(cfg.get("username") or "").strip()
        password = str(cfg.get("password") or "")
        if not username or not password:
            raise SafeError("config.json 里没有 username/password；请先配置或使用不带 --auto 的手动登录")
        print("正在直连自动登录旧版 U 校园（账号密码已从 config.json 读取，不显示）...")
    else:
        print("正在直连打开旧版 U 校园登录页（绕过系统代理）...")
    headless = bool(getattr(args, "headless", False))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(

            headless=headless and auto,
            args=["--no-proxy-server", "--proxy-bypass-list=*"],
        )
        context = browser.new_context()
        page = context.new_page()
        page.set_default_timeout(30000)
        response = page.goto("https://u.unipus.cn/user/student", wait_until="domcontentloaded", timeout=45000)
        if response is not None and response.status >= 400:
            browser.close()
            raise SafeError(
                f"旧版登录页返回 HTTP {response.status}。请关闭 VPN/代理后再试（U 校园必须直连）。"
            )
        if auto:
            try:
                page.locator('[name="username"]').fill(username)
                page.locator('[name="password"]').fill(password)
                boxes = page.locator('[type="checkbox"]')
                if boxes.count() > 1:
                    boxes.nth(1).check()
                page.locator(".btn.btn-login.btn-fill").first.click()
                print("已提交登录表单；如出现验证码，请在 Edge 中手动完成。")
            except Exception as exc:
                if headless:
                    raise SafeError("自动登录页结构不符，请改用不带头部隐藏的手动登录") from exc
                print("自动填写未完全成功，请在 Edge 中手动完成登录。")
        else:
            print("请在弹出的 Edge 里手动完成登录（验证码也在此窗口完成）。")
        try:
            page.wait_for_selector(".my_course_box", timeout=args.timeout * 1000)
            context.storage_state(path=str(state_path))
        except Exception as exc:
            raise SafeError("未检测到登录成功（未出现我的班课页面）；请重试") from exc
        finally:
            browser.close()
    # 立即验证令牌接口，避免只保存了不能用的 cookies。
    api = API(load_session(state_path).get("cookies", []))
    api.refresh_token()
    print(f"登录成功，登录态已保存：{state_path}（令牌接口可用）")
    return 0


def _cmd_scan(args):
    api = _api_from_state(args.state)
    url = args.url
    if "courseCatalog" in url:
        course_id, course = api.course_catalog(url)
        tasks = flatten_course(course)
        actionable = [t for t in tasks if t.get("role") == "group" and (t.get("base") or t.get("tab_type"))]
        data = {
            "catalog_url": url,
            "course_id": course_id,
            "course_name": course.get("name") if isinstance(course, dict) else "",
            "tasks": actionable,
        }
        save_progress(args.catalog_out, data)
        print(f"模式：read-only；课程：{data['course_name'] or course_id}")
        print(f"course_id={course_id}；练习/任务节点 {len(actionable)} 个；已保存目录缓存：{args.catalog_out}")
        counts = Counter(str(t.get("base") or "(none)") for t in actionable)
        print("题型 base 统计：")
        for key, count in counts.most_common():
            print(f"  {count:>3}  {key}")
        limit = len(actionable) if args.all else max(0, args.limit)
        print(f"任务列表（前 {min(limit, len(actionable))} 个；--all 显示全部；--task 可用下列序号或 id）：")
        for i, t in enumerate(actionable[:limit], 1):
            path = " / ".join(t.get("path") or [])[-80:]
            print(f"  [{i:>3}] {t.get('url'):<9} {str(t.get('base') or '-'):<18} {path}")
        if limit < len(actionable):
            print(f"  ... 其余 {len(actionable) - limit} 项已保存在 {args.catalog_out}")
        return 0
    course, chapter = resolve_url(url)
    pages = api.summary(course, chapter)
    print(f"模式：read-only；course={course} chapter={chapter}；页数={len(pages)}")
    _print_pages(pages)
    if not pages:
        print("summary 没有可枚举的页面（可能是不支持的题型或尚未发布）")
    return 0


def _cmd_status(args):
    data = load_session(args.state)
    cookies = data.get("cookies", [])
    names = sorted({str(c.get("name")) for c in cookies})
    print(f"登录态文件可读：{args.state}；cookies={len(cookies)}；jwt={'jwt' in names}；未显示任何 token。")
    print("使用 doctor --probe 可直接验证登录态和 getToken 是否可用。")
    return 0


def _cmd_doctor(args):
    data = load_session(args.state)
    print(f"登录态结构正常：{len(data.get('cookies', []))} 个 cookies。")
    if getattr(args, "deepseek", False):
        from .deepseek import DeepSeekClient, load_deepseek_config

        cfg = load_deepseek_config(args.config)
        client = DeepSeekClient(cfg)
        reply = client.test_connection()
        print(f"DeepSeek 接口可用：model={cfg.get('model')}，返回={reply[:30]!r}（不显示 API Key）。")
    if not args.probe:
        return 0
    api = API(data.get("cookies", []))
    api.refresh_token()
    print(f"直连 getToken 成功：得到了标注令牌（长度 {len(api.token or '')}，不显示内容）。")
    return 0


def _run_pages(api, course, chapter, pages, args, save_path):
    """执行/展示已取得 summary 的任务页。"""

    if args.total is not None and args.total <= 0:
        raise SafeError("--total 必须大于 0")
    # 覆盖式 --total 仅供 summary.rules 缺失或接口变动时的调试用。
    if args.total is not None:
        for page in pages:
            page["total"] = args.total
            page["weights"] = [1.0] * args.total
    pass_score = getattr(args, "pass_score", None)
    if pass_score is not None and not 0 <= float(pass_score) <= 100:
        raise SafeError("--pass-score 必须在 0 到 100 之间")
    for page in pages:
        if int(page.get("total") or 0) <= 0:
            raise SafeError(
                f"summary 第 {page.get('page')} 页没有 rules，无法确定题目数；可先只读 scan 检查，不要盲猜提交"
            )
    targets = pages[: max(0, args.max_questions)]
    print(f"模式：{'LIVE（会向 U 校园提交答案）' if args.yes else 'dry-run（只读取 summary，不发送任何提交）'}")
    score_text = f"{pass_score:g} 分" if pass_score is not None else "100 分（全部正确）"
    print(f"将处理页数={len(targets)}；合格分={score_text}；最大提交尝试/页={args.max_attempts}；间隔={args.delay}s")
    _print_pages(targets)
    if not args.yes:
        print("未发送任何 POST。确认无误后加 --yes 才会真实提交。")
        return 0

    progress = {"course": course, "chapter": chapter, "pages": pages, "done": {}}
    if Path(save_path).exists():
        try:
            old = read_progress(save_path)
            if old.get("course") == course and old.get("chapter") == chapter:
                progress["done"] = dict(old.get("done") or {})
                print(f"读取已有断点：已完成 {len(progress['done'])} 页")
        except SafeError:
            pass

    done = progress["done"]
    for i, page in enumerate(targets, 1):
        qid = page["qid"]
        total = int(page["total"])
        if qid in done:
            print(f"[{i}/{len(targets)}] 已从断点跳过 qid={qid} 答案={done[qid]}")
            continue
        print(f"[{i}/{len(targets)}] 开始作答 qid={qid}，本页 {total} 道小题 ...")
        # 不把完整 qid 对应答案写入 stdout 之外的地方；进度文件保存在 state/ 下且已被 git 忽略。
        outcome = {}

        def track(attempt_no, attempt_choices, normalized):
            outcome["attempt"] = attempt_no
            outcome["answers"] = normalized

        try:
            answer = enumerate_answer(
                lambda q, n, choices: api.submit(course, chapter, q, choices),
                qid,
                total,
                max_attempts=args.max_attempts,
                delay=args.delay,
                pass_score=pass_score,
                weights=page.get("weights"),
                on_attempt=track,
            )
        except KeyboardInterrupt:
            save_progress(save_path, progress)
            print(f"已中断；已完成 {len(done)} 页并保存断点：{save_path}")
            return 130
        if answer is None:
            save_progress(save_path, progress)
            print(f"  达到 {args.max_attempts} 次提交上限仍未达合格分/未全对；停止本题页，不无限重试")
            continue
        done[qid] = answer
        save_progress(save_path, progress)
        if pass_score is None:
            print(f"  完成：{total} 题均返回 isRight=true（100 分）；进度已保存")
        else:
            weights = page.get("weights") or [1.0] * total
            answers = outcome.get("answers", [])
            earned = sum(float(w) for w, a in zip(weights, answers) if a["isRight"])
            percent = earned * 100.0 / sum(float(w) for w in weights) if weights else 0
            print(
                f"  完成：本次 {earned:g}/{sum(float(w) for w in weights):g} 分（{percent:.1f}%），"
                f"达到设置的合格分 {pass_score:g}；共提交 {outcome.get('attempt', '?')} 次；进度已保存"
            )
    total_pages = len(targets)
    print(f"结束：成功 {len(done)}/{total_pages} 页（如遇上限/不支持题型会保留断点待复查）")
    return 0


def _cmd_run(args):
    api = _api_from_state(args.state)
    if getattr(args, "task", None) and not getattr(args, "url", None):
        course, chapter = _target_from_args(args)
        pages = api.summary(course, chapter)
    else:
        course, chapter = _target_from_args(args)
        pages = api.summary(course, chapter)
    return _run_pages(api, course, chapter, pages, args, args.progress)


def _cmd_solve(args):
    from .solver import solve_task
    from .deepseek import CachedDeepSeekClient, DeepSeekClient, load_deepseek_config

    targets = _solve_task_urls(args)
    config = load_deepseek_config(args.config)
    base_client = DeepSeekClient(config)
    if getattr(args, "no_cache", False):
        client = base_client
    else:
        client = CachedDeepSeekClient(base_client, ROOT / "state" / "answer-cache.json")
    print("模式：DeepSeek 作答" + (" + 真实提交" if args.yes else "（dry-run：只预览模型答案，不点击/不提交）"))
    print(f"本次共 {len(targets)} 个任务。")
    history = Path(args.history)
    history.parent.mkdir(parents=True, exist_ok=True)
    done_urls = set()
    passed_ids = set()
    try:
        from .progress import load_cached_progress

        passed_ids = {
            str(k) for k, v in load_cached_progress().items()
            if (v.get("state") or {}).get("pass")
        }
    except Exception:
        pass
    if history.exists():
        try:
            for line in history.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("submitted") is True and rec.get("all_right") is True:
                    done_urls.add(rec.get("task_url"))
        except (OSError, ValueError):
            pass
    succeeded = 0
    failed = 0
    submitted_ok = 0
    video_ok = 0
    content_ok = 0
    skipped = 0
    for index, (url, task_id) in enumerate(targets, 1):
        print(f"\n=== [{index}/{len(targets)}] 任务 {task_id} ===")
        print("目标：", url)
        if (url in done_urls or task_id in passed_ids) and not getattr(args, "force", False):
            skipped += 1
            print("历史记录/进度缓存显示该任务已通过，跳过；如需重做加 --force。")
            continue
        try:
            result = solve_task(
                url,
                state_path=args.state,
                client=client,
                submit=bool(args.yes),
                headless=bool(args.headless),
                timeout_ms=args.timeout * 1000,
            )
        except SafeError as exc:
            failed += 1
            print("失败：", exc, file=sys.stderr)
            continue
        kind = result.get("kind", "choice")
        if kind == "video":
            print("视频任务：", result["direction"])
            if not args.yes:
                print("dry-run：检测到视频任务，但未播放（加 --yes 才播放）。")
            else:
                print("视频已静音播放到结束，并已等待旧版进度接口上报。")
                video_ok += 1
            record = {
                "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                "task_id": task_id,
                "task_url": url,
                "mode": result.get("mode"),
                "kind": "video",
                "direction": result["direction"],
                "model_answers": [],
                "submitted": bool(result.get("submitted")),
                "all_right": result.get("all_right"),
                "video_completed": bool(result.get("video_completed")),
                "video_duration": result.get("video_duration"),
                "video_rate": result.get("video_rate"),
            }
            with history.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            succeeded += 1
            continue
        if kind == "content":
            print("阅读/内容页：", result["direction"])
            if not args.yes:
                print("dry-run：仅识别到内容页，未额外滚动/等待。")
            else:
                print("已温和滚动并停留阅读，等待旧版进度上报。")
                content_ok += 1
            record = {
                "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                "task_id": task_id,
                "task_url": url,
                "mode": result.get("mode"),
                "kind": "content",
                "direction": result["direction"],
                "content_chars": result.get("content_chars"),
                "model_answers": [],
                "submitted": bool(result.get("submitted")),
                "all_right": result.get("all_right"),
            }
            with history.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            succeeded += 1
            continue
        pages = result.get("pages") or []
        if len(pages) > 1:
            print(f"该任务共 {len(pages)} 页，逐页作答摘要：")
            for pi, pg in enumerate(pages, 1):
                pk = pg.get("kind")
                if pk == "text":
                    print(f"  第{pi}页：填空/简答 {pg.get('fields_count', 0)} 个输入框")
                    for ai, ans in enumerate(pg.get("model_answers") or [], 1):
                        print(f"    {ai}. {str(ans)[:160]}")
                elif pk in ("choice", "checkbox", "radio"):
                    answers = pg.get("model_answers") or []
                    label = {"choice": "选择题", "checkbox": "复选组", "radio": "单选组"}[pk]
                    print(f"  第{pi}页：{label} {pg.get('question_count', 1)} 组，答案 {answers}")
                elif pk == "sequence":
                    print(f"  第{pi}页：排序/匹配 {''.join(pg.get('model_answers') or [])}")
                else:
                    print(f"  第{pi}页：{pk} 已完成")
        elif kind == "choice":
            groups = result.get("groups") or []
            print("题干/要求：", result["direction"])
            if len(groups) > 1:
                print(f"本页共 {len(groups)} 道选择题：")
                for group in groups:
                    print(f"  [{group.get('number')}] {group.get('question')}")
                    print("      选项：" + " | ".join(f"{o['letter']}. {o['text']}" for o in group["options"]))
                    print("      DeepSeek：" + ",".join(group["model_answers"]))
            else:
                for opt in result["options"]:
                    print(f"  {opt['letter']}. {opt['text']}")
                print("DeepSeek 答案：", ",".join(result["model_answers"]))
        elif kind == "checkbox":
            print("题干/要求：", result["direction"])
            for group in result.get("groups") or []:
                print(f"  [{group.get('number')}] {group.get('question')}")
                print("      选项：" + " | ".join(f"{o['letter']}. {o['text']}" for o in group["options"]))
                print("      DeepSeek：" + ",".join(group["model_answers"]))
        elif kind == "radio":
            print("题干/要求：", result["direction"])
            for group in result.get("groups") or []:
                print(f"  [{group.get('number')}] {group.get('question')}")
                print("      选项：" + " | ".join(f"{o['letter']}. {o['text']}" for o in group["options"]))
                print("      选择：" + ",".join(group.get("model_answers") or []))
        elif kind == "sequence":
            print("题干/要求：", result["direction"])
            option_map = {o["letter"]: o["text"] for o in result.get("options") or []}
            for row, letter in zip(result.get("rows") or [], result["model_answers"]):
                print(f"  {row.get('label')}  →  {letter}. {option_map.get(letter, '')}")
            print("目标顺序：", " → ".join(result["model_answers"]), "（原顺序：", "".join(result.get("before_order") or []), "）")
        else:
            text_preview = result["direction"][:900]
            print("题目文本（节选）：", text_preview + ("..." if len(result["direction"]) > 900 else ""))
            print("DeepSeek 答案（按输入框顺序）：")
            for i, ans in enumerate(result["model_answers"], 1):
                print(f"  {i}. {ans}")
        if not args.yes:
            print("dry-run 完成：已调用 DeepSeek，但未填写、未点击、未提交。")
        else:
            if kind == "choice":
                if result.get("question_count", 1) > 1:
                    print(f"已选中 {result.get('question_count')} 道题目的答案选项。")
                else:
                    print("已选中选项：", ",".join(result["model_answers"]))
            elif kind == "checkbox":
                print(f"已勾选 {result.get('question_count', 1)} 组复选框。")
            elif kind == "radio":
                print(f"已选择 {result.get('question_count', 1)} 组单选按钮。")
            elif kind == "sequence":
                print("已通过拖拽把排序题调整到模型给出的顺序：" + "".join(result["model_answers"]))
            else:
                print(f"已填写 {result.get('fields_count')} 个输入框。")
            if result.get("captured"):
                if result.get("all_right") is True:
                    submitted_ok += 1
                    print(
                        f"提交成功：{result.get('correct_count')}/{result.get('answers_count')} "
                        f"小题返回 isRight=true（HTTP {result.get('http_status')}）"
                    )
                elif result.get("answers_count"):
                    print(
                        f"已提交：正确 {result.get('correct_count', 0)}/{result.get('answers_count')} 小题"
                        f"（HTTP {result.get('http_status')}）；可再次运行以让 DeepSeek 重试"
                    )
                else:
                    print(f"已收到提交响应 HTTP {result.get('http_status')}，但未解析到 user_answers；请回页面确认结果")
            else:
                print(result.get("message") or "已点击提交，但未捕获到接口响应；请回页面确认结果")
        # 保存一份脱敏运行记录（不含 cookies、API Key、token）。
        record = {
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "task_id": task_id,
            "task_url": url,
            "mode": result.get("mode"),
            "kind": kind,
            "fields_count": result.get("fields_count"),
            "question_count": result.get("question_count", 1),
            "page_count": result.get("page_count", 1),
            "direction": result["direction"],
            "options": result["options"],
            "groups": result.get("groups", []),
            "pages": result.get("pages", []),
            "rows": result.get("rows", []),
            "model_answers": result["model_answers"],
            "submitted": bool(result.get("submitted")),
            "captured": bool(result.get("captured")),
            "http_status": result.get("http_status"),
            "answers_count": result.get("answers_count"),
            "correct_count": result.get("correct_count"),
            "all_right": result.get("all_right"),
        }
        with history.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        succeeded += 1
    print(f"\n汇总：本次成功处理 {succeeded}/{len(targets)}；失败 {failed}；已完成跳过 {skipped}。")
    if args.yes:
        print(f"其中提交且返回全部正确 {submitted_ok} 个。")
        if video_ok:
            print(f"其中视频播放完成 {video_ok} 个。")
        if content_ok:
            print(f"其中阅读/内容页完成 {content_ok} 个。")
    else:
        print("本轮为 dry-run，没有点击选项或提交。")
    print(f"运行记录已保存：{history}")
    if isinstance(client, CachedDeepSeekClient):
        print(f"答案缓存：命中 {client.hits} 次，新增 {client.misses} 次。")
    return 0 if failed == 0 else 1


def _cmd_history(args):
    p = Path(args.history)
    if not p.exists():
        print("还没有运行记录。")
        return 0
    records = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    for rec in records[-max(1, args.limit):]:
        if rec.get("kind") == "video":
            status = "视频已完成" if rec.get("submitted") is True else "视频 dry-run"
        elif rec.get("submitted") is True:
            status = "已提交：全部正确" if rec.get("all_right") is True else "已提交：有错误/待确认"
        else:
            status = "dry-run 未提交"
        direction = str(rec.get("direction") or "").replace("\n", " ")[:58]
        print(f"{rec.get('time', '')} | {rec.get('task_id') or 'url':<8} | {status:<12} | 答案 {','.join(rec.get('model_answers') or [])} | {direction}")
    return 0


def _cmd_study(args):
    from .study import run_study

    targets = _solve_task_urls(args)
    return run_study(
        [url for url, _ in targets],
        minutes=args.minutes,
        state_path=args.state,
        headless=bool(args.headless),
    )


def _cmd_progress(args):
    from .progress import (
        DEFAULT_PROGRESS_LEAFS,
        fetch_progress,
        load_cached_progress,
        save_progress,
        sum_progress,
    )

    if args.refresh:
        try:
            catalog = json.loads(Path(args.catalog).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SafeError("读取课程目录失败；请先运行 scan") from exc
        leafs, required, unit_flags = fetch_progress(_api_from_state(args.state), catalog)
        save_progress(leafs, required, unit_flags)
        print(f"已刷新进度缓存：{DEFAULT_PROGRESS_LEAFS}")
    else:
        leafs = load_cached_progress()
        required = sorted(
            str(k) for k, v in leafs.items() if (v.get("strategies") or {}).get("required")
        )
        unit_flags = {}
    if not leafs:
        raise SafeError("还没有进度缓存；请运行 progress --refresh")
    summary = sum_progress(leafs, required, unit_flags)
    print(
        f"必修任务：{summary['required_passed']}/{summary['required_total']} 已通过；"
        f"全部叶子通过：{summary['passed_leafs']}/{summary['total_leafs']}"
    )
    for unit, counts in summary["by_unit"].items():
        print(f"  {unit}: 必修 {counts['passed']}/{counts['total']}")
    if summary["required_remaining"]:
        print("未完成必修：" + " ".join(summary["required_remaining"]))
    else:
        print("所有必修任务均已通过。")
    if args.verbose:
        for k in sorted(leafs):
            v = leafs[k]
            print(f"{k} pass={((v.get('state') or {}).get('pass'))} required={((v.get('strategies') or {}).get('required'))}")
    return 0


def _cmd_resume(args):
    progress = read_progress(args.progress)
    if not isinstance(progress, dict) or not progress.get("pages"):
        raise SafeError("进度文件没有可恢复的 pages；请先用 run --yes 开始任务")
    api = _api_from_state(args.state)
    course = progress.get("course")
    chapter = progress.get("chapter")
    pages = progress.get("pages")
    if not course or not chapter or not isinstance(pages, list):
        raise SafeError("进度文件格式不完整")
    return _run_pages(api, course, chapter, pages, args, args.progress)


def build_parser():
    p = argparse.ArgumentParser(prog="unipus-old", description="旧版 U 校园学习辅助：DeepSeek 作答 CLI（另含旧枚举诊断命令）")
    p.add_argument("--state", default=DEFAULT_STATE, help=f"Playwright 登录态文件（默认 {DEFAULT_STATE}）")
    sub = p.add_subparsers(dest="cmd", required=True)

    ai = sub.add_parser("ai-version", help="启动独立的 UnipusAI-Helper 桌面版")
    ai.add_argument("--config", default=str(ROOT / "config.json"), help="可选配置，读取 ai_helper_path 字段")

    login = sub.add_parser("login", help="直连登录并保存登录态；--auto 用 config.json 的账号密码自动登录")
    login.add_argument("--auto", action="store_true", help="自动填写 config.json 里的 username/password")
    login.add_argument("--headless", action="store_true", help="--auto 时不显示 Edge（遇到验证码请改用可见窗口）")
    login.add_argument("--config", default=str(ROOT / "config.json"), help="账号配置文件")
    login.add_argument("--timeout", type=int, default=300, help="等待登录的秒数（默认 300）")
    sub.add_parser("status", help="检查本地登录态结构")
    doctor = sub.add_parser("doctor", help="检查登录态；--probe 会用 getToken 在线验证")
    doctor.add_argument("--probe", action="store_true")
    doctor.add_argument("--deepseek", action="store_true", help="同时测试 DeepSeek 接口（消耗极少量额度）")
    doctor.add_argument("--config", default=str(ROOT / "config.json"), help="DeepSeek 配置文件")

    scan = sub.add_parser("scan", help="只读扫描：课程目录 URL 或一个任务 URL")
    scan.add_argument("url")
    scan.add_argument("--limit", type=int, default=30)
    scan.add_argument("--all", action="store_true")
    scan.add_argument("--catalog-out", default=DEFAULT_CATALOG)

    solve = sub.add_parser("solve", help="DeepSeek 模式：读取选择题 → 调 DeepSeek → (可选)选中并提交")
    solve.add_argument("--url", help="旧版 courseware 任务页 URL")
    solve.add_argument("--task", nargs="+", help="scan 后的 id（u2g25）/序号；可多个；choice=全部 v3choice，亦支持 v3fillBlank / v3shortAnswer 等 base 值")
    solve.add_argument("--catalog", default=DEFAULT_CATALOG)
    solve.add_argument("--config", default=str(ROOT / "config.json"), help="DeepSeek 配置文件")
    solve.add_argument("--yes", action="store_true", help="确认选中模型答案并点击提交；不加只预览（仍会调用模型）")
    solve.add_argument("--force", action="store_true", help="即使历史记录显示该任务已全部正确，也强制重做")
    solve.add_argument("--no-cache", action="store_true", help="不使用本地答案缓存（默认缓存会避免同一题重复调用 DeepSeek）")
    solve.add_argument("--headless", action="store_true", help="不显示自动化的 Edge 窗口")
    solve.add_argument("--timeout", type=int, default=45, help="页面打开超时秒数")
    solve.add_argument("--history", default=DEFAULT_SOLVE_HISTORY, help="脱敏运行记录 JSONL")

    hist = sub.add_parser("history", help="查看最近 DeepSeek 作答记录（同 state/solve-history.jsonl）")
    hist.add_argument("--limit", type=int, default=10)
    hist.add_argument("--history", default=DEFAULT_SOLVE_HISTORY)
    sub.add_parser("workbench", help="打开桌面工作台（任务列表、DeepSeek 预览/提交、日志、配置诊断）")
    study = sub.add_parser("study", help="学习时长模式：在任务页静音播放媒体/停留指定分钟，不提交")
    study.add_argument("--url", help="旧版任务页 URL（与 --task 二选一）")
    study.add_argument("--task", nargs="+", help="scan 后的任务 id / 序号，可多个")
    study.add_argument("--catalog", default=DEFAULT_CATALOG)
    study.add_argument("--minutes", type=float, default=30, help="总学习时长（分钟，可小数）")
    study.add_argument("--headless", action="store_true")
    prog = sub.add_parser("progress", help="读取/刷新课程必修进度，供完成度检查和工作台筛选使用")
    prog.add_argument("--refresh", action="store_true", help="在线读取旧版课程进度并写入 state/")
    prog.add_argument("--catalog", default=DEFAULT_CATALOG)
    prog.add_argument("--verbose", action="store_true")
    prog.add_argument("--state", default=str(DEFAULT_STATE))

    for name in ("run", "resume"):
        x = sub.add_parser(name, help=("旧枚举法运行任务（仅保留用于诊断，不推荐）" if name == "run" else "旧枚举法断点恢复"))
        if name == "run":
            x.add_argument("--url", help="旧版 courseware 任务页 URL")
            x.add_argument("--task", help="scan 后的任务 id（如 u2g25）或序号")
            x.add_argument("--catalog", default=DEFAULT_CATALOG)
        x.add_argument("--yes", action="store_true", help="确认真实提交（不加即 dry-run）")
        x.add_argument("--total", type=int, default=None, help="仅调试：覆盖 summary 的每页题目数")
        x.add_argument("--max-questions", type=int, default=10, help="最多处理几页（每页可能含多道小题）")
        x.add_argument("--max-attempts", type=int, default=8, help="每页最多提交几次")
        x.add_argument("--pass-score", type=float, default=None, help="百分制合格分数；达到即停止枚举，默认 None=要求 100 分全对")
        x.add_argument("--delay", type=float, default=1.0, help="每页两次提交之间的等待秒数")
        x.add_argument("--progress", default=DEFAULT_PROGRESS)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "ai-version":
            from .unified import launch_ai_helper
            return launch_ai_helper(args.config)
        if args.cmd == "login":
            return _cmd_login(args)
        if args.cmd == "status":
            return _cmd_status(args)
        if args.cmd == "doctor":
            return _cmd_doctor(args)
        if args.cmd == "scan":
            return _cmd_scan(args)
        if args.cmd == "solve":
            return _cmd_solve(args)
        if args.cmd == "history":
            return _cmd_history(args)
        if args.cmd == "workbench":
            from .gui import run_workbench

            return run_workbench()
        if args.cmd == "progress":
            return _cmd_progress(args)
        if args.cmd == "study":
            return _cmd_study(args)
        if args.cmd == "run":
            return _cmd_run(args)
        if args.cmd == "resume":
            return _cmd_resume(args)
    except (SafeError, KeyboardInterrupt) as exc:
        print(str(exc) or "已中断", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
