"""Tkinter desktop GUI for the dy chat-favorites emoji exporter."""

from __future__ import annotations

from pathlib import Path
import json
import os
import queue
import sys
import threading
import time
import traceback
from typing import Any
import webbrowser

import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

from .converter import COMPRESSION_CUSTOM, COMPRESSION_QUALITY, COMPRESSION_SIZE
from .paths import default_data_dir, default_output_dir, open_in_file_manager, resource_path
from .pipeline import (
    APP_NAME,
    APP_VERSION,
    ExportConfig,
    SelectionGate,
    format_size,
    worker_main,
)
from .updater import UpdateInfo, check_for_update


COLORS = {
    "bg": "#f4f0ea",
    "header": "#101828",
    "card": "#ffffff",
    "border": "#e6e0d8",
    "text": "#172033",
    "muted": "#667085",
    "accent": "#ff3b5c",
    "accent_hover": "#e92f50",
    "accent_light": "#fff0f3",
    "success": "#138a5b",
    "success_light": "#eaf8f1",
    "warn": "#b54708",
    "error": "#c02626",
    "chip": "#eef1f5",
    "log_bg": "#0f172a",
    "log_fg": "#d9e2f2",
}

# label, bytes. Exact binary multiples so displayed "4.50 MB" matches the cap.
SIZE_OPTIONS: list[tuple[str, int]] = [
    ("上限 1 MB", 1 * 1024 * 1024),
    ("上限 2 MB", 2 * 1024 * 1024),
    ("上限 4.5 MB", int(4.5 * 1024 * 1024)),
    ("上限 8 MB（推荐）", 8 * 1024 * 1024),
]
LEGACY_SIZE_LABELS = {
    "约 1 MB": "上限 1 MB",
    "约 2 MB": "上限 2 MB",
    "约 4.5 MB（推荐）": "上限 4.5 MB",
    "约 8 MB（更清晰）": "上限 8 MB（推荐）",
}
DEFAULT_SIZE_LABEL = SIZE_OPTIONS[-1][0]
SELECTION_PAGE_SIZE = 24

# label, internal strategy key, short explanation for the settings row
COMPRESSION_OPTIONS: list[tuple[str, str, str]] = [
    ("画质优先（推荐）", COMPRESSION_QUALITY, "保留原尺寸、帧和颜色；超限时只缩小画面。"),
    ("体积优先", COMPRESSION_SIZE, "超限时可缩小、抽帧、降色；GIF 从 240px 起。"),
    ("自定义", COMPRESSION_CUSTOM, "按下方勾选执行；仅超过上限时生效。"),
]


