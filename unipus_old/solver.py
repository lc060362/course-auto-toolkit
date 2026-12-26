"""支持多页任务的 DeepSeek 作答主流程（旧版 Unit test、Translation 等）。"""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

from .core import SafeError
from .ai_runner import (
    _active_option_indexes,
    _submit_and_wait,
    click_checkbox_answers,
    click_radio_answers,
    click_answers,
    dismiss_known_popups,
    drag_sequence_to_order,
    extract_checkbox_groups,
    extract_choice_groups,
    extract_radio_groups,
    extract_sequence_question,
    extract_text_question,
    fill_text_fields,
    sequence_current_order,
)

ROOT = Path(__file__).resolve().parent.parent


def _save_failure_snapshot(page, task_url):
    """失败时保存截图和 HTML，便于后续适配；不包含配置/密钥。"""

    try:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        tail = task_url.rstrip("/").split("/")[-1] or "task"
        safe_tail = re.sub(r"[^A-Za-z0-9_.-]+", "_", tail)[:40]
        out_dir = ROOT / "state" / "failures"
        out_dir.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(out_dir / f"{stamp}_{safe_tail}.png"), full_page=True)
        (out_dir / f"{stamp}_{safe_tail}.html").write_text(page.content(), encoding="utf-8")
    except Exception:
        pass


def _read_step(page):
    """读取旧版页面的 stepInfo，返回 (当前页, 总页数)；没有分页时返回 (1, 1)。"""

    loc = page.locator('[class^="stepInfo-"]')
    if not loc.count():
        return 1, 1
    try:
        nums = re.findall(r"\d+", loc.first.inner_text())
        if len(nums) >= 2:
            return int(nums[0]), int(nums[-1])
    except Exception:
        pass
    return 1, 1


def _complete_video_page(page, client, task_url, write=False):
    """旧版视频学习任务：按配置倍速静音播放到结束，等待进度接口上报。"""

    video = page.locator("video").first
    try:
        duration = float(video.evaluate("(v) => Number(v.duration || 0)"))
    except Exception:
        duration = 0.0
    try:
        rate = float((getattr(client, "config", {}) or {}).get("video_playback_rate") or 2)
    except (TypeError, ValueError):
        rate = 2.0
    rate = min(4.0, max(0.25, rate))
    result = {
        "task_url": task_url,
        "kind": "video",
        "direction": f"视频学习任务（时长约 {duration:.0f} 秒，倍速 {rate:g}）",
        "options": [],
        "model_answers": [],
        "submitted": False,
        "video_duration": round(duration, 1),
        "video_rate": rate,
    }
    if not write:
        result["mode"] = "dry-run"
        return result
    try:
        video.evaluate(
            "(v, rate) => { v.muted = true; v.playbackRate = rate; const p = v.play(); if (p && p.catch) p.catch(() => {}); }",
            rate,
        )
    except Exception as exc:
        raise SafeError("视频无法开始播放；可能被浏览器策略拦截") from exc
    deadline = time.time() + max(30, duration / rate + 35)
    state = {"ended": False}
    while time.time() < deadline:
        page.wait_for_timeout(800)
        try:
            state = video.evaluate(
                "(v) => ({ended: Boolean(v.ended), ct: Number(v.currentTime || 0), dur: Number(v.duration || 0), paused: Boolean(v.paused)})"
            )
        except Exception:
            continue
        if state.get("ended"):
            break
    if not state.get("ended"):
        raise SafeError(
            f"视频未在预期时间内播放完（当前 {state.get('ct', 0):.0f}/{duration:.0f} 秒）；可重试或检查页面是否暂停"
        )
    # 等旧版播放器把进度 POST 上报后再返回。
    page.wait_for_timeout(2600)
    result.update(
        {
            "mode": "live",
            "submitted": True,
            "captured": True,
            "video_completed": True,
            "answers_count": 1,
            "correct_count": 1,
            "all_right": True,
            "http_status": None,
        }
    )
    return result


def _complete_content_page(page, task_url, write=False):
    """阅读/纯内容页：无输入控件与提交按钮，停留+滚动即可由旧版自动记进度。"""

    try:
        text = page.locator("body").inner_text()
    except Exception:
        text = ""
    result = {
        "task_url": task_url,
        "kind": "content",
        "direction": f"阅读/内容页（约 {len(text)} 字符）",
        "options": [],
        "content_chars": len(text),
        "model_answers": [],
        "submitted": False,
    }
    if not write:
        result["mode"] = "dry-run"
        return result
    # 页面已在等待控件阶段停留过；再温和滚动与短停留，让平台心跳/阅读进度完成上报。
    try:
        for _ in range(4):
            page.mouse.wheel(0, 750)
            page.wait_for_timeout(650)
        page.wait_for_timeout(2500)
    except Exception:
        pass
    result.update(
        {
            "mode": "live",
            "submitted": True,
            "captured": True,
            "all_right": True,
            "answers_count": 1,
            "correct_count": 1,
            "http_status": None,
        }
    )
    return result


