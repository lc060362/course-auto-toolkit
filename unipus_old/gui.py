"""轻量桌面工作台（tkinter）：任务列表、DeepSeek 预览/提交、日志、接口测试。

不是 AI 版 PySide6/QML 界面的逐像素复刻，但操作流程一致：
扫描课程 → 勾选任务 → DeepSeek 预览 → 确认提交 → 查看日志。
实际的联网/浏览器工作在后台子进程中执行，窗口不会卡死。
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
import tkinter.scrolledtext as scrolledtext

from .cli import (
    DEFAULT_CATALOG,
    DEFAULT_SOLVE_HISTORY,
    DEFAULT_STATE,
    ROOT,
    _build_task_page_url,
)
from .deepseek import load_deepseek_config
from .progress import load_cached_progress, load_required_ids


def _read_jsonl(path):
    records = []
    p = Path(path)
    if not p.exists():
        return records
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records


class WorkbenchApp:
    def __init__(self, root, *, auto_refresh=True):
        self.root = root
        self.root.title("旧版 U 校园 · DeepSeek 学习工作台")
        self.root.geometry("1320x860")
        self.root.minsize(1040, 700)
        self.selected_ids = {}
        self.all_rows = []
        self.leafs = {}
        self.required_ids = set()
        self.setting_vars = {}
        self.search_var = tk.StringVar()
        self.status_filter = tk.StringVar(value="全部")
        self.stop_requested = False
        self.current_proc = None
        self.pending_file = ROOT / "state" / "gui-queue.json"
        self.pending_ids = []
        self._run_pending_ids = None
        self.records = []
        self.catalog_data = None
        self.busy = False
        self._queue = queue.Queue()
        self.buttons = []
        self._build_style()
        self._build_ui()
        self._populate_settings()
        self.refresh_all()
        saved = self._read_pending()
        if saved:
            self.pending_ids = saved
            self._restore_pending_selection(saved)
        self._drain_queue()
        if auto_refresh:
            self.root.after(1000, self._refresh_timer)

    # ---------- UI ----------
    def _build_style(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        # GPT 参考 AI 版后建议的浅色卡片风格：浅灰页面 + 白色卡片 + #1677ff 主按钮。
        self.colors = {
            "bg": "#f3f5f8",
            "surface": "#ffffff",
            "card": "#ffffff",
            "field": "#ffffff",
            "border": "#e4e7ec",
            "border_hi": "#c7d0dd",
            "text": "#1d2939",
            "muted": "#667085",
            "accent": "#1677ff",
            "accent_hi": "#4096ff",
            "green": "#079455",
            "amber": "#b54708",
            "red": "#d92d20",
        }
        self.font_family = "Microsoft YaHei UI" if os.name == "nt" else "TkDefaultFont"
        c = self.colors
        style.configure(".", background=c["bg"], foreground=c["text"], font=(self.font_family, 10))
        style.configure("TFrame", background=c["surface"])
        style.configure("Card.TFrame", background=c["surface"], relief="flat")
        style.configure("Toolbar.TFrame", background="#f8fafc", relief="flat")
        style.configure("CardTitle.TLabel", background=c["surface"], foreground=c["muted"], font=(self.font_family, 9))
        style.configure("CardValue.TLabel", background=c["surface"], foreground=c["text"], font=(self.font_family, 16, "bold"))
        style.configure("CardHint.TLabel", background=c["surface"], foreground=c["muted"], font=(self.font_family, 9))
        style.configure("Header.TFrame", background=c["surface"])
        style.configure("HeaderLine.TFrame", background=c["border"])
        style.configure("TLabel", background=c["surface"], foreground=c["text"])
        style.configure(
            "HeaderSub.TLabel", background=c["surface"], foreground=c["muted"],
            font=(self.font_family, 9),
        )
        style.configure(
            "HeaderMeta.TLabel", background=c["surface"], foreground="#475467",
            font=(self.font_family, 10),
        )
        style.configure(
            "Title.TLabel", background=c["surface"], foreground="#101828",
            font=(self.font_family, 21, "bold"),
        )
        style.configure(
            "Sub.TLabel", background=c["surface"], foreground=c["muted"],
            font=(self.font_family, 9),
        )
        style.configure("TLabelframe", background=c["surface"], foreground=c["text"])
        style.configure("TLabelframe.Label", background=c["surface"], foreground=c["text"])
        style.configure(
            "TButton", background="#f2f4f7", foreground="#344054", bordercolor="#d0d5dd",
            lightcolor="#f2f4f7", darkcolor="#e4e7ec", borderwidth=1, padding=(13, 8),
            font=(self.font_family, 9, "bold"), relief="flat",
        )
        style.map(
            "TButton",
            background=[("pressed", "#e4e7ec"), ("active", "#e7ebf0"), ("disabled", "#f7f8fa")],
            foreground=[("disabled", "#98a2b3")],
            bordercolor=[("focus", c["accent"]), ("active", "#b8c2cf")],
        )
        style.configure(
            "Accent.TButton", background=c["accent"], foreground="#ffffff", bordercolor=c["accent"],
            lightcolor="#4f9bff", darkcolor="#0958d9", font=(self.font_family, 9, "bold"),
        )
        style.map(
            "Accent.TButton",
            background=[("pressed", "#0958d9"), ("active", "#4096ff"), ("disabled", "#b8d3ff")],
            foreground=[("disabled", "#ffffff")],
            bordercolor=[("pressed", "#0958d9"), ("active", "#4096ff"), ("disabled", "#b8d3ff")],
        )
        style.configure(
            "Danger.TButton", background="#fff1f0", foreground="#cf1322", bordercolor="#ffccc7",
            lightcolor="#fff1f0", darkcolor="#ffd6d3", font=(self.font_family, 9, "bold"),
        )
        style.map(
            "Danger.TButton",
            background=[("pressed", "#ffd6d3"), ("active", "#ffe4e1"), ("disabled", "#f7f7f8")],
            foreground=[("disabled", "#c7c9ce")],
            bordercolor=[("disabled", "#eceef1")],
        )
        style.configure(
            "TEntry", fieldbackground=c["field"], foreground=c["text"], insertcolor="#1570ef",
            bordercolor="#d0d5dd", lightcolor="#d0d5dd", darkcolor="#d0d5dd", padding=(8, 7),
        )
        style.map(
            "TEntry",
            fieldbackground=[("readonly", "#f9fafb")],
            bordercolor=[("focus", c["accent"])],
            lightcolor=[("focus", c["accent"])],
            darkcolor=[("focus", c["accent"])],
        )
        style.configure(
            "TCombobox", fieldbackground=c["field"], background="#ffffff", foreground=c["text"],
            arrowcolor="#475467", bordercolor="#d0d5dd", lightcolor="#d0d5dd",
            darkcolor="#d0d5dd", padding=(8, 6),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", c["field"])],
            foreground=[("readonly", c["text"])],
            selectbackground=[("readonly", c["field"])],
            selectforeground=[("readonly", c["text"])],
            bordercolor=[("focus", c["accent"])],
        )
        style.configure(
            "TCheckbutton", background=c["surface"], foreground="#475467",
            indicatorcolor="#ffffff", font=(self.font_family, 9),
        )
        style.map(
            "TCheckbutton",
            background=[("active", c["surface"])],
            indicatorcolor=[("selected", c["accent"]), ("active", "#b2d1ff")],
            foreground=[("active", c["text"])],
        )
        style.configure("TNotebook", background=c["bg"], borderwidth=0, tabmargins=(0, 4, 0, 0))
        style.configure(
            "TNotebook.Tab", background="#eef1f6", foreground="#475467",
            padding=(22, 10), font=(self.font_family, 10, "bold"), borderwidth=0,
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", c["surface"]), ("active", "#f8fafc")],
            foreground=[("selected", "#101828"), ("active", c["text"])],
            expand=[("selected", (0, 2, 0, 0))],
        )
        style.configure(
            "Treeview", rowheight=35, background=c["field"], fieldbackground=c["field"],
            foreground="#344054", borderwidth=0, font=(self.font_family, 10),
        )
        style.configure(
            "Treeview.Heading", background="#f9fafb", foreground="#475467",
            relief="flat", borderwidth=0, padding=(10, 9), font=(self.font_family, 9, "bold"),
        )
        style.map(
            "Treeview.Heading", background=[("active", "#eef2f7")], foreground=[("active", "#101828")]
        )
        style.map(
            "Treeview",
            background=[("selected", "#e6f0ff")], foreground=[("selected", "#101828")],
        )
        style.configure(
            "Vertical.TScrollbar", background="#d0d5dd", troughcolor="#f9fafb", arrowcolor="#475467",
            bordercolor="#f9fafb", lightcolor="#d0d5dd", darkcolor="#d0d5dd", borderwidth=0,
        )
        style.map("Vertical.TScrollbar", background=[("active", "#98a2b3")])
        self.root.option_add("*TCombobox*Listbox.background", "#ffffff")
        self.root.option_add("*TCombobox*Listbox.foreground", c["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#e6f0ff")
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#101828")
        self.root.option_add("*TCombobox*Listbox.font", f"{self.font_family} 10")
        self.root.configure(bg=c["bg"])

    def _enable_dark_titlebar(self):
        """Windows 10/11：让系统标题栏也使用深色，避免白色标题栏割裂。"""

        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes

            self.root.update_idletasks()
            user32 = ctypes.windll.user32
            dwmapi = ctypes.windll.dwmapi
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetParent.restype = wintypes.HWND
            dwmapi.DwmSetWindowAttribute.argtypes = [
                wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD
            ]
            dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            value = ctypes.c_int(1)
            for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10)
                try:
                    dwmapi.DwmSetWindowAttribute(
                        wintypes.HWND(hwnd), attr, ctypes.byref(value), ctypes.sizeof(value)
                    )
                except Exception:
                    pass
        except Exception:
            pass

    def _build_ui(self):
        c = self.colors
        top = ttk.Frame(self.root, style="Header.TFrame", padding=(18, 13, 18, 12))
        top.pack(fill="x")
        accent = tk.Frame(top, bg=c["accent"], width=4, height=48)
        accent.pack(side="left", padx=(0, 13), fill="y")
        accent.pack_propagate(False)
        title_box = ttk.Frame(top, style="Header.TFrame")
        title_box.pack(side="left", fill="y")
        self._button(top, "打开 AI 版 UnipusAI-Helper", self.on_ai_version).pack(side="right", padx=10)
        ttk.Label(title_box, text="旧版 U 校园  ×  DeepSeek 学习工作台", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            title_box,
            text="AI 作答  ·  批量提交  ·  断点续跑  ·  学习时长  ·  进度缓存",
            style="HeaderSub.TLabel",
        ).pack(anchor="w", pady=(2, 0))
        self.summary_label = ttk.Label(top, text="", style="HeaderMeta.TLabel")
        self.summary_label.pack(side="right", anchor="e")
        ttk.Frame(self.root, style="HeaderLine.TFrame", height=1).pack(fill="x")

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(7, 6))
        self.tab_tasks = ttk.Frame(self.notebook, padding=(14, 12))
        self.tab_log = ttk.Frame(self.notebook, padding=(14, 12))
        self.tab_settings = ttk.Frame(self.notebook, padding=(14, 12))
        self.notebook.add(self.tab_tasks, text="任务")
        self.notebook.add(self.tab_log, text="运行日志")
        self.notebook.add(self.tab_settings, text="配置与诊断")
        self._build_tasks_tab()
        self._build_log_tab()
        self._build_settings_tab()

        ttk.Frame(self.root, style="HeaderLine.TFrame", height=1).pack(fill="x", side="bottom")
        bottom = ttk.Frame(self.root, padding=(14, 5, 14, 8))
        bottom.pack(fill="x")
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(bottom, textvariable=self.status_var, style="Sub.TLabel").pack(side="left")
        ttk.Label(bottom, text="DeepSeek + 旧版 U 校园  ·  本地工作台", style="Sub.TLabel").pack(side="right")

    def _button(self, parent, text, command, style=None):
        kwargs = {"style": style} if style else {}
        b = ttk.Button(parent, text=text, command=command, **kwargs)
        self.buttons.append(b)
        return b

    def _build_tasks_tab(self):
        heading = ttk.Frame(self.tab_tasks, style="Card.TFrame", padding=(18, 14, 18, 12))
        heading.pack(fill="x", pady=(0, 10))
        heading_top = ttk.Frame(heading, style="Card.TFrame")
        heading_top.pack(fill="x")
        title_box = ttk.Frame(heading_top, style="Card.TFrame")
        title_box.pack(side="left", fill="x", expand=True)
        ttk.Label(title_box, text="课程任务", style="Title.TLabel", font=(self.font_family, 17, "bold")).pack(anchor="w")
        ttk.Label(title_box, text="扫描、筛选并安全地处理旧版课程任务", style="Sub.TLabel").pack(anchor="w", pady=(3, 0))
        self.show_browser = tk.BooleanVar(value=False)
        ttk.Checkbutton(heading_top, text="显示 Edge 窗口", variable=self.show_browser).pack(side="right", padx=(8, 0))
        self._button(heading_top, "刷新", self.refresh_all).pack(side="right")

        cards = ttk.Frame(self.tab_tasks, style="Card.TFrame", padding=(14, 10))
        cards.pack(fill="x", pady=(0, 10))
        for col in range(4):
            cards.columnconfigure(col, weight=1, uniform="summary")
        self.summary_values = {}
        for col, (key, title, value, hint) in enumerate((
            ("course", "当前课程", "未扫描", "扫描课程目录后显示"),
            ("tasks", "任务数量", "0", "当前目录中的任务"),
            ("progress", "必修进度", "—", "已通过 / 必修总数"),
            ("selected", "当前选择", "0 项", "可多选并批量处理"),
        )):
            card = ttk.Frame(cards, style="Card.TFrame", padding=(10, 3))
            card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 0))
            ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w")
            value_label = ttk.Label(card, text=value, style="CardValue.TLabel")
            value_label.pack(anchor="w", pady=(4, 1))
            ttk.Label(card, text=hint, style="CardHint.TLabel").pack(anchor="w")
            self.summary_values[key] = value_label

        actions = ttk.Frame(self.tab_tasks, style="Card.TFrame", padding=(12, 10))
        actions.pack(fill="x", pady=(0, 8))
        self._button(actions, "扫描课程目录", self.on_scan).pack(side="left", padx=3)
        self._button(actions, "预览答案", self.on_preview, style="Accent.TButton").pack(side="left", padx=3)
        self._button(actions, "确认提交", self.on_submit).pack(side="left", padx=3)
        self._button(actions, "学习时长", self.on_study).pack(side="left", padx=3)
        self.stop_button = ttk.Button(actions, text="停止", command=self.on_stop, state="disabled", style="Danger.TButton")
        self.stop_button.pack(side="left", padx=3)
        ttk.Label(actions, text="预览不会提交，提交操作会再次确认", style="Sub.TLabel").pack(side="right", padx=5)

        filters = ttk.Frame(self.tab_tasks, style="Toolbar.TFrame", padding=(10, 9))
        filters.pack(fill="x", pady=(0, 8))
        ttk.Label(filters, text="搜索", style="Sub.TLabel").pack(side="left", padx=(2, 5))
        search_entry = ttk.Entry(filters, textvariable=self.search_var, width=26)
        search_entry.pack(side="left", padx=(0, 12))
        search_entry.bind("<KeyRelease>", lambda _e: self._apply_filter())
        ttk.Label(filters, text="显示", style="Sub.TLabel").pack(side="left", padx=(0, 5))
        filter_box = ttk.Combobox(
            filters, textvariable=self.status_filter, state="readonly", width=15,
            values=("全部", "未完成必修", "已完成", "未处理", "已预览", "已提交·待确认"),
        )
        filter_box.pack(side="left", padx=(0, 12))
        filter_box.bind("<<ComboboxSelected>>", lambda _e: self._apply_filter())
        ttk.Separator(filters, orient="vertical").pack(side="left", fill="y", padx=3)
        self._button(filters, "选择未完成必修", self.on_select_required_remaining).pack(side="left", padx=3)
        self._button(filters, "全选当前结果", self.on_select_all_visible).pack(side="left", padx=3)
        self._button(filters, "清空选择", self.on_clear_selection).pack(side="left", padx=3)

        table_card = ttk.Frame(self.tab_tasks, style="Card.TFrame", padding=(8, 8, 8, 6))
        table_card.pack(fill="both", expand=True)
        table_heading = ttk.Frame(table_card, style="Card.TFrame")
        table_heading.pack(fill="x", padx=7, pady=(2, 8))
        ttk.Label(table_heading, text="任务列表", font=(self.font_family, 11, "bold")).pack(side="left")
        self.tasks_info = ttk.Label(table_heading, text="扫描课程后，任务会显示在这里。", style="Sub.TLabel")
        self.tasks_info.pack(side="right")

        wrap = ttk.Frame(table_card, style="Card.TFrame")
        wrap.pack(fill="both", expand=True)
        columns = ("idx", "id", "req", "base", "title", "status")
        self.tree = ttk.Treeview(wrap, columns=columns, show="headings", selectmode="extended")
        widths = {"idx": 48, "id": 94, "req": 58, "base": 170, "title": 560, "status": 145}
        titles = {"idx": "序号", "id": "任务 ID", "req": "类型", "base": "题型", "title": "层级 / 标题", "status": "当前状态"}
        for c in columns:
            self.tree.heading(c, text=titles[c])
            self.tree.column(c, width=widths[c], anchor="w", stretch=(c == "title"))
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.tag_configure("done", foreground=self.colors["green"], background="#f2fbf6")
        self.tree.tag_configure("preview", foreground=self.colors["amber"], background="#fffaf0")
        self.tree.tag_configure("warn", foreground=self.colors["amber"], background="#fffaf0")
        self.tree.tag_configure("todo", foreground="#344054", background="#ffffff")
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda _e: self.on_preview())
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Control-a>", lambda _e: (self.on_select_all_visible(), "break")[1])

    def _build_log_tab(self):
        bar = ttk.Frame(self.tab_log)
        bar.pack(fill="x", pady=(0, 6))
        self._button(bar, "清空日志", self.clear_log).pack(side="left")
        self._button(bar, "导出日志", self.on_export_log).pack(side="left", padx=(6, 0))
        ttk.Label(bar, text="子进程输出实时显示；完整脱敏记录在 state/solve-history.jsonl", style="Sub.TLabel").pack(side="left", padx=10)
        self.log_text = scrolledtext.ScrolledText(
            self.tab_log, wrap="word", bg="#fbfcfe", fg="#344054", insertbackground="#101828",
            selectbackground="#cfe3ff", selectforeground="#101828", font=("Consolas", 10),
            relief="flat", bd=0, highlightthickness=1, highlightbackground="#d0d5dd", highlightcolor="#1677ff",
        )
        self.log_text.pack(fill="both", expand=True)

    def _build_settings_tab(self):
        ttk.Label(
            self.tab_settings,
            text="设置（保存到 config.json；密码与 API Key 仅本地保存）",
            style="Sub.TLabel",
        ).pack(anchor="w", pady=(0, 8))
        form = ttk.Frame(self.tab_settings)
        form.pack(fill="x")
        specs = [
            ("username", "U校园账号", False),
            ("password", "U校园密码", True),
            ("base_url", "DeepSeek 接口地址", False),
            ("api_key", "DeepSeek API Key", True),
            ("model", "模型名称", False),
            ("temperature", "温度 (0–2)", False),
            ("max_tokens", "最大 tokens", False),
            ("video_playback_rate", "视频倍速 (0.25–4)", False),
        ]
        for i, (key, label, secret) in enumerate(specs):
            self.setting_vars[key] = tk.StringVar()
            ttk.Label(form, text=label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 10))
            entry = ttk.Entry(form, textvariable=self.setting_vars[key], width=68, show="*" if secret else "")
            entry.grid(row=i, column=1, sticky="we", pady=3)
        form.columnconfigure(1, weight=1)
        self._button(form, "保存配置", self.on_save_settings, style="Accent.TButton").grid(row=len(specs), column=0, sticky="w", pady=(10, 4))
        self.config_label = ttk.Label(self.tab_settings, text="", justify="left", wraplength=1000)
        self.config_label.pack(anchor="w", pady=(10, 8))
        bar = ttk.Frame(self.tab_settings)
        bar.pack(fill="x")
        self._button(bar, "测试 DeepSeek 接口", self.on_test_deepseek).pack(side="left", padx=2)
        self._button(bar, "自动登录旧版 U 校园", self.on_login).pack(side="left", padx=2)
        self._button(bar, "手动登录（验证码）", self.on_login_manual).pack(side="left", padx=2)
        self._button(bar, "检查会话状态", self.on_status).pack(side="left", padx=2)
        self._button(bar, "刷新课程完成度", self.on_refresh_progress).pack(side="left", padx=2)
        ttk.Label(
            self.tab_settings,
            text="\n说明：DeepSeek API 为普通对话模型，不带实时联网搜索。\n"
                 "U 校园请求强制直连；DeepSeek 走系统代理。\n"
                 "默认“预览”只调用模型并显示答案，不点击、不提交。\n"
                 "“提交选中”会先弹出确认框，确认后才调用 --yes。\n"
                 "支持 Ctrl/Shift 多选；运行中可点“停止处理”，未完成任务保留在 state/gui-queue.json 作为断点队列。",
            style="Sub.TLabel", justify="left"
        ).pack(anchor="w", pady=10)

    def _read_raw_config(self):
        try:
            data = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _populate_settings(self):
        data = self._read_raw_config()
        defaults = {"temperature": "0.0", "max_tokens": "4096", "video_playback_rate": "2"}
        for key, var in self.setting_vars.items():
            value = data.get(key, defaults.get(key, ""))
            var.set("" if value is None else str(value))

    def on_save_settings(self):
        data = self._read_raw_config()
        values = {k: v.get().strip() for k, v in self.setting_vars.items()}
        if not values.get("base_url") or not values.get("model") or not values.get("api_key"):
            messagebox.showwarning("配置不完整", "接口地址、API Key、模型名称不能为空。")
            return
        try:
            temperature = float(values.get("temperature") or 0.0)
            max_tokens = int(values.get("max_tokens") or 4096)
            rate = float(values.get("video_playback_rate") or 2)
            if not 0 <= temperature <= 2:
                raise ValueError("temperature")
            if max_tokens <= 0:
                raise ValueError("max_tokens")
            if not 0.25 <= rate <= 4:
                raise ValueError("video_playback_rate")
        except ValueError:
            messagebox.showwarning("参数不合法", "温度需 0–2，最大 tokens 需为正整数，视频倍速需 0.25–4。")
            return
        data.update(
            {
                "username": values.get("username") or "",
                "password": values.get("password") or "",
                "base_url": values["base_url"],
                "api_key": values["api_key"],
                "model": values["model"],
                "temperature": temperature,
                "max_tokens": max_tokens,
                "video_playback_rate": rate,
            }
        )
        (ROOT / "config.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        self._append_log("配置已保存到 config.json（未记录任何密钥值）。")
        self.refresh_all()
        self._populate_settings()
        messagebox.showinfo("已保存", "配置已保存；新任务会使用新配置。")

    # ---------- data ----------
    def refresh_all(self):
        self.records = _read_jsonl(DEFAULT_SOLVE_HISTORY)
        self.leafs = load_cached_progress()
        self.required_ids = load_required_ids()
        try:
            self.config = load_deepseek_config(ROOT / "config.json")
            model = self.config.get("model", "?")
        except Exception:
            self.config = None
            model = "未配置"
        logged_in = Path(DEFAULT_STATE).exists()
        self.summary_label.configure(text=f"登录态：{'已保存' if logged_in else '未登录'}    DeepSeek：{model}")
        if self.config:
            self.config_label.configure(
                text=f"配置文件：{ROOT / 'config.json'}\n模型：{model}\n接口地址：{self.config.get('base_url')}\n"
                     f"API Key：已配置（隐藏）\n登录态文件：{DEFAULT_STATE}\n"
                     f"进度缓存：state/progress_leafs.json（{len(self.leafs)} 个叶子）"
            )
        else:
            self.config_label.configure(text="未找到有效的 config.json，请参考 config.example.json 配置。")
        self._load_tasks()
        self._append_log_from_history()

    def _load_tasks(self):
        previous = set(self._selected_task_ids())
        self.tree.delete(*self.tree.get_children())
        self.selected_ids.clear()
        self.all_rows = []
        self.catalog_data = None
        if not Path(DEFAULT_CATALOG).exists():
            self.tasks_info.configure(text="还没有课程任务。点击“扫描课程目录”，输入旧版 U 校园 courseCatalog URL。")
            return
        try:
            data = json.loads(Path(DEFAULT_CATALOG).read_text(encoding="utf-8"))
        except Exception:
            self.tasks_info.configure(text="catalog.json 损坏，请重新扫描课程目录。")
            return
        self.catalog_data = data
        by_url = {}
        for rec in self.records:
            url = rec.get("task_url")
            if not url:
                continue
            st = by_url.setdefault(url, "未处理")
            if rec.get("submitted") is True and rec.get("all_right") is True:
                st = "✓ 已完成"
            elif rec.get("submitted") is True and st != "✓ 已完成":
                st = "已提交·待确认"
            elif st == "未处理" and rec.get("mode") == "dry-run":
                st = "已预览"
            by_url[url] = st
        tasks = data.get("tasks", [])
        for i, task in enumerate(tasks, 1):
            try:
                url = _build_task_page_url(data, task)
            except Exception:
                url = ""
            tid = str(task.get("url"))
            leaf = self.leafs.get(tid) or {}
            passed = bool((leaf.get("state") or {}).get("pass"))
            rec_status = by_url.get(url, "未处理")
            if passed:
                status, done = "✓ 已完成", True
            elif rec_status == "✓ 已完成":
                status, done = rec_status, True
            else:
                status, done = rec_status, False
            iid = f"row{i}"
            self.selected_ids[iid] = tid
            title = " / ".join(task.get("path") or [])[-110:]
            required = tid in self.required_ids
            row = {
                "iid": iid,
                "index": i,
                "task_id": tid,
                "base": task.get("base") or "-",
                "title": title,
                "required": required,
                "done": done,
                "status": status,
                "search": " ".join(
                    [tid, task.get("base") or "", title, status, "必修" if required else ""]
                ).lower(),
            }
            self.all_rows.append(row)
        self._apply_filter(preserve=previous)

    def _row_matches(self, row):
        query = self.search_var.get().strip().lower()
        if query and query not in row["search"]:
            return False
        flt = self.status_filter.get()
        if flt == "全部":
            return True
        if flt == "未完成必修":
            return row["required"] and not row["done"]
        if flt == "已完成":
            return row["done"]
        if flt == "未处理":
            return row["status"] == "未处理"
        if flt == "已预览":
            return row["status"] == "已预览"
        if flt == "已提交·待确认":
            return row["status"] == "已提交·待确认"
        return True

    def _apply_filter(self, preserve=None):
        if preserve is None:
            preserve = set(self._selected_task_ids())
        self.tree.delete(*self.tree.get_children())
        visible_rows = [r for r in self.all_rows if self._row_matches(r)]
        for row in visible_rows:
            if row["done"]:
                tags = ("done",)
            elif row["status"] in ("已预览", "已提交·待确认"):
                tags = ("preview",)
            else:
                tags = ("todo",)
            self.tree.insert(
                "", "end", iid=row["iid"],
                values=(
                    row["index"], row["task_id"], "必修" if row["required"] else "",
                    row["base"], row["title"], row["status"],
                ),
                tags=tags,
            )
        for row in visible_rows:
            if row["task_id"] in preserve:
                self.tree.selection_add(row["iid"])
        self._update_tasks_info(len(visible_rows))

    def _update_tasks_info(self, visible=None):
        visible = len(self.tree.get_children()) if visible is None else visible
        req_total = len(self.required_ids)
        req_passed = sum(
            1 for tid in self.required_ids
            if (self.leafs.get(tid, {}).get("state") or {}).get("pass")
        )
        selected = len(self.tree.selection())
        if hasattr(self, "summary_values"):
            course = (self.catalog_data or {}).get("course_name") or "未扫描"
            if len(course) > 22:
                course = course[:21] + "…"
            self.summary_values["course"].configure(text=course)
            self.summary_values["tasks"].configure(text=str(len(self.all_rows)))
            self.summary_values["progress"].configure(
                text=f"{req_passed} / {req_total}" if req_total else "—"
            )
            self.summary_values["selected"].configure(text=f"{selected} 项")
        self.tasks_info.configure(
            text=f"显示 {visible} / {len(self.all_rows)}    ·    必修 {req_passed}/{req_total} 已通过    ·    已选 {selected}"
        )

    def on_select_all_visible(self):
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children)
        self._on_select()

    def on_clear_selection(self):
        sel = self.tree.selection()
        if sel:
            self.tree.selection_remove(*sel)
        self._on_select()

    def on_select_required_remaining(self):
        remaining = [r for r in self.all_rows if r["required"] and not r["done"]]
        if not remaining:
            messagebox.showinfo("没有待完成必修", "当前缓存的必修任务都已通过。若刚提交过，请点“刷新课程完成度”。")
            return
        ids = {r["task_id"] for r in remaining}
        self.search_var.set("")
        self.status_filter.set("未完成必修")
        self._apply_filter(preserve=ids)
        self._on_select()

    def _append_log_from_history(self):
        # 只把最近 5 条摘要放在日志区顶部；不重复刷屏。
        recs = self.records[-5:]
        if recs and not self.log_text.get("1.0", "end").strip():
            self.log_text.insert("end", "最近作答记录：\n")
            for rec in recs:
                status = "已提交✓" if rec.get("all_right") else ("dry-run" if not rec.get("submitted") else "已提交?")
                self.log_text.insert("end", f"{rec.get('time','')}  {rec.get('task_id') or 'url'}  {status}  答案={rec.get('model_answers')}\n")
            self.log_text.insert("end", "\n")
            self.log_text.see("end")

    def _on_select(self, _event=None):
        sel = self.tree.selection()
        self.status_var.set(f"已选 {len(sel)} 个任务")
        self._update_tasks_info()

    # ---------- actions ----------
    def _selected_task_ids(self):
        ids = []
        for iid in self.tree.selection():
            tid = self.selected_ids.get(iid)
            if tid and tid not in ids:
                ids.append(tid)
        return ids

    def _append_log(self, text):
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")

    def clear_log(self):
        self.log_text.delete("1.0", "end")

    def on_export_log(self):
        text = self.log_text.get("1.0", "end").strip()
        if not text:
            messagebox.showinfo("没有日志", "当前日志区为空。")
            return
        try:
            out_dir = ROOT / "state" / "exports"
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"workbench-log-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt"
            path.write_text(text + "\n", encoding="utf-8")
            self._append_log(f"日志已导出：{path}")
            messagebox.showinfo("已导出日志", str(path))
        except OSError as exc:
            messagebox.showwarning("导出失败", str(exc))

    def _set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        for b in self.buttons:
            try:
                b.configure(state=state)
            except Exception:
                pass
        try:
            self.stop_button.configure(state="normal" if busy else "disabled")
        except Exception:
            pass

    def _write_pending(self, ids):
        try:
            self.pending_file.parent.mkdir(parents=True, exist_ok=True)
            self.pending_file.write_text(
                json.dumps({"ids": list(ids), "time": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _read_pending(self):
        try:
            data = json.loads(self.pending_file.read_text(encoding="utf-8"))
            return [str(x) for x in (data.get("ids") or [])]
        except (OSError, ValueError, AttributeError):
            return []

    def _clear_pending(self):
        try:
            self.pending_file.unlink(missing_ok=True)
        except OSError:
            pass

    def _run_cli(self, args, on_done=None, pending_ids=None):
        if self.busy:
            messagebox.showinfo("正在运行", "已有任务在运行，请等它完成。")
            return
        self.stop_requested = False
        self._run_pending_ids = list(pending_ids) if pending_ids is not None else None
        if pending_ids is not None:
            self.pending_ids = list(pending_ids)
            self._write_pending(self.pending_ids)
        self.notebook.select(self.tab_log)
        self._append_log("\n$ " + "unipus_old " + " ".join(args))
        self._set_busy(True)
        self.status_var.set("运行中...")
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        cmd = [sys.executable, "-m", "unipus_old"] + list(args)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

        def worker():
            proc = None
            try:
                proc = subprocess.Popen(
                    cmd, cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", creationflags=creationflags,
                )
                self.current_proc = proc
                assert proc.stdout is not None
                for line in iter(proc.stdout.readline, ""):
                    self._queue.put(("line", line.rstrip("\n")))
                rc = proc.wait()
            except Exception as exc:
                self._queue.put(("line", f"[GUI] 子进程异常：{exc}"))
                rc = -1
            self._queue.put(("done", rc, on_done))

        threading.Thread(target=worker, daemon=True).start()

    def _drain_queue(self):
        try:
            while True:
                item = self._queue.get_nowait()
                if item[0] == "line":
                    self._append_log(item[1])
                elif item[0] == "done":
                    _, rc, callback = item
                    self.current_proc = None
                    self._set_busy(False)
                    if self.stop_requested:
                        self.status_var.set("已停止；未完成任务保留为断点队列")
                        self._append_log("[GUI] 已停止当前子进程；保留未完成任务作为断点队列。")
                        self.refresh_all()
                        self._restore_pending_selection()
                        self.stop_requested = False
                        continue
                    self.status_var.set(f"完成（退出码 {rc}）")
                    self.refresh_all()
                    if self._run_pending_ids is not None:
                        self._remove_completed_from_selection()
                    if callback:
                        try:
                            callback(rc)
                        except Exception as exc:
                            self._append_log(f"[GUI] 回调异常：{exc}")
                    self._run_pending_ids = None
        except queue.Empty:
            pass
        self.root.after(120, self._drain_queue)

    def _remove_completed_from_selection(self):
        by_id = {r["task_id"]: r for r in self.all_rows}
        for iid in list(self.tree.selection()):
            row = by_id.get(self.selected_ids.get(iid, ""))
            if row and row["done"]:
                self.tree.selection_remove(iid)
        remaining = self._selected_task_ids()
        self.pending_ids = remaining
        if remaining:
            self._write_pending(remaining)
        else:
            self._clear_pending()
        self._on_select()

    def _restore_pending_selection(self, ids=None):
        ids = list(self.pending_ids if ids is None else ids)
        if not ids:
            return
        by_id = {r["task_id"]: r for r in self.all_rows}
        remaining = [tid for tid in ids if tid in by_id and not by_id[tid]["done"]]
        self.search_var.set("")
        self.status_filter.set("全部")
        self._apply_filter(preserve=set(remaining))
        self.pending_ids = remaining
        if remaining:
            self._write_pending(remaining)
        else:
            self._clear_pending()
        self._on_select()
        if remaining:
            self.status_var.set(f"断点队列已恢复：{len(remaining)} 个待处理任务")

    def on_ai_version(self):
        from .unified import launch_ai_helper
        launch_ai_helper(ROOT / "config.json")

    def on_stop(self):
        if not self.busy or self.current_proc is None:
            return
        self.stop_requested = True
        proc = self.current_proc
        self._append_log("[GUI] 用户请求停止，正在终止当前任务子进程...")
        self.status_var.set("正在停止...")
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            else:
                proc.terminate()
        except Exception as exc:
            self._append_log(f"[GUI] 停止失败：{exc}")

    def _refresh_timer(self):
        # 定时刷新历史状态标记，不影响当前选择时不重载列表；只更新状态列。
        try:
            records = _read_jsonl(DEFAULT_SOLVE_HISTORY)
            if not self.busy and len(records) != len(self.records):
                self.refresh_all()
        except Exception:
            pass
        self.root.after(2000, self._refresh_timer)

    def on_scan(self):
        current = ""
        if self.catalog_data:
            current = self.catalog_data.get("catalog_url") or ""
        url = simpledialog.askstring(
            "扫描旧版 U 校园课程目录",
            "请粘贴旧版 U 校园课程目录(courseCatalog) URL：",
            initialvalue=current, parent=self.root,
        )
        if not url:
            return
        url = url.strip()
        if "courseCatalog" not in url:
            messagebox.showwarning("URL 不对", "需要旧版 courseCatalog 页面地址。")
            return
        self._run_cli(["scan", url, "--all"], on_done=lambda rc: self._scan_done(rc))

    def _scan_done(self, rc):
        if rc == 0:
            messagebox.showinfo("扫描完成", "课程目录已刷新，任务列表已更新。")
        else:
            messagebox.showwarning("扫描失败", "详情见“运行日志”标签页。")

    def on_preview(self):
        ids = self._selected_task_ids()
        if not ids:
            messagebox.showinfo("请选择任务", "请先在任务列表选择一个或多个任务（Ctrl/Shift 多选）。")
            return
        if not messagebox.askyesno(
            "DeepSeek 预览",
            f"将对 {len(ids)} 个任务调用 DeepSeek 生成答案（消耗少量模型额度），\n"
            "但不会填写选项、不会提交。继续吗？",
        ):
            return
        args = ["solve", "--task", *ids] + ([] if self.show_browser.get() else ["--headless"])
        self._run_cli(args, on_done=lambda rc: None, pending_ids=ids)

    def on_submit(self):
        ids = self._selected_task_ids()
        if not ids:
            messagebox.showinfo("请选择任务", "请先在任务列表选择一个或多个任务（Ctrl/Shift 多选）。")
            return
        if not messagebox.askyesno(
            "确认提交",
            f"将对选中的 {len(ids)} 个任务调用 DeepSeek，并自动选中答案、点击提交！\n"
            "这会改变你在旧版 U 校园里的作答记录。\n"
            "已经全部正确的任务会自动跳过。\n\n确定继续吗？",
            default=messagebox.NO,
        ):
            return
        args = ["solve", "--task", *ids, "--yes"] + ([] if self.show_browser.get() else ["--headless"])
        self._run_cli(args, on_done=lambda rc: None, pending_ids=ids)

    def on_study(self):
        ids = self._selected_task_ids()
        if not ids:
            messagebox.showinfo("请选择任务", "请先选择要挂机学习的任务（Ctrl/Shift 多选）。")
            return
        minutes = simpledialog.askfloat(
            "学习时长模式",
            "本次总学习时长（分钟）：",
            initialvalue=30, minvalue=0.1, maxvalue=600, parent=self.root,
        )
        if not minutes:
            return
        args = ["study", "--task", *ids, "--minutes", str(minutes)]
        if not self.show_browser.get():
            args.append("--headless")
        self._run_cli(args, on_done=None, pending_ids=ids)

    def on_test_deepseek(self):
        self._run_cli(["doctor", "--deepseek"], on_done=None)

    def on_login(self):
        raw = self._read_raw_config()
        if not (raw.get("username") and raw.get("password")):
            messagebox.showinfo("没有账号配置", "config.json 里没有 username/password，请使用“手动登录（验证码）”。")
            return
        self._run_cli(["login", "--auto"], on_done=lambda rc: self._login_done(rc, True))

    def on_login_manual(self):
        self._run_cli(["login"], on_done=lambda rc: self._login_done(rc, False))

    def _login_done(self, rc, auto):
        if rc == 0:
            messagebox.showinfo("登录成功", "登录态已保存，已通过 getToken 校验。")
        elif auto:
            messagebox.showwarning("自动登录未完成", "可能遇到验证码或页面变化；请用“手动登录（验证码）”重试。")

    def on_status(self):
        self._run_cli(["status"], on_done=None)

    def on_refresh_progress(self):
        self._run_cli(["progress", "--refresh"], on_done=None)


def run_workbench():
    root = tk.Tk()
    WorkbenchApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    run_workbench()