class ExporterApp:
    def __init__(
        self,
        root: tk.Tk,
        *,
        data_dir: Path | None = None,
        auto_check_updates: bool = True,
    ) -> None:
        self.root = root
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.data_dir / "settings.json"
        self._window_icon: tk.PhotoImage | None = None
        self._auto_update_enabled = bool(auto_check_updates)
        self.update_info: UpdateInfo | None = None
        self.update_checking = False

        self.ui_font = self._pick_font((
            "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Hiragino Sans GB",
            "Segoe UI", "Helvetica Neue", "Arial",
        ))
        self._setup_window()
        self._load_settings()
        self._build_styles()
        self._build_header()
        self._build_body()

        self.message_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self.worker_thread: threading.Thread | None = None
        self.cancel_event: threading.Event | None = None
        self.running = False
        self.last_session_dir: Path | None = None
        self._current_step = -1
        self._closing = False
        self._progress_total = 0
        self._progress_current = 0
        self._indeterminate = False
        self.selection_gate: SelectionGate | None = None
        self.selection_dialog: tk.Toplevel | None = None
        self._selection_items: list[dict[str, Any]] = []
        self._selection_by_key: dict[str, dict[str, Any]] = {}
        self._selection_checked: set[str] = set()
        self._selection_page = 0
        self._selection_photos: dict[str, tk.PhotoImage] = {}
        self._selection_pic_labels: dict[str, tk.Label] = {}
        self._selection_hint_labels: dict[str, tk.Label] = {}
        self._selection_grid: tk.Frame | None = None
        self._selection_canvas: tk.Canvas | None = None
        self._selection_window_id: int | None = None
        self._selection_search_var: tk.StringVar | None = None
        self._selection_kind_var: tk.StringVar | None = None
        self._selection_page_var: tk.StringVar | None = None
        self._selection_loading_var: tk.StringVar | None = None
        self._selection_prev_btn: tk.Button | None = None
        self._selection_next_btn: tk.Button | None = None
        self._selection_vars: list[tk.BooleanVar] = []
        self._selection_keys: list[str] = []
        self._selection_cards: list[tk.Frame] = []
        self._selection_count_var: tk.StringVar | None = None
        self._selection_confirm_btn: tk.Button | None = None
        self._selection_clear_btn: tk.Button | None = None
        self._selection_all_btn: tk.Button | None = None

        self._set_phase_ui("ready")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Control-Return>", lambda event: self._start_export())
        if sys.platform == "darwin":
            self.root.bind("<Command-Return>", lambda event: self._start_export())
        self._poll_queue()
        if self._auto_update_enabled:
            self.root.after(1200, self._auto_check_update)

    # ------------------------------------------------------------------ setup
    def _pick_font(self, candidates: tuple[str, ...]) -> str:
        try:
            available = set(tkfont.families(self.root))
            for name in candidates:
                if name in available:
                    return name
        except Exception:
            pass
        try:
            return str(tkfont.nametofont("TkDefaultFont").actual("family"))
        except Exception:
            return "Helvetica"

    def _setup_window(self) -> None:
        self.root.title(f"{APP_NAME} v{APP_VERSION}")
        self.root.configure(bg=COLORS["bg"])
        if sys.platform == "darwin":
            try:
                icon = resource_path("assets/app.png")
                if icon.exists():
                    self._window_icon = tk.PhotoImage(file=str(icon))
                    self.root.iconphoto(True, self._window_icon)
            except Exception:
                pass
        else:
            try:
                icon = resource_path("assets/app.ico")
                if icon.exists():
                    self.root.iconbitmap(default=str(icon))
            except Exception:
                pass
        self.root.minsize(940, 720)
        w, h = 1060, 840
        try:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2 - 20)
        except Exception:
            x, y = 60, 40
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _load_settings(self) -> None:
        saved: dict[str, Any] = {}
        try:
            if self.settings_path.exists():
                saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except Exception:
            saved = {}
        out = saved.get("output_dir")
        try:
            out_path = Path(out).expanduser() if out else default_output_dir()
        except Exception:
            out_path = default_output_dir()
        self.output_var = tk.StringVar(value=str(out_path))
        labels = [x[0] for x in SIZE_OPTIONS]
        chosen = str(saved.get("size_label") or "")
        chosen = LEGACY_SIZE_LABELS.get(chosen, chosen)
        self.size_var = tk.StringVar(value=chosen if chosen in labels else DEFAULT_SIZE_LABEL)
        strategy = str(saved.get("compression_strategy") or COMPRESSION_QUALITY)
        labels_by_strategy = {key: label for label, key, _hint in COMPRESSION_OPTIONS}
        if strategy not in labels_by_strategy:
            strategy = COMPRESSION_QUALITY
        self.compression_var = tk.StringVar(value=labels_by_strategy[strategy])
        self.allow_resize_var = tk.BooleanVar(value=bool(saved.get("custom_resize", True)))
        self.allow_drop_frames_var = tk.BooleanVar(value=bool(saved.get("custom_drop_frames", False)))
        self.allow_palette_reduce_var = tk.BooleanVar(value=bool(saved.get("custom_palette_reduce", False)))

    def _save_settings(self) -> None:
        try:
            data = {
                "output_dir": self.output_var.get().strip(),
                "size_label": self.size_var.get(),
                "compression_strategy": self._compression_key(),
                "custom_resize": bool(self.allow_resize_var.get()),
                "custom_drop_frames": bool(self.allow_drop_frames_var.get()),
                "custom_palette_reduce": bool(self.allow_palette_reduce_var.get()),
            }
            self.settings_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _build_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Accent.Horizontal.TProgressbar",
            troughcolor="#e9edf2",
            background=COLORS["accent"],
            bordercolor="#e9edf2",
            lightcolor=COLORS["accent"],
            darkcolor=COLORS["accent"],
            thickness=8,
        )
        style.configure(
            "TCombobox",
            fieldbackground="#ffffff",
            background="#ffffff",
            foreground=COLORS["text"],
            arrowcolor=COLORS["text"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
            padding=4,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", "#ffffff")],
            selectbackground=[("readonly", "#ffffff")],
            selectforeground=[("readonly", COLORS["text"])],
        )

    # ---------------------------------------------------------------- layout
    def _build_header(self) -> None:
        header = tk.Frame(self.root, bg=COLORS["header"], height=112)
        header.pack(fill="x")
        header.pack_propagate(False)
        left = tk.Frame(header, bg=COLORS["header"])
        left.pack(side="left", padx=28, pady=17)
        badge = tk.Label(
            left, text="◇", font=(self.ui_font, 12, "bold"),
            bg=COLORS["accent"], fg="white", width=3,
        )
        badge.pack(side="left", padx=(0, 12))
        text_wrap = tk.Frame(left, bg=COLORS["header"])
        text_wrap.pack(side="left")
        tk.Label(
            text_wrap, text=APP_NAME, font=(self.ui_font, 20, "bold"),
            bg=COLORS["header"], fg="white",
        ).pack(anchor="w")
        tk.Label(
            text_wrap, text="扫码登录 · 自动打开首个聊天与表情 · 勾选后转成wx/QQ 的 GIF / PNG",
            font=(self.ui_font, 10), bg=COLORS["header"], fg="#b8c2d3",
        ).pack(anchor="w", pady=(3, 0))
        tk.Label(
            header, text=f"v{APP_VERSION}",
            font=(self.ui_font, 10, "bold"), bg=COLORS["header"], fg="#667085",
        ).pack(side="right", padx=28, pady=26, anchor="ne")

    def _card(self, parent: tk.Widget, **kwargs: Any) -> tk.Frame:
        return tk.Frame(
            parent, bg=COLORS["card"], highlightthickness=1,
            highlightbackground=COLORS["border"], bd=0, **kwargs,
        )

    def _label(self, parent: tk.Widget, text: str, **kwargs: Any) -> tk.Label:
        opts: dict[str, Any] = {
            "bg": COLORS["card"],
            "fg": COLORS["text"],
            "font": (self.ui_font, 10),
        }
        opts.update(kwargs)
        return tk.Label(parent, text=text, **opts)

    def _build_body(self) -> None:
        body = tk.Frame(self.root, bg=COLORS["bg"])
        body.pack(fill="both", expand=True, padx=24, pady=(18, 12))

        # --- settings card
        settings = self._card(body)
        settings.pack(fill="x")
        inner = tk.Frame(settings, bg=COLORS["card"])
        inner.pack(fill="x", padx=20, pady=15)
        tk.Label(
            inner, text="导出设置", bg=COLORS["card"], fg=COLORS["text"],
            font=(self.ui_font, 12, "bold"),
        ).pack(side="left", anchor="n", padx=(0, 20), pady=(2, 0))
        fields = tk.Frame(inner, bg=COLORS["card"])
        fields.pack(side="left", fill="x", expand=True)

        row1 = tk.Frame(fields, bg=COLORS["card"])
        row1.pack(fill="x")
        self._label(row1, "保存位置", fg=COLORS["muted"], width=10, anchor="w").pack(side="left")
        self.output_entry = tk.Entry(
            row1, textvariable=self.output_var, font=(self.ui_font, 10),
            bg="#fafbfc", fg=COLORS["text"], insertbackground=COLORS["text"],
            relief="flat", highlightthickness=1, highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"], bd=6,
        )
        self.output_entry.pack(side="left", fill="x", expand=True, ipady=3)
        self._small_button(row1, "选择…", self._choose_output).pack(side="left", padx=(8, 0))
        self._small_button(row1, "打开文件夹", self._open_output).pack(side="left", padx=(6, 0))

        row2 = tk.Frame(fields, bg=COLORS["card"])
        row2.pack(fill="x", pady=(12, 0))
        self._label(row2, "单文件上限", fg=COLORS["muted"], width=10, anchor="w").pack(side="left")
        self.size_box = ttk.Combobox(
            row2, textvariable=self.size_var, values=[x[0] for x in SIZE_OPTIONS],
            state="readonly", font=(self.ui_font, 10), width=22,
        )
        self.size_box.pack(side="left")
        self._label(
            row2, "只是上限，不是压缩目标；不会为了接近上限而刻意降低画质。",
            fg=COLORS["muted"], font=(self.ui_font, 9),
        ).pack(side="left", padx=(12, 0))

        row3 = tk.Frame(fields, bg=COLORS["card"])
        row3.pack(fill="x", pady=(10, 0))
        self._label(row3, "压缩策略", fg=COLORS["muted"], width=10, anchor="w").pack(side="left")
        self.compression_box = ttk.Combobox(
            row3, textvariable=self.compression_var, values=[x[0] for x in COMPRESSION_OPTIONS],
            state="readonly", font=(self.ui_font, 10), width=22,
        )
        self.compression_box.pack(side="left")
        self.compression_box.bind("<<ComboboxSelected>>", lambda _e: self._on_compression_changed())
        self.compression_hint_var = tk.StringVar(value="")
        tk.Label(
            row3, textvariable=self.compression_hint_var,
            bg=COLORS["card"], fg=COLORS["muted"], font=(self.ui_font, 9),
        ).pack(side="left", padx=(12, 0))

        row4 = tk.Frame(fields, bg=COLORS["card"])
        row4.pack(fill="x", pady=(8, 0))
        self._label(row4, "自定义选项", fg=COLORS["muted"], width=10, anchor="w").pack(side="left")
        self.custom_checkbuttons: list[tk.Checkbutton] = []
        for text, variable in (
            ("允许缩小画面", self.allow_resize_var),
            ("允许抽帧", self.allow_drop_frames_var),
            ("允许降低颜色数", self.allow_palette_reduce_var),
        ):
            check = tk.Checkbutton(
                row4, text=text, variable=variable, command=self._on_compression_changed,
                font=(self.ui_font, 9), bg=COLORS["card"], fg=COLORS["text"],
                activebackground=COLORS["card"], activeforeground=COLORS["text"],
                disabledforeground="#98a2b3", selectcolor=COLORS["card"],
                highlightthickness=0, bd=0, padx=0, pady=0, cursor="hand2",
            )
            check.pack(side="left", padx=(0, 16))
            self.custom_checkbuttons.append(check)
        self._on_compression_changed(save=False)

        # --- action card
        action = self._card(body)
        action.pack(fill="x", pady=(14, 0))
        a_inner = tk.Frame(action, bg=COLORS["card"])
        a_inner.pack(fill="x", padx=20, pady=16)
        top = tk.Frame(a_inner, bg=COLORS["card"])
        top.pack(fill="x")
        buttons = tk.Frame(top, bg=COLORS["card"])
        buttons.pack(side="left", anchor="n")
        self.start_btn = tk.Button(
            buttons, text="▶  一键开始导出", command=self._start_export,
            font=(self.ui_font, 13, "bold"), bg=COLORS["accent"], fg="white",
            activebackground=COLORS["accent_hover"], activeforeground="white",
            relief="flat", bd=0, padx=18, pady=10, cursor="hand2",
            disabledforeground="#ffffff",
        )
        self.start_btn.pack(side="left")
        self.cancel_btn = tk.Button(
            buttons, text="取消", command=self._cancel_export,
            font=(self.ui_font, 11), bg="#eef1f5", fg=COLORS["text"],
            activebackground="#e1e6ee", relief="flat", bd=0, padx=14, pady=10,
            state="disabled", cursor="hand2", disabledforeground="#a7b0bf",
        )
        self.cancel_btn.pack(side="left", padx=(10, 0))
        self.open_ready_btn = self._small_button(buttons, "打开本次导出文件夹", self._open_ready)
        self.open_ready_btn.configure(state="disabled")
        self.open_ready_btn.pack(side="left", padx=(10, 0))

        status_wrap = tk.Frame(top, bg=COLORS["card"])
        status_wrap.pack(side="left", fill="x", expand=True, padx=(22, 0))
        self.status_var = tk.StringVar(value="准备就绪")
        self.detail_var = tk.StringVar(value="点击开始并扫码登录；程序会自动打开消息列表首个聊天、点开表情并切到爱心收藏。")
        tk.Label(
            status_wrap, textvariable=self.status_var, bg=COLORS["card"], fg=COLORS["text"],
            font=(self.ui_font, 13, "bold"), anchor="w",
        ).pack(fill="x")
        tk.Label(
            status_wrap, textvariable=self.detail_var, bg=COLORS["card"], fg=COLORS["muted"],
            font=(self.ui_font, 9), anchor="w", justify="left", wraplength=500,
        ).pack(fill="x", pady=(2, 8))
        self.progress = ttk.Progressbar(
            status_wrap, mode="determinate", maximum=100, value=0,
            style="Accent.Horizontal.TProgressbar",
        )
        self.progress.pack(fill="x")

        # step chips
        steps_wrap = tk.Frame(a_inner, bg=COLORS["card"])
        steps_wrap.pack(fill="x", pady=(10, 0))
        self.step_chips: list[tk.Label] = []
        steps = ["1  扫码登录", "2  自动打开聊天表情", "3  选择表情", "4  转换格式", "5  生成结果页面"]
        for i, text in enumerate(steps):
            chip = tk.Label(
                steps_wrap, text=text, font=(self.ui_font, 9, "bold"),
                bg=COLORS["chip"], fg=COLORS["muted"], padx=12, pady=6,
            )
            chip.pack(side="left")
            if i < len(steps) - 1:
                tk.Label(steps_wrap, text="›", bg=COLORS["card"], fg="#98a2b3",
                         font=(self.ui_font, 12, "bold")).pack(side="left", padx=4)
            self.step_chips.append(chip)

        # --- log card
        log_card = self._card(body)
        log_card.pack(fill="both", expand=True, pady=(14, 0))
        log_head = tk.Frame(log_card, bg=COLORS["card"])
        log_head.pack(fill="x", padx=20, pady=(12, 0))
        tk.Label(
            log_head, text="运行日志", bg=COLORS["card"], fg=COLORS["text"],
            font=(self.ui_font, 11, "bold"),
        ).pack(side="left")
        self._small_button(log_head, "打开日志文件夹", self._open_logs).pack(side="right")
        tk.Label(
            log_head, text="只读取本账号聊天表情里的爱心收藏；不会发消息，也不操作其他程序。",
            bg=COLORS["card"], fg=COLORS["muted"], font=(self.ui_font, 9),
        ).pack(side="right", padx=(0, 10))
        log_wrap = tk.Frame(log_card, bg=COLORS["log_bg"])
        log_wrap.pack(fill="both", expand=True, padx=20, pady=(9, 16))
        self.log_text = tk.Text(
            log_wrap, height=8, wrap="word", bg=COLORS["log_bg"], fg=COLORS["log_fg"],
            insertbackground="#ffffff", relief="flat", bd=0, padx=12, pady=10,
            font=(self.ui_font, 9), state="disabled", spacing1=2, spacing3=2,
        )
        scrollbar = ttk.Scrollbar(log_wrap, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        self.log_text.tag_configure("ok", foreground="#6ee7b7")
        self.log_text.tag_configure("err", foreground="#fca5a5")
        self.log_text.tag_configure("warn", foreground="#fcd34d")
        self.log_text.tag_configure("dim", foreground="#94a3b8")

        footer = tk.Frame(body, bg=COLORS["bg"])
        footer.pack(fill="x", pady=(2, 0))
        shortcut = "Command+Enter" if sys.platform == "darwin" else "Ctrl+Enter"
        tk.Label(
            footer, text=f"按 {shortcut} 也可以开始；运行中可随时点击“取消”。关闭工具后不会在后台继续。",
            bg=COLORS["bg"], fg="#8a94a6", font=(self.ui_font, 9),
        ).pack(side="left")
        self.update_btn = self._small_button(footer, "检查更新", self._on_update_button)
        self.update_btn.pack(side="right")

    def _small_button(self, parent: tk.Widget, text: str, command: Any) -> tk.Button:
        return tk.Button(
            parent, text=text, command=command, font=(self.ui_font, 9),
            bg="#f1f4f8", fg=COLORS["text"], activebackground="#e3e9f1",
            relief="flat", bd=0, padx=10, pady=6, cursor="hand2",
            disabledforeground="#a0a8b6",
        )

    # --------------------------------------------------------------- helpers
    def _append_log(self, text: str, tag: str | None = None) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"{stamp}  {text}\n", tag or ())
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _set_steps(self, current: int, all_done: bool = False) -> None:
        for i, chip in enumerate(self.step_chips):
            if all_done or i < current:
                chip.configure(bg=COLORS["success_light"], fg=COLORS["success"])
            elif i == current:
                chip.configure(bg=COLORS["accent"], fg="white")
            else:
                chip.configure(bg=COLORS["chip"], fg=COLORS["muted"])

    def _progress_indeterminate(self) -> None:
        if not self._indeterminate:
            self.progress.configure(mode="indeterminate")
            self.progress.start(18)
            self._indeterminate = True

    def _progress_determinate(self, value: int, maximum: int = 100) -> None:
        if self._indeterminate:
            self.progress.stop()
            self._indeterminate = False
            self.progress.configure(mode="determinate")
        self.progress.configure(maximum=max(1, maximum), value=max(0, min(value, maximum)))

    def _set_phase_ui(self, kind: str) -> None:
        running = kind not in ("ready", "done", "error", "cancelled")
        self.start_btn.configure(state="disabled" if running else "normal")
        self.cancel_btn.configure(state="normal" if running else "disabled")

    def _choose_output(self) -> None:
        initial = self.output_var.get().strip() or str(default_output_dir())
        try:
            selected = filedialog.askdirectory(parent=self.root, initialdir=initial, title="选择导出保存位置")
        except Exception:
            selected = ""
        if selected:
            self.output_var.set(str(Path(selected)))
            self._save_settings()

    def _resolve_output_dir(self) -> Path | None:
        raw = self.output_var.get().strip().strip('"')
        if not raw:
            messagebox.showwarning("需要保存位置", "请先选择或填写导出文件的保存位置。", parent=self.root)
            return None
        try:
            path = Path(raw).expanduser()
        except Exception:
            messagebox.showwarning("路径无效", "保存位置不是有效的文件夹路径。", parent=self.root)
            return None
        if path.exists() and not path.is_dir():
            messagebox.showwarning("路径无效", "保存位置指向的是文件，请选择文件夹。", parent=self.root)
            return None
        return path

    def _open_output(self) -> None:
        path = self._resolve_output_dir()
        if path is None:
            return
        try:
            path.mkdir(parents=True, exist_ok=True)
            open_in_file_manager(path)
        except Exception as exc:
            messagebox.showerror("无法打开文件夹", f"{path}\n\n{exc}", parent=self.root)

    def _open_logs(self) -> None:
        path = self.data_dir / "logs"
        try:
            path.mkdir(parents=True, exist_ok=True)
            open_in_file_manager(path)
        except Exception as exc:
            messagebox.showerror("无法打开日志文件夹", f"{path}\n\n{exc}", parent=self.root)

    def _open_ready(self) -> None:
        if not self.last_session_dir:
            return
        path = self.last_session_dir / "表情"
        target = path if path.exists() else self.last_session_dir
        try:
            open_in_file_manager(target)
        except Exception as exc:
            messagebox.showerror("无法打开文件夹", f"{target}\n\n{exc}", parent=self.root)

    def _max_bytes(self) -> int:
        label = self.size_var.get()
        for name, value in SIZE_OPTIONS:
            if name == label:
                return value
        return SIZE_OPTIONS[-1][1]

    def _compression_key(self) -> str:
        label = self.compression_var.get()
        for name, key, _hint in COMPRESSION_OPTIONS:
            if name == label:
                return key
        return COMPRESSION_QUALITY

    def _compression_hint(self, key: str) -> str:
        for _name, option_key, hint in COMPRESSION_OPTIONS:
            if option_key == key:
                return hint
        return COMPRESSION_OPTIONS[0][2]

    def _on_compression_changed(self, save: bool = True) -> None:
        key = self._compression_key()
        self.compression_hint_var.set(self._compression_hint(key))
        custom = key == COMPRESSION_CUSTOM
        for check in getattr(self, "custom_checkbuttons", []):
            check.configure(state="normal" if custom else "disabled", cursor="hand2" if custom else "arrow")
        if save:
            self._save_settings()

    # ------------------------------------------------------- update checking
    def _auto_check_update(self) -> None:
        if not self._closing:
            self._start_update_check(silent=True)

    def _start_update_check(self, *, silent: bool) -> None:
        if self.update_checking:
            return
        self.update_checking = True
        try:
            self.update_btn.configure(state="disabled", text="检查更新…")
        except Exception:
            pass

        def work() -> None:
            error = ""
            info: UpdateInfo | None = None
            try:
                info = check_for_update(APP_VERSION)
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            self.message_queue.put({
                "type": "update_checked", "info": info, "error": error, "silent": silent,
            })

        threading.Thread(target=work, name="dy-update-checker", daemon=True).start()

    def _on_update_button(self) -> None:
        if self.update_info is not None:
            self._open_update_page(self.update_info)
            return
        self._start_update_check(silent=False)

    def _open_update_page(self, info: UpdateInfo) -> None:
        try:
            opened = webbrowser.open(info.page_url, new=2)
        except Exception as exc:
            messagebox.showerror("无法打开更新页面", f"{exc}\n\n下载页：{info.page_url}", parent=self.root)
            return
        if not opened:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(info.page_url)
            except Exception:
                pass
            messagebox.showinfo(
                "请打开下载页面",
                f"未能自动打开浏览器，下载链接已复制到剪贴板：\n{info.page_url}",
                parent=self.root,
            )

    def _reset_update_button(self) -> None:
        self.update_btn.configure(state="normal", text="检查更新", bg="#f1f4f8", fg=COLORS["text"])

    def _handle_update_result(self, message: dict[str, Any]) -> None:
        self.update_checking = False
        info = message.get("info")
        error = str(message.get("error") or "")
        silent = bool(message.get("silent"))
        if isinstance(info, UpdateInfo):
            self.update_info = info
            try:
                self.update_btn.configure(
                    state="normal", text=f"发现新版本 v{info.version}",
                    bg="#fff4e5", fg=COLORS["warn"], activebackground="#ffead1",
                )
            except Exception:
                pass
            if self._closing:
                return
            open_page = messagebox.askyesno(
                "发现新版本",
                f"当前版本：v{APP_VERSION}\n最新版本：v{info.version}\n\n"
                "本工具不会自动下载或安装更新。\n"
                "是否打开 GitHub Release 页面查看新版本和下载？",
                parent=self.root,
            )
            if open_page:
                self._open_update_page(info)
            return

        self.update_info = None
        try:
            self._reset_update_button()
        except Exception:
            pass
        if silent or self._closing:
            return
        if error:
            messagebox.showwarning(
                "检查更新失败",
                f"暂时无法检查更新：\n{error}\n\n不影响导出功能，可以稍后再试。",
                parent=self.root,
            )
        else:
            messagebox.showinfo("已是最新版本", f"当前 v{APP_VERSION} 已是最新版本。", parent=self.root)

    # ------------------------------------------------------ selection dialog
    def _open_selection_dialog(self, message: dict[str, Any]) -> None:
        """Show a scrollable thumbnail checklist. The worker stays blocked
        on its SelectionGate until the user confirms or cancels here."""
        self._close_selection_dialog()
        raw_items = [x for x in (message.get("items") or []) if isinstance(x, dict)]
        placeholder = str(message.get("placeholder_b64") or "")
        items: list[dict[str, Any]] = []
        for pos, raw in enumerate(raw_items, 1):
            item = dict(raw)
            item.setdefault("number", pos)
            item.setdefault("animated_hint", False)
            item["loading"] = bool(item.get("loading", False))
            if item["loading"] and not item.get("preview_b64") and placeholder:
                item["preview_b64"] = placeholder
            items.append(item)
        total = len(items)
        if total == 0:
            if self.selection_gate is not None:
                self.selection_gate.reject()
            return
        self._selection_items = items
        self._selection_by_key = {str(x.get("key") or ""): x for x in items}
        self._selection_checked = set()
        self._selection_page = 0

        dlg = tk.Toplevel(self.root)
        self.selection_dialog = dlg
        dlg.title(f"选择要导出的表情（爱心收藏共 {total} 个）")
        dlg.configure(bg=COLORS["bg"])
        dlg.transient(self.root)
        dlg.protocol("WM_DELETE_WINDOW", self._reject_selection)
        dw, dh = 940, 700
        try:
            rx = self.root.winfo_rootx()
            ry = self.root.winfo_rooty()
            rw = self.root.winfo_width()
            rh = self.root.winfo_height()
            x = rx + max(0, (rw - dw) // 2)
            y = ry + max(0, (rh - dh) // 2)
        except Exception:
            x, y = 100, 80
        dlg.geometry(f"{dw}x{dh}+{x}+{y}")
        dlg.minsize(820, 560)

        header = tk.Frame(dlg, bg=COLORS["header"], height=92)
        header.pack(fill="x")
        header.pack_propagate(False)
        htxt = tk.Frame(header, bg=COLORS["header"])
        htxt.pack(side="left", padx=22, pady=15)
        tk.Label(
            htxt, text="选择要导出的表情",
            font=(self.ui_font, 17, "bold"), bg=COLORS["header"], fg="white",
        ).pack(anchor="w")
        tk.Label(
            htxt,
            text=f"爱心收藏共 {total} 个。默认不勾选；只保存和转换你选中的那些，没选的会跳过。",
            font=(self.ui_font, 9), bg=COLORS["header"], fg="#b8c2d3",
        ).pack(anchor="w", pady=(3, 0))

        body = tk.Frame(dlg, bg=COLORS["bg"])
        body.pack(fill="both", expand=True, padx=18, pady=(12, 10))
        toolbar = tk.Frame(body, bg=COLORS["bg"])
        toolbar.pack(fill="x")
        self._selection_all_btn = self._small_button(toolbar, "全选本页", self._selection_select_all)
        self._selection_all_btn.pack(side="left")
        self._selection_clear_btn = self._small_button(toolbar, "清空选择", self._selection_clear_all)
        self._selection_clear_btn.pack(side="left", padx=(8, 0))
        tk.Label(
            toolbar, text="编号", bg=COLORS["bg"], fg=COLORS["muted"], font=(self.ui_font, 9),
        ).pack(side="left", padx=(14, 0))
        self._selection_search_var = tk.StringVar(value="")
        search = tk.Entry(
            toolbar, textvariable=self._selection_search_var, width=8,
            font=(self.ui_font, 9), bg="#ffffff", fg=COLORS["text"],
            relief="flat", highlightthickness=1, highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
        )
        search.pack(side="left", padx=(4, 0), ipady=2)
        self._selection_search_var.trace_add("write", lambda *_a: self._on_selection_filter_changed())
        self._selection_kind_var = tk.StringVar(value="全部")
        kind_box = ttk.Combobox(
            toolbar, textvariable=self._selection_kind_var, values=("全部", "动态表情", "图片表情"),
            state="readonly", width=7, font=(self.ui_font, 9),
        )
        kind_box.pack(side="left", padx=(6, 0))
        kind_box.bind("<<ComboboxSelected>>", lambda _e: self._on_selection_filter_changed())
        self._selection_count_var = tk.StringVar(value=f"已勾选 0 / {total} 个")
        tk.Label(
            toolbar, textvariable=self._selection_count_var,
            bg=COLORS["bg"], fg=COLORS["text"], font=(self.ui_font, 10, "bold"),
        ).pack(side="right")
        self._selection_loading_var = tk.StringVar(value="正在加载缩略图…")
        tk.Label(
            toolbar, textvariable=self._selection_loading_var,
            bg=COLORS["bg"], fg=COLORS["text"], font=(self.ui_font, 9),
        ).pack(side="right", padx=(0, 12))

        wrap = tk.Frame(
            body, bg=COLORS["card"], highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        wrap.pack(fill="both", expand=True, pady=(10, 8))
        canvas = tk.Canvas(wrap, bg=COLORS["card"], highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=COLORS["card"])
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window_id, width=e.width))

        def _wheel(event: tk.Event) -> None:
            try:
                if sys.platform == "darwin":
                    canvas.yview_scroll(-int(event.delta), "units")
                else:
                    canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
            except Exception:
                pass

        dlg.bind("<MouseWheel>", _wheel)
        dlg.bind("<Prior>", lambda _e: canvas.yview_scroll(-1, "pages"))
        dlg.bind("<Next>", lambda _e: canvas.yview_scroll(1, "pages"))

        self._selection_canvas = canvas
        self._selection_grid = inner
        self._render_selection_page(reset_scroll=True)

        footer = tk.Frame(body, bg=COLORS["bg"])
        footer.pack(fill="x")
        self._selection_prev_btn = self._small_button(footer, "上一页", self._selection_prev_page)
        self._selection_prev_btn.pack(side="left")
        self._selection_page_var = tk.StringVar(value="第 1 / 1 页")
        tk.Label(
            footer, textvariable=self._selection_page_var,
            bg=COLORS["bg"], fg=COLORS["text"], font=(self.ui_font, 9),
        ).pack(side="left", padx=8)
        self._selection_next_btn = self._small_button(footer, "下一页", self._selection_next_page)
        self._selection_next_btn.pack(side="left")
        tk.Label(
            footer, text="提示：只读取爱心收藏标签，不会向聊天发送任何表情。",
            bg=COLORS["bg"], fg=COLORS["muted"], font=(self.ui_font, 9),
        ).pack(side="left")
        self._selection_confirm_btn = tk.Button(
            footer, text="导出所选", command=self._confirm_selection,
            font=(self.ui_font, 10, "bold"), bg="#ffffff", fg=COLORS["text"],
            activebackground="#f7f7f7", activeforeground=COLORS["text"],
            relief="flat", bd=0, padx=16, pady=9, cursor="hand2",
            disabledforeground="#98a2b3",
        )
        self._selection_confirm_btn.pack(side="right")
        tk.Button(
            footer, text="取消", command=self._reject_selection,
            font=(self.ui_font, 10), bg="#e8ecf2", fg=COLORS["text"],
            activebackground="#dce2eb", relief="flat", bd=0, padx=14, pady=9,
            cursor="hand2",
        ).pack(side="right", padx=(0, 8))
        self._update_selection_count()

        self.status_var.set(f"请选择要导出的表情（已读取爱心收藏 {total} 个）")
        self.detail_var.set("请在清单中勾选要导出的表情，然后点击“导出所选”；未勾选的不会保存或转换。")
        self._set_steps(2)
        self._current_step = 2
        try:
            dlg.grab_set()
            dlg.focus_set()
            if sys.platform == "darwin":
                dlg.lift()
        except Exception:
            pass

    def _toggle_selection_var(self, var: tk.BooleanVar) -> None:
        var.set(not var.get())
        try:
            key = self._selection_keys[self._selection_vars.index(var)]
        except (ValueError, IndexError):
            self._update_selection_count()
            return
        self._on_selection_card_toggled(key, var)

    def _on_selection_card_toggled(self, key: str, var: tk.BooleanVar) -> None:
        if var.get():
            self._selection_checked.add(key)
        else:
            self._selection_checked.discard(key)
        self._update_selection_count()

    def _on_selection_filter_changed(self) -> None:
        if self.selection_dialog is None:
            return
        self._selection_page = 0
        self._render_selection_page(reset_scroll=True)

    def _filtered_selection_items(self) -> list[dict[str, Any]]:
        kind_label = self._selection_kind_var.get() if self._selection_kind_var is not None else "全部"
        query = self._selection_search_var.get().strip().lower() if self._selection_search_var is not None else ""
        digits = "".join(ch for ch in query if ch.isdigit())
        result: list[dict[str, Any]] = []
        for item in self._selection_items:
            animated = bool(item.get("animated_hint"))
            if kind_label == "动态表情" and not animated:
                continue
            if kind_label == "图片表情" and animated:
                continue
            if query:
                key = str(item.get("key") or "").lower()
                number = f"{int(item.get('number') or 0):04d}"
                if digits:
                    if digits not in number and digits not in key:
                        continue
                elif query not in key:
                    continue
            result.append(item)
        return result

    def _selection_hint_text(self, rec: dict[str, Any]) -> str:
        if rec.get("loading"):
            return "缩略图加载中…"
        if rec.get("preview_error"):
            return "预览失败 · 仍可勾选"
        return "动态表情" if rec.get("animated_hint") else "图片表情"

    def _render_selection_page(self, reset_scroll: bool = False) -> None:
        grid = self._selection_grid
        if grid is None:
            return
        for child in grid.winfo_children():
            child.destroy()
        filtered = self._filtered_selection_items()
        pages = max(1, (len(filtered) + SELECTION_PAGE_SIZE - 1) // SELECTION_PAGE_SIZE)
        self._selection_page = max(0, min(self._selection_page, pages - 1))
        start = self._selection_page * SELECTION_PAGE_SIZE
        page_items = filtered[start:start + SELECTION_PAGE_SIZE]
        self._selection_photos = {}
        self._selection_pic_labels = {}
        self._selection_hint_labels = {}
        self._selection_vars = []
        self._selection_keys = []
        self._selection_cards = []
        for col in range(4):
            grid.grid_columnconfigure(col, weight=1, uniform="selection")
        if not page_items:
            tk.Label(
                grid, text="没有符合筛选条件的表情。请修改编号或切换类型。",
                bg=COLORS["card"], fg=COLORS["text"], font=(self.ui_font, 10),
                pady=40,
            ).grid(row=0, column=0, columnspan=4)
        for pos, rec in enumerate(page_items):
            key = str(rec.get("key") or "")
            number = int(rec.get("number") or 0)
            self._selection_keys.append(key)
            var = tk.BooleanVar(value=key in self._selection_checked)
            self._selection_vars.append(var)
            card = tk.Frame(
                grid, bg="#ffffff", highlightthickness=1,
                highlightbackground=COLORS["accent"] if var.get() else COLORS["border"], bd=0,
            )
            self._selection_cards.append(card)
            card.grid(row=pos // 4, column=pos % 4, sticky="nsew", padx=7, pady=7)
            check = tk.Checkbutton(
                card, text=f"表情 {number:04d}", variable=var,
                command=lambda k=key, v=var: self._on_selection_card_toggled(k, v),
                font=(self.ui_font, 9, "bold"), bg="#ffffff", fg=COLORS["text"],
                activebackground="#ffffff", activeforeground=COLORS["text"],
                highlightthickness=0, bd=0, anchor="w", cursor="hand2",
            )
            check.pack(anchor="w", padx=7, pady=(5, 1))
            photo: tk.PhotoImage | None = None
            try:
                b64 = str(rec.get("preview_b64") or "")
                if b64:
                    photo = tk.PhotoImage(data=b64)
                    self._selection_photos[key] = photo
            except Exception:
                photo = None
            if photo is not None:
                pic = tk.Label(card, image=photo, bg="#f7f8fb", bd=0, cursor="hand2")
                pic.pack(pady=(1, 4), padx=7)
                pic.bind("<Button-1>", lambda _e, v=var: self._toggle_selection_var(v))
            else:
                pic = tk.Label(
                    card, text="缩略图加载中…" if rec.get("loading") else "暂时无法预览",
                    bg="#f7f8fb", fg=COLORS["text"], font=(self.ui_font, 8), width=13, height=4,
                )
                pic.pack(pady=(1, 4), padx=7)
            self._selection_pic_labels[key] = pic
            hint = tk.Label(
                card, text=self._selection_hint_text(rec), bg="#ffffff", fg=COLORS["text"],
                font=(self.ui_font, 8),
            )
            hint.pack(anchor="center", pady=(0, 6))
            self._selection_hint_labels[key] = hint
        if reset_scroll and self._selection_canvas is not None:
            try:
                self._selection_canvas.yview_moveto(0)
            except Exception:
                pass
        self._update_selection_count()

    def _refresh_selection_card(self, key: str) -> None:
        rec = self._selection_by_key.get(key)
        if rec is None:
            return
        hint = self._selection_hint_labels.get(key)
        if hint is not None:
            try:
                hint.configure(text=self._selection_hint_text(rec))
            except Exception:
                pass
        pic = self._selection_pic_labels.get(key)
        if pic is None:
            return
        try:
            b64 = str(rec.get("preview_b64") or "")
            if b64:
                photo = tk.PhotoImage(data=b64)
                self._selection_photos[key] = photo
                pic.configure(image=photo, text="", width="", height="")
            else:
                pic.configure(text="暂时无法预览", width=13, height=4)
        except Exception:
            try:
                pic.configure(text="暂时无法预览", width=13, height=4)
            except Exception:
                pass

    def _apply_preview_updates(self, message: dict[str, Any]) -> None:
        for update in message.get("updates") or []:
            if not isinstance(update, dict):
                continue
            key = str(update.get("key") or "")
            rec = self._selection_by_key.get(key)
            if rec is None:
                continue
            if update.get("preview_b64"):
                rec["preview_b64"] = update.get("preview_b64")
            rec["preview_error"] = update.get("preview_error")
            rec["loading"] = bool(update.get("loading", False))
            self._refresh_selection_card(key)

    def _selection_previews_done(self, message: dict[str, Any]) -> None:
        for rec in self._selection_items:
            rec["loading"] = False
        for key, hint in list(self._selection_hint_labels.items()):
            rec = self._selection_by_key.get(key)
            if rec is not None:
                try:
                    hint.configure(text=self._selection_hint_text(rec))
                except Exception:
                    pass
        if self._selection_loading_var is not None:
            failed = int(message.get("preview_failed") or 0)
            self._selection_loading_var.set(
                "缩略图加载完成" + (f"（{failed} 个预览失败，仍可勾选）" if failed else "")
            )

    def _selection_select_all(self) -> None:
        for key, var in zip(self._selection_keys, self._selection_vars):
            var.set(True)
            self._selection_checked.add(key)
        self._update_selection_count()

    def _selection_clear_all(self) -> None:
        self._selection_checked.clear()
        for var in self._selection_vars:
            var.set(False)
        self._update_selection_count()

    def _selection_prev_page(self) -> None:
        if self._selection_page > 0:
            self._selection_page -= 1
            self._render_selection_page(reset_scroll=True)

    def _selection_next_page(self) -> None:
        filtered = self._filtered_selection_items()
        pages = max(1, (len(filtered) + SELECTION_PAGE_SIZE - 1) // SELECTION_PAGE_SIZE)
        if self._selection_page + 1 < pages:
            self._selection_page += 1
            self._render_selection_page(reset_scroll=True)

    def _update_selection_count(self) -> None:
        n = len(self._selection_checked)
        total = len(self._selection_items)
        if self._selection_count_var is not None:
            self._selection_count_var.set(f"已勾选 {n} / {total} 个")
        filtered = self._filtered_selection_items()
        pages = max(1, (len(filtered) + SELECTION_PAGE_SIZE - 1) // SELECTION_PAGE_SIZE)
        if self._selection_page_var is not None:
            self._selection_page_var.set(
                f"第 {self._selection_page + 1} / {pages} 页（筛选后 {len(filtered)} 个）"
            )
        for btn, enabled in (
            (self._selection_prev_btn, self._selection_page > 0),
            (self._selection_next_btn, self._selection_page + 1 < pages),
        ):
            if btn is not None:
                try:
                    btn.configure(state="normal" if enabled else "disabled")
                except Exception:
                    pass
        for var, card, key in zip(self._selection_vars, self._selection_cards, self._selection_keys):
            try:
                card.configure(
                    highlightbackground=COLORS["accent"] if key in self._selection_checked else COLORS["border"],
                )
            except Exception:
                pass
        if self._selection_confirm_btn is not None:
            try:
                if n > 0:
                    self._selection_confirm_btn.configure(
                        state="normal", text=f"导出所选（{n} 个）",
                        bg="#ffffff", fg=COLORS["text"], cursor="hand2",
                    )
                else:
                    self._selection_confirm_btn.configure(
                        state="disabled", text="请先勾选表情",
                        bg="#ffffff", fg=COLORS["muted"], disabledforeground=COLORS["muted"],
                        cursor="arrow",
                    )
            except Exception:
                pass

    def _confirm_selection(self) -> None:
        if self.selection_gate is None or not self.running:
            self._close_selection_dialog()
            return
        keys = [
            str(item.get("key") or "")
            for item in self._selection_items
            if str(item.get("key") or "") in self._selection_checked
        ]
        if not keys:
            return
        gate = self.selection_gate
        self._close_selection_dialog()
        self._progress_total = 0
        self._progress_current = 0
        self.status_var.set(f"已选择 {len(keys)} 个表情，正在准备转换…")
        self.detail_var.set("程序只会保存并转换你勾选的表情，未勾选的会跳过。")
        self._set_steps(3)
        self._current_step = 3
        gate.choose(keys)

    def _reject_selection(self) -> None:
        gate = self.selection_gate
        self._close_selection_dialog()
        self.status_var.set("正在取消导出…")
        self.detail_var.set("已取消勾选，未完成的本次导出会被清理。")
        if gate is not None:
            gate.reject()

    def _close_selection_dialog(self) -> None:
        dlg = self.selection_dialog
        self.selection_dialog = None
        if dlg is not None:
            try:
                dlg.grab_release()
            except Exception:
                pass
            try:
                dlg.destroy()
            except Exception:
                pass
        self._selection_items = []
        self._selection_by_key = {}
        self._selection_checked = set()
        self._selection_photos = {}
        self._selection_pic_labels = {}
        self._selection_hint_labels = {}
        self._selection_grid = None
        self._selection_canvas = None
        self._selection_window_id = None
        self._selection_search_var = None
        self._selection_kind_var = None
        self._selection_page_var = None
        self._selection_loading_var = None
        self._selection_prev_btn = None
        self._selection_next_btn = None
        self._selection_vars = []
        self._selection_keys = []
        self._selection_cards = []
        self._selection_count_var = None
        self._selection_confirm_btn = None
        self._selection_clear_btn = None
        self._selection_all_btn = None

    # ------------------------------------------------------------ user actions
    def _start_export(self) -> None:
        if self.running:
            return
        output = self._resolve_output_dir()
        if output is None:
            return
        self._save_settings()
        self.running = True
        self._closing = False
        self.last_session_dir = None
        self.open_ready_btn.configure(state="disabled")
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self._current_step = 0
        self._progress_total = 0
        self._progress_current = 0
        self.selection_gate = SelectionGate()
        self.status_var.set("正在启动浏览器窗口…")
        self.detail_var.set("请在弹出的浏览器窗口中用dy App 扫码登录；已有登录记录会直接复用。")
        self._set_steps(0)
        self._set_phase_ui("running")
        self._progress_indeterminate()
        self.cancel_event = threading.Event()
        config = ExportConfig(
            output_dir=output,
            data_dir=self.data_dir,
            max_bytes=self._max_bytes(),
            compression_strategy=self._compression_key(),
            allow_resize=bool(self.allow_resize_var.get()),
            allow_drop_frames=bool(self.allow_drop_frames_var.get()),
            allow_palette_reduce=bool(self.allow_palette_reduce_var.get()),
        )
        self._append_log("开始导出，登录配置保存在本机，不会上传到其他地方。")

        def work() -> None:
            assert self.cancel_event is not None
            worker_main(config, self.message_queue.put, self.cancel_event, self.selection_gate)

        self.worker_thread = threading.Thread(target=work, name="dy-export-worker", daemon=True)
        self.worker_thread.start()

    def _cancel_export(self) -> None:
        if not self.running or self.cancel_event is None:
            return
        self.cancel_event.set()
        self._close_selection_dialog()
        self.cancel_btn.configure(state="disabled")
        self.status_var.set("正在取消…")
        self.detail_var.set("会在当前下载或转换步骤完成后停止，并清理未完成的临时导出文件夹。")

    def _on_close(self) -> None:
        if not self.running:
            self.root.destroy()
            return
        if not messagebox.askyesno(
            "导出还在进行", "导出还没完成。取消并退出吗？\n未完成的本次导出会被清理。",
            parent=self.root,
        ):
            return
        if self.cancel_event is not None:
            self.cancel_event.set()
        self._closing = True
        self.status_var.set("正在取消并关闭浏览器…")
        self._wait_close(time.monotonic())

    def _wait_close(self, started: float) -> None:
        if self.worker_thread is not None and self.worker_thread.is_alive() and time.monotonic() - started < 6:
            self.root.after(100, lambda: self._wait_close(started))
            return
        self.root.destroy()

    # ---------------------------------------------------------- worker messages
    def _poll_queue(self) -> None:
        try:
            while True:
                message = self.message_queue.get_nowait()
                self._handle_message(message)
        except queue.Empty:
            pass
        if not self._closing:
            self.root.after(80, self._poll_queue)

    def _set_phase_from_name(self, phase: str) -> None:
        mapping = {
            "launch": 0, "login": 0, "prepare": 1, "collect": 1,
            "select": 2, "convert": 3, "package": 4,
        }
        idx = mapping.get(phase)
        if idx is not None:
            self._set_steps(idx)
            self._current_step = idx

    def _handle_message(self, message: dict[str, Any]) -> None:
        mtype = message.get("type")
        if mtype == "log":
            text = str(message.get("text") or "")
            tag = None
            if "失败" in text or "错误" in text:
                tag = "err"
            elif "提示" in text or "未能" in text or "等待" in text:
                tag = "warn"
            self._append_log(text, tag)
        elif mtype == "phase":
            phase = str(message.get("phase") or "")
            text = str(message.get("text") or "")
            self.status_var.set(text)
            self.detail_var.set(text)
            self._set_phase_from_name(phase)
            if phase in ("select", "convert", "package"):
                if self._progress_total > 0:
                    if phase == "package":
                        self._progress_determinate(self._progress_total, self._progress_total)
                else:
                    self._progress_indeterminate()
        elif mtype == "login":
            if message.get("state") == "ok":
                self.status_var.set("登录成功，正在进入dy消息页…")
                self.detail_var.set("登录状态已保存，下次启动会复用。")
                self._progress_indeterminate()
            elif message.get("state") == "waiting":
                self.status_var.set("请扫码登录")
                self.detail_var.set("在弹出的浏览器窗口用dy App 扫码；若没看到二维码，请点击页面右上角「登录」。")
        elif mtype == "hint":
            self.status_var.set("自动打开聊天表情未成功，可手动点开")
            self.detail_var.set(str(message.get("text") or ""))
            self._append_log(str(message.get("text") or ""), "warn")
        elif mtype == "panel":
            if message.get("state") == "found":
                self.status_var.set("已找到爱心收藏，开始自动滚动读取…")
        elif mtype == "collected":
            self.status_var.set(f"正在自动滚动读取爱心收藏…已发现 {int(message.get('count') or 0)} 个")
        elif mtype == "collect_progress":
            self.detail_var.set(str(message.get("text") or ""))
        elif mtype == "preview_progress":
            total = int(message.get("total") or 0)
            current = int(message.get("current") or 0)
            self._progress_total = total
            self._progress_current = current
            if total > 0:
                self._progress_determinate(current, total)
                self.status_var.set(f"已读取 {total} 个表情：正在加载缩略图  {current} / {total}")
                if self._selection_loading_var is not None:
                    self._selection_loading_var.set(f"缩略图加载中 {current}/{total}…")
            self.detail_var.set(str(message.get("text") or ""))
        elif mtype == "preview_updates":
            self._apply_preview_updates(message)
        elif mtype == "previews_done":
            self._selection_previews_done(message)
        elif mtype == "selection_request":
            self._open_selection_dialog(message)
        elif mtype == "session":
            raw_dir = str(message.get("dir") or "")
            self.last_session_dir = Path(raw_dir) if raw_dir else None
            if not raw_dir:
                try:
                    self.open_ready_btn.configure(state="disabled")
                except Exception:
                    pass
        elif mtype == "progress":
            total = int(message.get("total") or 0)
            current = int(message.get("current") or 0)
            self._progress_total = total
            self._progress_current = current
            if total > 0:
                self._progress_determinate(current, total)
                self.status_var.set(f"正在处理表情  {current} / {total}")
                self.detail_var.set(str(message.get("text") or ""))
        elif mtype == "update_checked":
            self._handle_update_result(message)
        elif mtype == "done":
            self._finish_success(message.get("manifest") or {})
        elif mtype == "error":
            self._finish_error(str(message.get("text") or "未知错误"), str(message.get("detail") or ""))
        elif mtype == "cancelled":
            self._finish_cancelled(str(message.get("text") or ""))

    def _finish_success(self, manifest: dict[str, Any]) -> None:
        self._close_selection_dialog()
        self.selection_gate = None
        self.running = False
        self._set_phase_ui("done")
        if self._indeterminate:
            self.progress.stop()
            self._indeterminate = False
            self.progress.configure(mode="determinate")
        try:
            self.progress.configure(mode="determinate", maximum=100, value=100)
        except Exception:
            pass
        self._set_steps(5, all_done=True)
        self._current_step = 5
        success = int(manifest.get("succeeded") or 0)
        failed = int(manifest.get("failed") or 0)
        over_limit = int(manifest.get("over_limit") or 0)
        found = int(manifest.get("found") or 0)
        selected = int(manifest.get("selected", found) or 0)
        self.status_var.set(
            f"导出完成：成功 {success} / 已选 {selected} 个"
            + (f"，失败 {failed} 个" if failed else "")
            + (f"，{over_limit} 个仍超过上限" if over_limit else "")
            + (f"（爱心收藏共 {found} 个）" if selected != found else "")
        )
        self.last_session_dir = Path(manifest.get("session_dir") or "") if manifest.get("session_dir") else self.last_session_dir
        if self.last_session_dir and str(self.last_session_dir) != "." and self.last_session_dir.exists():
            self.open_ready_btn.configure(state="normal")
            self.detail_var.set(
                f"已导出到：{self.last_session_dir}（表情在“表情”文件夹；"
                "同时生成了导出结果.html 和 导出说明.txt）"
            )
            self._append_log("导出完成。可点击“打开本次导出文件夹”，双击“导出结果.html”查看结果页。", "ok")
        else:
            self.detail_var.set("导出完成。")
        if over_limit:
            self._append_log(
                f"注意：有 {over_limit} 个文件在当前压缩策略允许的范围内处理后仍超过上限；"
                "没有为了凑上限继续强行降低画质，详见导出结果页。",
                "warn",
            )
        warnings = manifest.get("warnings") or []
        if warnings:
            self._append_log("注意：" + "；".join(str(w) for w in warnings), "warn")

    def _finish_error(self, text: str, detail: str) -> None:
        self._close_selection_dialog()
        self.selection_gate = None
        self.running = False
        self._set_phase_ui("error")
        if self._indeterminate:
            self.progress.stop()
            self._indeterminate = False
        self.progress.configure(mode="determinate", value=0)
        self.status_var.set("导出未完成")
        self.detail_var.set(text.splitlines()[0][:180] if text else "请查看运行日志。")
        self._append_log("错误：" + text, "err")
        if detail:
            try:
                logs_dir = self.data_dir / "logs"
                logs_dir.mkdir(parents=True, exist_ok=True)
                log_path = logs_dir / f"error_{time.strftime('%Y%m%d_%H%M%S')}.log"
                log_path.write_text(text + "\n\n" + detail, encoding="utf-8")
                self._append_log(f"诊断信息已写入：{log_path}", "dim")
            except Exception:
                pass
        if not self._closing:
            messagebox.showerror("导出未完成", text, parent=self.root)

    def _finish_cancelled(self, text: str = "") -> None:
        self._close_selection_dialog()
        self.selection_gate = None
        self.running = False
        self._set_phase_ui("cancelled")
        if self._indeterminate:
            self.progress.stop()
            self._indeterminate = False
        self.progress.configure(mode="determinate", value=0)
        self._set_steps(-1)
        self.status_var.set("已取消")
        self.detail_var.set("本次导出已取消，没有保留不完整的文件。可以重新点击开始。")
        self._append_log(text or "已取消导出。", "warn")
        if self._closing:
            self.root.destroy()


def launch_gui(data_dir: Path | None = None) -> None:
    root = tk.Tk()
    ExporterApp(root, data_dir=data_dir)
    root.mainloop()


__all__ = ["COMPRESSION_OPTIONS", "ExporterApp", "LEGACY_SIZE_LABELS", "SIZE_OPTIONS", "launch_gui"]