def _complete_checkbox_page(page, client, task_url, checkbox_data, write=False):
    """处理旧版 CSS Modules 多选复选框（Warm up / Self-reflection 等）。"""

    groups = checkbox_data.get("groups") or []
    direction = checkbox_data.get("direction") or ""
    material = checkbox_data.get("material") or ""
    # Self-reflection 是自评清单，没有标准答案：全选“我可以做到”即可完成。
    is_self_reflection = "whether you can do the following tasks" in direction.lower()
    if is_self_reflection:
        answers_list = [[opt["letter"] for opt in g["options"]] for g in groups]
    else:
        answers_list = client.answer_choice_batch(direction, material, groups)
    for group, answers in zip(groups, answers_list):
        group["model_answers"] = answers
    result = {
        "task_url": task_url,
        "kind": "checkbox",
        "direction": direction or "\n".join(g["question"] for g in groups),
        "options": [],
        "groups": groups,
        "question_count": len(groups),
        "model_answers": [",".join(g["model_answers"]) for g in groups] if len(groups) > 1 else list(groups[0]["model_answers"]),
        "submitted": False,
    }
    if not write:
        result["mode"] = "dry-run"
        return result
    for group in groups:
        click_checkbox_answers(page, group["options"], group["model_answers"])
    return result


def _complete_sequence_page(page, client, task_url, sequence_data, write=False):
    """处理旧版 sequence-pc 段落匹配/拖拽排序表格。"""

    rows = sequence_data.get("rows") or []
    options = sequence_data.get("options") or []
    if not rows or not options:
        raise SafeError("排序题缺少行或选项")
    groups = [{"number": r["number"], "question": r["label"], "options": options} for r in rows]
    direction = (
        (sequence_data.get("direction") or "")
        + "\n这是段落匹配/拖拽排序题：每一行只能放一个卡片字母，每张卡片只能使用一次，必须把所有卡片各用一次。"
    )
    raw_answers = client.answer_choice_batch(direction, sequence_data.get("material") or "", groups)
    target = []
    for i, answers in enumerate(raw_answers, 1):
        if len(answers) != 1:
            raise SafeError(f"排序题第 {i} 行模型返回了多个选项 {answers}")
        target.append(answers[0])
    expected_letters = sorted(o["letter"] for o in options)
    if sorted(target) != expected_letters:
        raise SafeError(f"排序题答案没有一一对应全部选项：{target}")
    before = sequence_current_order(page)
    for group, letter in zip(groups, target):
        group["model_answers"] = [letter]
    result = {
        "task_url": task_url,
        "kind": "sequence",
        "direction": sequence_data.get("direction") or "",
        "options": options,
        "groups": groups,
        "rows": rows,
        "before_order": before,
        "model_answers": target,
        "submitted": False,
    }
    if not write:
        result["mode"] = "dry-run"
        return result
    drag_sequence_to_order(page, target)
    after = sequence_current_order(page)
    if after != target:
        raise SafeError(f"拖拽后顺序不符：期望 {target}，实际 {after}")
    result["reordered"] = True
    return result


def _complete_radio_page(page, client, task_url, radio_data, write=False):
    """处理旧版 single-choice--options 单选按钮组（含自评量表）。"""

    groups = radio_data.get("groups") or []
    direction = radio_data.get("direction") or ""
    is_self_rating = (
        "degree to which you have learned" in direction.lower()
        or "think about whether you can do the following tasks" in direction.lower()
    )
    if is_self_rating:
        # 自评量表：统一选择最高档（通常最后一档“very good”），无需消耗模型额度。
        answers_list = [[g["options"][-1]["letter"]] for g in groups]
    else:
        answers_list = client.answer_choice_batch(direction, radio_data.get("material") or "", groups)
        for group, answers in zip(groups, answers_list):
            if len(answers) != 1:
                raise SafeError(f"单选组 {group.get('number')} 返回了多个答案：{answers}")
    for group, answers in zip(groups, answers_list):
        group["model_answers"] = answers
    result = {
        "task_url": task_url,
        "kind": "radio",
        "direction": direction,
        "options": [],
        "groups": groups,
        "question_count": len(groups),
        "model_answers": [g["model_answers"][0] for g in groups],
        "submitted": False,
    }
    if not write:
        result["mode"] = "dry-run"
        return result
    click_radio_answers(page, groups, answers_list)
    return result


