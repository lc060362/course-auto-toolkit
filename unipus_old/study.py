"""旧版 U 校园“学习时长”模式：按任务打开页面、静音播放媒体并自然停留。"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from .core import SafeError


def _fmt(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"


def _media_state(page):
    """返回当前页面的媒体信息；没有音频/视频时返回 None。"""

    video = page.locator("video")
    try:
        if video.count():
            v = video.first
            info = v.evaluate(
                "(v) => ({dur: Number(v.duration || 0), ct: Number(v.currentTime || 0), paused: Boolean(v.paused), ended: Boolean(v.ended), muted: Boolean(v.muted)})"
            )
            info["kind"] = "video"
            return info
    except Exception:
        pass
    audio = page.locator("audio")
    try:
        if audio.count():
            a = audio.first
            info = a.evaluate(
                "(a) => ({dur: Number(a.duration || 0), ct: Number(a.currentTime || 0), paused: Boolean(a.paused), ended: Boolean(a.ended), muted: Boolean(a.muted)})"
            )
            info["kind"] = "audio"
            return info
    except Exception:
        pass
    return None


def _play_media(page, kind):
    selector = "video" if kind == "video" else "audio"
    page.locator(selector).first.evaluate(
        "(m) => { m.muted = true; const p = m.play(); if (p && p.catch) p.catch(() => {}); }"
    )


def _relogin_and_reload(context, page, url, state_path):
    """学习时长较长时 cookie 容易过期；调用本工具自动登录后把新 cookies 注入当前页。"""

    root = Path(__file__).resolve().parent.parent
    print("  登录态失效，自动重新登录续期...")
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unipus_old", "login", "--auto", "--headless"],
            cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=100,
        )
    except Exception as exc:
        raise SafeError(f"自动续期登录失败：{type(exc).__name__}") from exc
    if proc.returncode != 0:
        raise SafeError("自动续期登录失败；请手动运行 login")
    try:
        data = json.loads(Path(state_path).read_text(encoding="utf-8"))
        cookies = data.get("cookies") or []
        if cookies:
            context.add_cookies(cookies)
    except (OSError, ValueError) as exc:
        raise SafeError("自动续期后读取登录态失败") from exc
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(3000)
    if "login" in page.url.lower() or "sso" in page.url.lower():
        raise SafeError("自动续期后仍被跳转到登录页")
    print("  登录态已自动续期。")
    return True


def run_study(task_urls, minutes, state_path, headless=True):
    """在给定任务页上挂机学习 minutes 分钟（静音播放媒体；不提交答案）。"""

    from playwright.sync_api import sync_playwright

    task_urls = [u for u in task_urls if u]
    if not task_urls:
        raise SafeError("没有学习时长任务；请提供 --task 或 --url")
    try:
        total = float(minutes) * 60
        if total <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise SafeError("--minutes 必须是正数（可小数）")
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
        page = context.new_page()
        started = time.time()
        deadline = started + total
        n = len(task_urls)
        print(f"学习时长模式：共 {_fmt(total)}，{n} 个任务；静音播放媒体并自然停留，不提交答案。")
        try:
            for i, url in enumerate(task_urls, 1):
                if time.time() >= deadline:
                    break
                remaining_total = deadline - time.time()
                tasks_left = n - i + 1
                allocation = remaining_total / max(1, tasks_left)
                seg_end = time.time() + allocation
                print(f"\n[{i}/{n}] {url[-110:]}")
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(3000)
                    if "login" in page.url.lower() or "sso" in page.url.lower():
                        _relogin_and_reload(context, page, url, state_path)
                    try:
                        from .ai_runner import dismiss_known_popups

                        dismiss_known_popups(page)
                    except Exception:
                        pass
                    page.mouse.move(3, 3)
                    media = _media_state(page)
                    if media:
                        print(
                            f"  媒体：{media['kind']}，时长 {_fmt(media.get('dur') or 0)}；"
                            f"本段停留约 {_fmt(allocation)}，静音播放。"
                        )
                        _play_media(page, media["kind"])
                    else:
                        print(f"  未发现可播放媒体，在本页停留约 {_fmt(allocation)}。")
                    last_report = 0
                    last_scroll = 0
                    while time.time() < seg_end:
                        page.wait_for_timeout(1000)
                        elapsed = time.time() - started
                        if elapsed - last_report >= 30:
                            print(f"  已学习 {_fmt(elapsed)} / {_fmt(total)}")
                            last_report = elapsed
                        if time.time() - last_scroll >= 25:
                            try:
                                page.mouse.wheel(0, 500)
                                page.mouse.wheel(0, -500)
                            except Exception:
                                pass
                            last_scroll = time.time()
                        if media:
                            st = _media_state(page)
                            if st and st.get("ended"):
                                # 媒体播完后仍停留在本页直到本段时长结束，模拟学习挂机。
                                page.wait_for_timeout(1000)
                except SafeError:
                    raise
                except Exception as exc:
                    print(f"  页面异常，跳过本任务：{type(exc).__name__}")
                print(f"  已学习 {_fmt(time.time() - started)} / {_fmt(total)}")
                try:
                    if "login" not in page.url.lower() and "sso" not in page.url.lower():
                        context.storage_state(path=str(state_path))
                except Exception:
                    pass
            print(f"\n学习时长模式结束：共停留 {_fmt(time.time() - started)}。")
            return 0
        except KeyboardInterrupt:
            print(f"\n学习时长模式已手动中断：已停留 {_fmt(time.time() - started)}。")
            return 130
        finally:
            try:
                context.storage_state(path=str(state_path))
            except Exception:
                pass
            try:
                browser.close()
            except Exception:
                pass
