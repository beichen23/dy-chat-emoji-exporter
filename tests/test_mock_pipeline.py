"""Offline orchestration and GUI-message tests (no dy account required)."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from exporter.dy import CollectionResult, StickerItem
from exporter.pipeline import ExportConfig, ExportError, SelectionGate, worker_main


ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"


class DummySyncPlaywright:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class DummyContext:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class DummyPage:
    def __init__(self):
        self.closed = False

    def bring_to_front(self):
        pass

    def is_closed(self):
        return self.closed


class MockPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="emoji_mock_pipeline_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        fixture = FIXTURES / "dy表情_01.webp"
        self.assertTrue(fixture.exists(), f"missing fixture {fixture}")
        self.data = fixture.read_bytes()
        self.items = [
            StickerItem(key="mockanimation00001", url="https://p3.douyinpic.com/im-emoticon/mock1~tplv.webp", order=0, animated_hint=True),
            StickerItem(key="mockanimation00002", url="https://p3.douyinpic.com/im-emoticon/mock2~tplv.webp", order=1, animated_hint=True),
        ]
        self.context = DummyContext()
        self.page = DummyPage()
        self.events = []

    def _patches(self, stack: ExitStack, *, fail_second=False, cancel=False):
        p = lambda name, **kw: stack.enter_context(patch(f"exporter.pipeline.{name}", **kw))
        stack.enter_context(patch("playwright.sync_api.sync_playwright", return_value=DummySyncPlaywright()))
        p("launch_browser", return_value=self.context)
        p("_current_page", return_value=self.page)
        p("context_has_login", return_value=False)
        p("wait_for_login")
        p("open_chat_page", return_value=self.page)
        p("wait_until_heart_favorites", return_value=self.page)
        p("collect_emoji_items", return_value=CollectionResult(items=self.items, complete=True, rounds=2))
        stack.enter_context(patch("exporter.dy._navigate"))
        def download(context, page, url):
            if fail_second and url.endswith("mock2~tplv.webp"):
                raise ExportError("模拟第二条下载失败")
            return self.data, 200
        p("_download_bytes", side_effect=download)

    def test_worker_success_and_partial_failure(self):
        with ExitStack() as stack:
            self._patches(stack, fail_second=True)
            config = ExportConfig(output_dir=self.tmp / "out", data_dir=self.tmp / "data", max_bytes=1_048_576)
            worker_main(config, self.events.append, threading.Event())
            # Wait deterministically: worker_main is synchronous, events collected.
        done = [e for e in self.events if e["type"] == "done"]
        self.assertEqual(len(done), 1, self.events[-3:])
        manifest = done[0]["manifest"]
        self.assertEqual(manifest["found"], 2)
        self.assertEqual(manifest["succeeded"], 1)
        self.assertEqual(manifest["failed"], 1)
        session = Path(manifest["session_dir"])
        self.assertTrue(session.is_dir())
        self.assertTrue((session / "表情" / "表情_0001.gif").exists())
        self.assertTrue((session / "导出结果.html").exists())
        self.assertFalse((session / "原图备份").exists())
        self.assertFalse((session / "manifest.json").exists())
        self.assertFalse((session / "发送用").exists())
        self.assertNotIn("zip", manifest)
        report = (session / "导出说明.txt").read_text(encoding="utf-8-sig")
        self.assertIn("模拟第二条下载失败", report)
        self.assertIn("失败明细", report)
        html = (session / "导出结果.html").read_text(encoding="utf-8")
        self.assertIn("导出结果", html)
        self.assertIn("模拟第二条下载失败", html)
        self.assertEqual({p.name for p in session.iterdir()}, {"导出说明.txt", "导出结果.html", "表情"})
        self.assertEqual(manifest["compression"]["strategy"], "quality")
        self.assertEqual(manifest["over_limit"], 0)
        self.assertIn("压缩策略：画质优先", report)
        self.assertEqual(self.events[-1]["type"], "done")
        self.assertTrue(self.context.closed)

    def test_worker_persists_selected_compression_strategy(self):
        with ExitStack() as stack:
            self._patches(stack)
            config = ExportConfig(
                output_dir=self.tmp / "out_size_policy",
                data_dir=self.tmp / "data_size_policy",
                max_bytes=1_048_576,
                compression_strategy="size",
            )
            worker_main(config, self.events.append, threading.Event())
        done = [e for e in self.events if e["type"] == "done"]
        self.assertEqual(len(done), 1)
        manifest = done[0]["manifest"]
        self.assertEqual(manifest["compression"]["strategy"], "size")
        self.assertTrue(manifest["compression"]["allow_drop_frames"])
        session = Path(manifest["session_dir"])
        report = (session / "导出说明.txt").read_text(encoding="utf-8-sig")
        self.assertIn("压缩策略：体积优先", report)

    def test_explicit_selection_only_converts_chosen(self):
        with ExitStack() as stack:
            self._patches(stack)
            gate = SelectionGate()
            gate.choose(["mockanimation00001"])
            config = ExportConfig(output_dir=self.tmp / "out_subset", data_dir=self.tmp / "data_subset", max_bytes=1_048_576)
            worker_main(config, self.events.append, threading.Event(), gate)
        request = [e for e in self.events if e["type"] == "selection_request"]
        self.assertEqual(len(request), 1)
        self.assertEqual(len(request[0]["items"]), 2)
        self.assertTrue(request[0]["preview_loading"])
        self.assertTrue(request[0]["placeholder_b64"])
        self.assertTrue(all(x["preview_b64"] is None and x["loading"] for x in request[0]["items"]))
        self.assertFalse([e for e in self.events if e["type"] == "preview_updates"])
        done = [e for e in self.events if e["type"] == "done"]
        self.assertEqual(len(done), 1)
        manifest = done[0]["manifest"]
        self.assertEqual(manifest["found"], 2)
        self.assertEqual(manifest["selected"], 1)
        self.assertEqual(manifest["not_selected"], 1)
        self.assertEqual(manifest["succeeded"], 1)
        self.assertEqual(manifest["failed"], 0)
        self.assertEqual(len(manifest["items"]), 1)
        self.assertEqual(manifest["items"][0]["source"]["key"], "mockanimation00001")
        session = Path(manifest["session_dir"])
        self.assertTrue((session / "表情" / "表情_0001.gif").exists())
        self.assertFalse((session / "表情" / "表情_0002.gif").exists())
        self.assertFalse((session / "原图备份").exists())
        report = (session / "导出说明.txt").read_text(encoding="utf-8-sig")
        self.assertIn("你选择导出：1 个", report)
        self.assertIn("未选择：1 个", report)

    def test_reject_selection_cancels_before_creating_session(self):
        with ExitStack() as stack:
            self._patches(stack)
            gate = SelectionGate()
            gate.reject()
            config = ExportConfig(output_dir=self.tmp / "out_reject", data_dir=self.tmp / "data_reject")
            worker_main(config, self.events.append, threading.Event(), gate)
        types = [e["type"] for e in self.events]
        self.assertIn("selection_request", types)
        self.assertIn("cancelled", types)
        self.assertNotIn("done", types)
        self.assertNotIn("session", types)
        out = self.tmp / "out_reject"
        self.assertFalse(out.exists())
        self.assertTrue(self.context.closed)

    def test_cancel_cleans_partial_session(self):
        with ExitStack() as stack:
            self._patches(stack, cancel=True)
            cancel = threading.Event()
            events = []

            def capture(event):
                events.append(event)
                # Cancel as soon as the session exists and before item 2 runs.
                if event.get("type") == "progress" and event.get("current") == 1 and event.get("total") == 2:
                    cancel.set()

            config = ExportConfig(output_dir=self.tmp / "out_cancel", data_dir=self.tmp / "data2")
            worker_main(config, capture, cancel)
        types = [e["type"] for e in events]
        self.assertIn("cancelled", types)
        self.assertNotIn("done", types)
        session_events = [e for e in events if e.get("type") == "session"]
        self.assertEqual(len(session_events), 2)
        self.assertFalse(Path(session_events[0]["dir"]).exists())
        self.assertEqual(session_events[-1]["dir"], "")
        out = self.tmp / "out_cancel"
        if out.exists():
            self.assertEqual([p for p in out.iterdir() if p.name != ".unused"], [])
        self.assertTrue(self.context.closed)

    def test_all_failed_removes_empty_session_and_explains_why(self):
        self.items = [self.items[1]]
        with ExitStack() as stack:
            self._patches(stack, fail_second=True)
            config = ExportConfig(output_dir=self.tmp / "out_all_fail", data_dir=self.tmp / "data3")
            worker_main(config, self.events.append, threading.Event())
        self.assertNotIn("done", [e["type"] for e in self.events])
        errors = [e for e in self.events if e["type"] == "error"]
        self.assertEqual(len(errors), 1)
        text = errors[0]["text"]
        self.assertIn("没有成功导出任何表情", text)
        self.assertIn("未保留空导出文件夹", text)
        self.assertIn("模拟第二条下载失败", text)
        self.assertEqual([e for e in self.events if e["type"] == "session"][-1]["dir"], "")
        out = self.tmp / "out_all_fail"
        if out.exists():
            self.assertEqual(list(out.iterdir()), [])
        self.assertTrue(self.context.closed)

    def test_previews_load_in_batches_and_browsers_closed_error_is_specific(self):
        self.items = [
            StickerItem(
                key=f"mockanimation{i:05d}",
                url=f"https://p3.douyinpic.com/im-emoticon/mock{i}~tplv.webp",
                order=i,
                animated_hint=i % 2 == 0,
            )
            for i in range(1, 11)
        ]
        with ExitStack() as stack:
            self._patches(stack)
            gate = SelectionGate()
            cancel = threading.Event()
            worker = threading.Thread(
                target=worker_main,
                args=(
                    ExportConfig(output_dir=self.tmp / "out_preview", data_dir=self.tmp / "data4"),
                    self.events.append,
                    cancel,
                    gate,
                ),
            )
            worker.start()
            deadline = time.time() + 10
            while time.time() < deadline and not any(e["type"] == "previews_done" for e in self.events):
                time.sleep(0.01)
            try:
                self.assertTrue(any(e["type"] == "previews_done" for e in self.events))
                updates = [e for e in self.events if e["type"] == "preview_updates"]
                self.assertEqual([len(e["updates"]) for e in updates], [4, 4, 2])
                self.assertEqual(sum(len(e["updates"]) for e in updates), 10)
                self.assertTrue(all(u["preview_b64"] for e in updates for u in e["updates"]))
                gate.choose(["mockanimation00001", "mockanimation00010"])
                worker.join(10)
                self.assertFalse(worker.is_alive())
            finally:
                if worker.is_alive():
                    gate.reject()
                    worker.join(5)
        done = [e for e in self.events if e["type"] == "done"]
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0]["manifest"]["selected"], 2)
        self.assertEqual(done[0]["manifest"]["succeeded"], 2)
        types = [e["type"] for e in self.events]
        self.assertLess(types.index("selection_request"), types.index("preview_updates"))
        self.assertLess(types.index("preview_updates"), types.index("previews_done"))

    def test_browser_closed_uses_actionable_message_for_remaining_items(self):
        with ExitStack() as stack:
            self._patches(stack)

            def download(context, page, url):
                page.closed = True
                return self.data, 200

            stack.enter_context(patch("exporter.pipeline._download_bytes", side_effect=download))
            config = ExportConfig(output_dir=self.tmp / "out_closed", data_dir=self.tmp / "data5")
            worker_main(config, self.events.append, threading.Event())
        done = [e for e in self.events if e["type"] == "done"]
        self.assertEqual(len(done), 1)
        manifest = done[0]["manifest"]
        self.assertEqual(manifest["succeeded"], 1)
        self.assertEqual(manifest["failed"], 1)
        self.assertIn("浏览器窗口已被关闭，无法继续下载。", manifest["items"][1]["error"])
        joined = "\n".join(str(e.get("text") or "") for e in self.events if e["type"] == "log")
        self.assertIn("浏览器窗口已被关闭，无法继续下载。", joined)
        self.assertEqual(joined.count("浏览器窗口已被关闭，无法继续下载。"), 1)


class GuiFlowTests(unittest.TestCase):
    def test_success_messages_enable_actions(self):
        import exporter.gui as gui

        tmp = Path(tempfile.mkdtemp(prefix="emoji_gui_flow_"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        session = tmp / "out" / "dy收藏表情_20260101_010101"
        session.mkdir(parents=True)
        (session / "表情").mkdir()
        (session / "表情" / "表情_0001.gif").write_bytes(b"GIF89a")
        (session / "导出结果.html").write_text("<h1>导出结果</h1>", encoding="utf-8")
        manifest = {
            "found": 1, "selected": 1, "not_selected": 0, "succeeded": 1, "failed": 0,
            "session_dir": str(session), "warnings": [],
        }

        def fake_worker(config, emit, cancel_event, selection_gate=None):
            emit({"type": "phase", "phase": "launch", "text": "正在启动..."})
            emit({"type": "session", "dir": str(session)})
            emit({"type": "progress", "current": 1, "total": 1, "text": "已处理 1/1"})
            emit({"type": "done", "manifest": manifest})

        old = gui.worker_main
        gui.worker_main = fake_worker
        self.addCleanup(lambda: setattr(gui, "worker_main", old))
        root = gui.tk.Tk()
        root.withdraw()
        app = gui.ExporterApp(root, data_dir=tmp / "data", auto_check_updates=False)
        app.output_var.set(str(tmp / "out"))
        app._start_export()
        deadline = time.time() + 5
        while app.running and time.time() < deadline:
            # withdrawn Tk roots on macOS do not reliably service after() timers
            # inside update(), so drain the worker queue explicitly here.
            app._poll_queue()
            root.update_idletasks()
            time.sleep(0.01)
        app._poll_queue()
        root.update_idletasks()
        self.assertFalse(app.running)
        self.assertIn("导出完成", app.status_var.get())
        self.assertEqual(str(app.start_btn["state"]), "normal")
        self.assertEqual(str(app.open_ready_btn["state"]), "normal")
        self.assertEqual(str(app.last_session_dir), str(session))
        self.assertIn("导出结果.html", app.detail_var.get())
        self.assertEqual(app._current_step, 5)
        log = app.log_text.get("1.0", "end")
        self.assertIn("导出完成", log)
        root.destroy()

    def test_gui_selection_checklist_hands_off_only_checked_items(self):
        import exporter.gui as gui
        from exporter.pipeline import _placeholder_preview_b64

        tmp = Path(tempfile.mkdtemp(prefix="emoji_gui_selection_"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        chosen_seen: list[set[str]] = []
        placeholder = _placeholder_preview_b64()

        def fake_worker(config, emit, cancel_event, selection_gate=None):
            self.assertIsNotNone(selection_gate)
            emit({"type": "phase", "phase": "select", "text": "正在生成预览..."})
            emit({
                "type": "selection_request",
                "total": 2,
                "preview_loading": True,
                "placeholder_b64": placeholder,
                "items": [
                    {"key": "key_one", "number": 1, "preview_b64": None, "loading": True, "animated_hint": False},
                    {"key": "key_two", "number": 2, "preview_b64": None, "loading": True, "animated_hint": True},
                ],
            })
            emit({"type": "preview_progress", "current": 2, "total": 2, "text": "生成预览 2/2…"})
            emit({
                "type": "preview_updates", "current": 2, "total": 2, "preview_failed": 0,
                "updates": [
                    {"key": "key_one", "preview_b64": placeholder, "preview_error": None, "loading": False},
                    {"key": "key_two", "preview_b64": placeholder, "preview_error": None, "loading": False},
                ],
            })
            emit({"type": "previews_done", "total": 2, "preview_failed": 0})
            chosen = selection_gate.wait(cancel_event)
            chosen_seen.append(set(chosen or set()))
            if chosen is None:
                emit({"type": "cancelled"})
                return
            session = tmp / "out" / "dy收藏表情_20260101_010102"
            session.mkdir(parents=True)
            emit({"type": "session", "dir": str(session)})
            emit({"type": "progress", "current": len(chosen), "total": len(chosen), "text": "已处理"})
            emit({
                "type": "done",
                "manifest": {
                    "found": 2, "selected": len(chosen), "not_selected": 2 - len(chosen),
                    "succeeded": len(chosen), "failed": 0,
                    "session_dir": str(session), "warnings": [],
                },
            })

        old = gui.worker_main
        gui.worker_main = fake_worker
        self.addCleanup(lambda: setattr(gui, "worker_main", old))
        root = gui.tk.Tk()
        root.withdraw()
        app = gui.ExporterApp(root, data_dir=tmp / "data", auto_check_updates=False)
        app.output_var.set(str(tmp / "out"))
        app._start_export()
        deadline = time.time() + 5
        while app.selection_dialog is None and time.time() < deadline:
            app._poll_queue()
            root.update_idletasks()
            time.sleep(0.01)
        self.assertIsNotNone(app.selection_dialog)
        while app._selection_items and app._selection_items[0].get("loading") and time.time() < deadline:
            app._poll_queue()
            root.update_idletasks()
            time.sleep(0.01)
        self.assertIn("加载完成", app._selection_loading_var.get())
        self.assertEqual(len(app._selection_vars), 2)
        self.assertEqual(sum(v.get() for v in app._selection_vars), 0)
        self.assertEqual(str(app._selection_confirm_btn["state"]), "disabled")
        self.assertEqual(app._selection_confirm_btn.cget("bg"), "#ffffff")
        self.assertEqual(app._selection_hint_labels["key_two"].cget("text"), "动态表情")
        self.assertEqual(app._selection_hint_labels["key_one"].cget("text"), "图片表情")
        self.assertEqual(app._selection_confirm_btn.cget("fg"), gui.COLORS["muted"])
        app._toggle_selection_var(app._selection_vars[1])
        self.assertEqual(str(app._selection_confirm_btn["state"]), "normal")
        self.assertIn("1", app._selection_confirm_btn["text"])
        self.assertEqual(app._selection_confirm_btn.cget("bg"), "#ffffff")
        self.assertEqual(app._selection_confirm_btn.cget("fg"), gui.COLORS["text"])
        self.assertEqual(app._selection_confirm_btn.cget("activeforeground"), gui.COLORS["text"])
        app._confirm_selection()
        deadline = time.time() + 5
        while app.running and time.time() < deadline:
            app._poll_queue()
            root.update_idletasks()
            time.sleep(0.01)
        app._poll_queue()
        root.update_idletasks()
        self.assertEqual(chosen_seen, [{"key_two"}])
        self.assertFalse(app.running)
        self.assertIn("导出完成", app.status_var.get())
        self.assertIn("已选 1 个", app.status_var.get())
        self.assertIsNone(app.selection_dialog)
        root.destroy()

    def test_gui_selection_pages_search_filter_and_progressive_previews(self):
        import exporter.gui as gui
        from exporter.pipeline import _placeholder_preview_b64

        tmp = Path(tempfile.mkdtemp(prefix="emoji_gui_pages_"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        placeholder = _placeholder_preview_b64()
        root = gui.tk.Tk()
        root.withdraw()
        app = gui.ExporterApp(root, data_dir=tmp / "data", auto_check_updates=False)
        app.selection_gate = SelectionGate()
        items = [
            {
                "key": f"k{i:02d}",
                "number": i,
                "preview_b64": None,
                "loading": True,
                "animated_hint": i % 3 == 0,
            }
            for i in range(1, 31)
        ]
        app._open_selection_dialog({
            "items": items,
            "total": len(items),
            "placeholder_b64": placeholder,
            "preview_loading": True,
        })
        root.update_idletasks()
        self.assertEqual(len(app._selection_vars), 24)
        self.assertIn("第 1 / 2 页", app._selection_page_var.get())
        self.assertEqual(str(app._selection_prev_btn["state"]), "disabled")
        self.assertEqual(str(app._selection_next_btn["state"]), "normal")

        app._selection_select_all()
        self.assertEqual(len(app._selection_checked), 24)
        self.assertIn("已勾选 24 / 30 个", app._selection_count_var.get())
        app._selection_next_page()
        self.assertEqual(len(app._selection_vars), 6)
        self.assertEqual(app._selection_keys, [f"k{i:02d}" for i in range(25, 31)])
        self.assertEqual(str(app._selection_next_btn["state"]), "disabled")
        self.assertEqual(str(app._selection_prev_btn["state"]), "normal")

        # Preview completion refreshes only visible cards and keeps checks.
        app._apply_preview_updates({
            "updates": [{
                "key": "k30", "preview_b64": placeholder,
                "preview_error": None, "loading": False,
            }],
        })
        self.assertEqual(app._selection_hint_labels["k30"].cget("text"), "动态表情")
        self.assertFalse(app._selection_by_key["k30"]["loading"])
        app._selection_previews_done({"preview_failed": 0})
        self.assertIn("加载完成", app._selection_loading_var.get())
        app._toggle_selection_var(app._selection_vars[5])
        self.assertEqual(len(app._selection_checked), 25)
        self.assertIn("25", app._selection_confirm_btn["text"])
        self.assertIn("25 / 30", app._selection_count_var.get())

        app._selection_kind_var.set("动态表情")
        app._on_selection_filter_changed()
        self.assertEqual(len(app._selection_vars), 10)
        animated_vars = dict(zip(app._selection_keys, (x.get() for x in app._selection_vars)))
        self.assertFalse(animated_vars["k27"])
        self.assertTrue(animated_vars["k30"])
        self.assertEqual(sum(animated_vars.values()), 9)
        app._selection_kind_var.set("全部")
        app._selection_search_var.set("0030")
        self.assertEqual(app._selection_keys, ["k30"])
        self.assertTrue(app._selection_vars[0].get())
        self.assertIn("筛选后 1 个", app._selection_page_var.get())
        app._selection_search_var.set("")
        self.assertEqual(len(app._selection_vars), 24)
        self.assertEqual(app._selection_page, 0)
        self.assertIn("25 / 30", app._selection_count_var.get())
        app._selection_clear_all()
        self.assertEqual(len(app._selection_checked), 0)
        self.assertEqual(str(app._selection_confirm_btn["state"]), "disabled")
        app._close_selection_dialog()
        self.assertEqual(app._selection_vars, [])
        root.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