def _solve_current_page(page, client, task_url, write=False):
    """处理当前显示页面：读取控件 → 调 DeepSeek → write=True 时点击/填框。"""

    # 等待选项型或输入框型控件出现（旧版不同题型用不同控件）。
    deadline = time.time() + 15
    choice_data = None
    checkbox_data = None
    sequence_data = None
    radio_data = None
    text_question = None
    video_mode = False
    started = time.time()
    while time.time() < deadline:
        choice = extract_choice_groups(page)
        checkbox = extract_checkbox_groups(page)
        sequence = extract_sequence_question(page)
        radio = extract_radio_groups(page)
        textq = extract_text_question(page)
        if choice["groups"] or checkbox["groups"] or radio["groups"] or sequence["rows"] or textq["fields"]:
            choice_data, checkbox_data, radio_data, sequence_data, text_question = (
                choice, checkbox, radio, sequence, textq
            )
            break
        if time.time() - started >= 4.5 and page.locator("video:visible").count():
            video_mode = True
            break
        page.wait_for_timeout(500)
    has_choice = bool(choice_data and choice_data.get("groups"))
    has_radio = bool(radio_data and radio_data.get("groups"))
    has_sequence = bool(
        sequence_data
        and sequence_data.get("rows")
        and sequence_data.get("options")
        and any(r.get("current_letter") for r in sequence_data["rows"])
    )
    has_fields = bool(text_question and text_question.get("fields"))
    if not has_choice and not has_radio and not has_sequence and not has_fields and video_mode:
        return _complete_video_page(page, client, task_url, write=write)
    if (
        not has_choice
        and not has_radio
        and not has_sequence
        and not has_fields
        and checkbox_data
        and checkbox_data.get("groups")
    ):
        page.wait_for_timeout(800)
        return _complete_checkbox_page(page, client, task_url, checkbox_data, write=write)
    if not has_choice and not has_sequence and not has_fields and has_radio:
        page.wait_for_timeout(500)
        return _complete_radio_page(page, client, task_url, radio_data, write=write)
    if not has_choice and not has_fields and has_sequence:
        page.wait_for_timeout(500)
        return _complete_sequence_page(page, client, task_url, sequence_data, write=write)
    if choice_data is None or (not has_choice and not has_fields):
        try:
            content_len = len(page.locator("body").inner_text())
        except Exception:
            content_len = 0
        # 旧版阅读/内容页共用布局里可能也带隐藏的公共录音按钮；正文充足时优先按内容页处理。
        if not has_choice and not has_fields and not has_sequence and content_len >= 500:
            return _complete_content_page(page, task_url, write=write)
        try:
            is_recording = bool(
                page.locator("#chivoxAipanel, #__btn_record, #__btn_play, .record-icon, .oral-record-btn").count()
            )
        except Exception:
            is_recording = False
        if is_recording:
            raise SafeError(
                "当前为口语/录音类题型（检测到 Chivox/录音控件）；当前版本尚未接入虚拟麦克风与音源注入，已跳过"
            )
        raise SafeError("当前页面未识别到可作答的选择题选项或输入框；该题型尚未适配")
    groups = choice_data["groups"]
    if groups and text_question["fields"]:
        raise SafeError("当前页面同时包含选项与输入框，混合题型暂未适配")
    page.wait_for_timeout(800)
    page.mouse.move(3, 3)
    if groups:
        if not choice_data["direction"] and not any(g["question"] for g in groups):
            raise SafeError("未能从页面提取完整题干与选项")
        material = choice_data.get("material") or ""
        try:
            batch_answers = client.answer_choice_batch(choice_data["direction"], material, groups)
            for group, answers in zip(groups, batch_answers):
                group["model_answers"] = answers
        except SafeError as exc:
            # 只有模型返回格式异常时才回退逐题调用；网络/鉴权错误直接抛出，避免重复消耗。
            text = str(exc)
            if not any(k in text for k in ("未返回长度", "无法解析", "不在页面选项")):
                raise
            for group in groups:
                prompt = "\n".join(x for x in (choice_data["direction"], material, group["question"]) if x)
                group["model_answers"] = client.answer_choice(prompt, group["options"])
        if len(groups) == 1:
            model_answers = list(groups[0]["model_answers"])
        else:
            model_answers = [",".join(g["model_answers"]) for g in groups]
        result = {
            "task_url": task_url,
            "kind": "choice",
            "direction": choice_data["direction"] or "\n".join(g["question"] for g in groups),
            "options": groups[0]["options"] if len(groups) == 1 else [],
            "groups": groups,
            "question_count": len(groups),
            "context_chars": len(material),
            "model_answers": model_answers,
            "submitted": False,
        }
        if not write:
            result["mode"] = "dry-run"
            return result
        expected_indexes = []
        for group in groups:
            click_answers(page, group["options"], group["model_answers"])
            for opt in group["options"]:
                if opt["letter"] in group["model_answers"]:
                    expected_indexes.append(opt["dom_index"])
        active_indexes = _active_option_indexes(page)
        if sorted(active_indexes) != sorted(expected_indexes):
            result["active_indexes"] = sorted(active_indexes)
            raise SafeError(
                f"页面选中项与模型答案不一致：期望选项索引 {sorted(expected_indexes)}，实际 {sorted(active_indexes)}"
            )
    else:
        if not text_question["text"]:
            raise SafeError("未能从页面提取题目文本")
        field_count = len(text_question["fields"])
        answers = client.answer_text(text_question["text"], field_count)
        result = {
            "task_url": task_url,
            "kind": "text",
            "direction": text_question["text"],
            "options": [],
            "fields_count": field_count,
            "model_answers": list(answers),
            "submitted": False,
        }
        if not write:
            result["mode"] = "dry-run"
            return result
        fill_text_fields(page, answers)
    return result


