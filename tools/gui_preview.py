"""Render Tk windows in-process and save preview screenshots (dev tool)."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys
import tempfile
import tkinter as tk

from PIL import ImageGrab

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from exporter.gui import ExporterApp
from exporter.pipeline import SelectionGate, _make_preview_b64


def _grab_window(win: tk.Misc, out: Path) -> None:
    win.update_idletasks()
    win.update()
    x = win.winfo_rootx()
    y = win.winfo_rooty()
    w = win.winfo_width()
    h = win.winfo_height()
    ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(out)
    print(f"saved {out} ({w}x{h} at {x},{y})")


def _sample_selection_items() -> list[dict]:
    items = []
    fixture_dir = ROOT / "tests" / "fixtures"
    fixture_names = ["dy表情_01.webp", "dy表情_02.webp", "dy表情_03.png", "dy表情_04.webp"]
    previews = [_make_preview_b64((fixture_dir / name).read_bytes()) for name in fixture_names]
    for idx in range(1, 31):
        items.append({
            "key": f"preview_fixture_{idx}",
            "number": idx,
            "preview_b64": previews[(idx - 1) % len(previews)],
            "animated_hint": idx in (1, 2, 4),
            "preview_error": None,
            "loading": False,
        })
    return items


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", choices=["ready", "selection", "done"], default="ready")
    parser.add_argument("--out", default="tests/preview_ready.png")
    args = parser.parse_args()
    out = Path(args.out).resolve()
    tmp = Path(tempfile.mkdtemp(prefix="emoji_gui_preview_"))
    root = tk.Tk()
    app = ExporterApp(root, data_dir=tmp / "data", auto_check_updates=False)
    root.attributes("-topmost", True)
    root.update_idletasks()
    root.update()

    if args.state == "selection":
        app.selection_gate = SelectionGate()

        def show_selection() -> None:
            for msg in [
                {"type": "phase", "phase": "launch", "text": "正在启动专用浏览器…"},
                {"type": "login", "state": "ok"},
                {"type": "phase", "phase": "prepare", "text": "正在打开dy消息页…"},
                {"type": "collected", "count": 18},
                {"type": "phase", "phase": "select", "text": "正在生成缩略图，稍后即可勾选…"},
            ]:
                app._handle_message(msg)
            app._open_selection_dialog({
                "type": "selection_request", "placeholder_b64": _make_preview_b64(
                    (ROOT / "tests" / "fixtures" / "dy表情_01.webp").read_bytes()
                ),
                "preview_loading": False, "total": 30,
                "items": _sample_selection_items(),
            })
            dlg = app.selection_dialog
            if dlg is not None:
                dlg.attributes("-topmost", True)

        def mark_some_and_capture() -> None:
            if len(app._selection_vars) >= 3:
                app._toggle_selection_var(app._selection_vars[0])
                app._toggle_selection_var(app._selection_vars[2])
            dlg = app.selection_dialog
            if dlg is None:
                return
            root.update_idletasks()
            root.update()
            _grab_window(dlg, out)
            root.destroy()

        root.after(350, show_selection)
        root.after(1200, mark_some_and_capture)

    elif args.state == "done":
        session = tmp / "out" / "dy收藏表情_20261223_000500"
        (session / "表情").mkdir(parents=True)
        (session / "表情" / "表情_0001.gif").write_bytes(b"GIF89a")
        (session / "导出结果.html").write_text("<h1>导出结果</h1>", encoding="utf-8")
        (session / "导出说明.txt").write_text("导出说明", encoding="utf-8")

        def feed() -> None:
            for msg in [
                {"type": "phase", "phase": "launch", "text": "正在启动专用浏览器…"},
                {"type": "login", "state": "waiting"},
                {"type": "login", "state": "ok"},
                {"type": "phase", "phase": "collect", "text": "正在读取聊天表情收藏，请稍候…"},
                {"type": "panel", "state": "found", "count": 18},
                {"type": "collected", "count": 18},
                {"type": "phase", "phase": "select", "text": "正在生成缩略图，稍后即可勾选…"},
                {"type": "log", "text": "已读取爱心收藏 18 个，等待你勾选要导出的表情。", "level": "info"},
                {"type": "log", "text": "你选择了 4 个表情，开始下载和转换；未勾选的将跳过。", "level": "info"},
                {"type": "session", "dir": str(session)},
                {"type": "phase", "phase": "convert", "text": "正在转换已选的 4 个表情…"},
                {"type": "progress", "current": 4, "total": 4, "text": "已处理 4/4：成功 4，失败 0"},
                {"type": "done", "manifest": {
                    "found": 18, "selected": 4, "not_selected": 14,
                    "succeeded": 4, "failed": 0, "over_limit": 0,
                    "session_dir": str(session), "warnings": [],
                }},
            ]:
                app._handle_message(msg)
            app.log_text.configure(state="normal")
            app.log_text.delete("1.0", "end")
            app.log_text.insert(
                "end",
                "00:00:01  开始导出，登录配置保存在本机。\n"
                "00:00:14  登录状态已保存。\n"
                "00:00:22  已自动打开首个聊天和表情图标，切到爱心收藏并读取 18 个。\n"
                "00:00:24  已生成 18 张缩略图，等待勾选。\n"
                "00:00:31  你选择了 4 个表情，开始下载和转换。\n"
                "00:00:32  [1/4] 表情_0001.gif  240×240  0.08MB\n"
                "00:00:33  [4/4] 表情_0004.gif  240×240  0.32MB\n"
                "00:00:34  已生成导出结果页：导出结果.html；已生成说明：导出说明.txt\n"
                "00:00:34  导出完成。可点击“打开本次导出文件夹”，双击“导出结果.html”查看结果页。\n",
            )
            app.log_text.configure(state="disabled")

        def capture_done() -> None:
            app.log_text.configure(state="normal")
            app.log_text.delete("1.0", "end")
            app.log_text.insert(
                "end",
                "00:00:01  开始导出，登录配置保存在本机。\n"
                "00:00:14  登录状态已保存。\n"
                "00:00:22  已自动打开首个聊天和表情图标，切到爱心收藏并读取 18 个。\n"
                "00:00:24  已生成 18 张缩略图，等待勾选。\n"
                "00:00:31  你选择了 4 个表情，开始下载和转换。\n"
                "00:00:32  [1/4] 表情_0001.gif  240×240  0.08MB\n"
                "00:00:33  [4/4] 表情_0004.gif  240×240  0.32MB\n"
                "00:00:34  已生成导出结果页：导出结果.html；已生成说明：导出说明.txt\n"
                "00:00:34  导出完成。可点击“打开本次导出文件夹”，双击“导出结果.html”查看结果页。\n",
            )
            app.log_text.configure(state="disabled")
            _grab_window(root, out)
            root.destroy()

        root.after(300, feed)
        root.after(1100, capture_done)
    else:
        root.after(800, lambda: (_grab_window(root, out), root.destroy()))
    root.mainloop()
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
