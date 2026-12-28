"""Entry point for the dy chat-favorites emoji exporter (GUI and self-test)."""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import traceback


APP_TITLE = "dy收藏表情导出工具"


def _enable_windows_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def run_self_test(output_path: Path) -> int:
    """Exercise the bundled components in a frozen/no-console build."""
    result: dict[str, object] = {"ok": False, "checks": {}, "error": None}
    tmpdir = tempfile.mkdtemp(prefix="dy_emoji_selftest_")
    try:
        # 1) Pillow + converter: synthetic 8-frame transparent WebP -> GIF
        from PIL import Image, ImageDraw

        from exporter.converter import COMPRESSION_QUALITY, COMPRESSION_SIZE, convert_bytes_to_files, sniff_format

        frames = []
        for i in range(8):
            f = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
            d = ImageDraw.Draw(f)
            d.ellipse((20 + i * 3, 30, 140 + i * 3, 150), fill=(255, 59, 92, 255))
            d.ellipse((50 + i * 3, 60, 80 + i * 3, 90), fill=(255, 255, 255, 255))
            frames.append(f)
        webp_buf = BytesIO()
        frames[0].save(
            webp_buf, format="WEBP", save_all=True, append_images=frames[1:],
            duration=[80] * 8, loop=0,
        )
        raw = webp_buf.getvalue()
        out, conv = convert_bytes_to_files(raw, Path(tmpdir) / "fixture", max_bytes=60_000)
        im = Image.open(out)
        assert sniff_format(raw) == "webp"
        assert out.exists() and out.suffix == ".gif" and conv.kind == "gif"
        assert im.n_frames == 8 and out.stat().st_size <= 60_000
        assert conv.width <= 240 and conv.height <= 240
        assert conv.strategy == COMPRESSION_QUALITY and conv.within_limit
        # Transparent GIF check: corners must still decode transparent.
        rgba = im.convert("RGBA")
        assert rgba.getpixel((0, 0))[3] == 0
        size_out, size_conv = convert_bytes_to_files(
            raw, Path(tmpdir) / "fixture_size", max_bytes=60_000,
            compression_strategy=COMPRESSION_SIZE,
        )
        assert size_conv.strategy == COMPRESSION_SIZE and size_out.stat().st_size <= 60_000
        result["checks"]["converter"] = (
            f"ok: gif {conv.width}x{conv.height}, {conv.frames} frames, {conv.size_bytes} B; "
            f"size-first {size_conv.width}x{size_conv.height}, {size_conv.frames} frames, {size_conv.size_bytes} B"
        )

        # 2) Tkinter widget construction + selection checklist dialog.
        from tkinter import Tk

        from exporter.gui import ExporterApp
        from exporter.pipeline import SelectionGate, _placeholder_preview_b64

        root = Tk()
        root.withdraw()
        app = ExporterApp(root, data_dir=Path(tmpdir) / "data", auto_check_updates=False)
        root.update_idletasks()
        assert app.start_btn is not None and app.step_chips
        app.selection_gate = SelectionGate()
        app._open_selection_dialog({
            "items": [{
                "key": "selftest-key",
                "preview_b64": _placeholder_preview_b64(),
                "animated_hint": True,
            }],
            "total": 1,
        })
        root.update_idletasks()
        assert len(app._selection_vars) == 1
        app._selection_select_all()
        assert app._selection_vars[0].get() is True
        app._close_selection_dialog()
        root.destroy()
        result["checks"]["gui"] = "ok: Tkinter UI + selection checklist constructed"

        # 3) Bundled Playwright driver + installed Edge in headless mode.
        from playwright.sync_api import sync_playwright

        from exporter.dy import (
            JS_FIND_SCOPE,
            JS_PANEL_STATE,
            collect_emoji_items,
            launch_headless_browser,
            wait_until_heart_favorites,
        )

        html = r"""<!doctype html><html><body>
        <div data-e2e="conversation-item" onmousedown="openChat()"
             style="height:40px;width:100px;background:#eee">Alice</div>
        <div id="chat-body"></div>
        <script>
        window.__events = [];
        window.__sent = 0;
        function tile(key) {
          return '<div class="emojiEmojiItememojiItem"><div class="emojiEmojiItemimgBox">' +
            '<img style="width:70px;height:70px" src="https://p3.douyinpic.com/im-emoticon/' +
            key + '~tplv-dy.webp"></div></div>';
        }
        function setActive(idx) {
          const tabs = [...document.querySelectorAll('.emojiEmojisModalTabsubTab')];
          tabs.forEach((t, i) => { t.className = 'emojiEmojisModalTabsubTab' +
            (i === idx ? ' emojiEmojisModalTabactiveLight' : ''); });
        }
        function heartClicked() {
          window.__events.push('heart');
          setActive(2);
          const list = document.getElementById('list');
          if (!list.querySelector('.emojiEmojiItememojiItem')) {
            list.innerHTML = tile('aaaaaaaaaaaaaaaaaaaaaaaa') + tile('bbbbbbbbbbbbbbbbbbbbbbbb');
          }
        }
        function openPanel() {
          window.__events.push('emoji');
          if (document.querySelector('.componentsemojiemojiPanel')) return;
          document.getElementById('chat-body').insertAdjacentHTML('beforeend',
            '<div class="componentsemojiemojiPanel">' +
            '<div class="emojiEmojisModalTab">' +
            '<div class="emojiEmojisModalTabsubTab emojiEmojisModalTabactiveLight">互动</div>' +
            '<div class="emojiEmojisModalTabsubTab">小表情</div>' +
            '<div class="emojiEmojisModalTabsubTab" onclick="heartClicked()">爱心</div>' +
            '<div class="emojiEmojisModalTabsubTab">GIF</div></div>' +
            '<div class="componentsemojitabPanel" id="list" style="height:180px;width:300px;overflow-y:auto;display:flex;flex-wrap:wrap;align-content:flex-start">' +
            '<div class="emojiCustomEmojiempty">暂无收藏表情</div></div></div>');
        }
        function openChat() {
          window.__events.push('chat');
          document.getElementById('chat-body').innerHTML =
            '<div data-e2e="msg-input" style="width:300px;height:60px">' +
              '<svg class="messageMsgInputiconAction" style="width:24px;height:24px" ' +
                   'viewBox="0 0 24 24" onclick="openPanel()">' +
                '<circle cx="12" cy="12" r="10" fill="none" stroke="black"/></svg>' +
              '<button class="messageMsgInputpublishBtn" ' +
                      'onclick="window.__sent=window.__sent+1">发送</button>' +
            '</div>';
        }
        </script></body></html>"""
        with sync_playwright() as pw:
            browser, browser_label = launch_headless_browser(pw)
            page = browser.new_page(viewport={"width": 1100, "height": 760})
            page.set_content(html)
            cancel = threading.Event()
            logs: list[str] = []
            page = wait_until_heart_favorites(
                browser, page, cancel, logs.append, lambda m: None
            )
            got = collect_emoji_items(
                page, cancel, logs.append, lambda m: None, max_rounds=20, wait_ms=30
            )
            assert got.complete and len(got.items) == 2
            assert page.evaluate(JS_FIND_SCOPE) is True
            assert page.evaluate(JS_PANEL_STATE)["heartActive"] is True
            auto_events = page.evaluate("window.__events")
            assert auto_events[:3] == ["chat", "emoji", "heart"], auto_events
            assert page.evaluate("window.__sent") == 0
            assert any("自动" in line for line in logs), logs
            browser.close()
        result["checks"]["playwright"] = (
            f"ok: {browser_label} headless, first chat + smiley auto-opened, "
            f"heart tab auto-switched + collected {len(got.items)} items"
        )
        result["ok"] = True
        return 0
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
        return 1
    finally:
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        try:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)
        except Exception:
            pass


def main() -> None:
    args = sys.argv[1:]
    if "--self-test" in args:
        idx = args.index("--self-test")
        if idx + 1 < len(args) and not args[idx + 1].startswith("-"):
            out = Path(args[idx + 1])
        else:
            out = Path(tempfile.gettempdir()) / "dy_emoji_exporter_selftest.json"
        raise SystemExit(run_self_test(out))
    _enable_windows_dpi_awareness()
    from exporter.gui import launch_gui

    launch_gui()


if __name__ == "__main__":
    main()