def _advance_to_next_page(page, current, total, timeout_s=25):
    """点击旧版编辑器的“下一节/下一页”，等待 stepInfo 的当前页增加。"""

    buttons = page.locator("button.ant-btn.next:visible")
    if not buttons.count():
        raise SafeError("多页任务找不到可用的下一页按钮")
    buttons.first.click(timeout=5000)
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        page.wait_for_timeout(500)
        now, count = _read_step(page)
        if now != current:
            return now, count
    raise SafeError("点击下一页后页面没有切换；分页结构可能已变化")


def solve_task(task_url, state_path, client, submit=False, headless=True, timeout_ms=45000):
    """打开旧版任务页，读取题目并调用 DeepSeek；支持旧版分页题型（Translation 等）。"""

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(

            headless=bool(headless),
            args=[
                "--no-proxy-server",
                "--proxy-bypass-list=*",
                "--use-fake-ui-for-media-stream",
                "--autoplay-policy=no-user-gesture-required",
            ],
        )
        context = browser.new_context(
            storage_state=str(state_path), viewport={"width": 1440, "height": 1050}, locale="zh-CN"
        )
        try:
            context.grant_permissions(["microphone", "camera"])
        except Exception:
            pass
        page = context.new_page()
        responses = []

        def on_response(resp):
            try:
                if resp.request.method == "POST" and "/course/api/v3/submit" in resp.url:
                    responses.append(resp)
            except Exception:
                pass

        page.on("response", on_response)
        try:
            response = page.goto(task_url, wait_until="domcontentloaded", timeout=timeout_ms)
            if response is not None and response.status >= 400:
                raise SafeError(f"旧版任务页返回 HTTP {response.status}；请确认已直连且登录态有效")
            page.wait_for_timeout(4000)
            if "login" in page.url.lower() or "sso" in page.url.lower():
                raise SafeError("登录态可能已失效（被跳转到登录页）；请先运行 login")
            dismiss_known_popups(page)

            if not submit:
                # 预览：读取当前第一页，调用模型显示答案，不写入。
                return _solve_current_page(page, client, task_url, write=False)

            results = []
            while True:
                # 每页提取题目并调用模型后，先选择/填写该页答案，再翻到下一页。
                result = _solve_current_page(page, client, task_url, write=True)
                results.append(result)
                current, total = _read_step(page)
                if current < total:
                    _advance_to_next_page(page, current, total)
                    page.wait_for_timeout(1400)
                    dismiss_known_popups(page)
                    continue
                break

            if results and all(r.get("kind") in ("video", "content") for r in results):
                if len(results) == 1:
                    return results[0]
                final = dict(results[-1])
                final["pages"] = [dict(r) for r in results]
                final["page_count"] = len(results)
                return final

            # 最终页点击“提交”，捕获提交接口响应。
            confirm_result = _submit_and_wait(page, responses, timeout_s=25)
            if len(results) == 1:
                final = results[0]
            else:
                # 复制后附带各页的作答摘要；避免 pages 引用 final 自身。
                final = dict(results[-1])
                final["pages"] = [dict(r) for r in results]
                final["page_count"] = len(results)
                final["model_answers"] = [
                    ",".join(r.get("model_answers") or []) for r in results
                ]
            final.update(confirm_result)
            final["mode"] = "live"
            final["submitted"] = True
            return final
        except Exception:
            _save_failure_snapshot(page, task_url)
            raise
        finally:
            try:
                # 保存浏览器在作答过程中拿到的新 cookies，减少会话过早失效。
                if "login" not in page.url.lower() and "sso" not in page.url.lower():
                    context.storage_state(path=str(state_path))
            except Exception:
                pass
            try:
                browser.close()
            except Exception:
                pass
