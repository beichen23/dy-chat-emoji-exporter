"""Offline orchestration and GUI-message tests (no dy account required)."""

from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
import zipfile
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
    def bring_to_front(self):
        pass

    def is_closed(self):
        return False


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
        self.assertTrue((session / "发送用" / "表情_0001.gif").exists())
        self.assertTrue((session / "原图备份" / "表情_0001.webp").exists())
        report = (session / "导出说明.txt").read_text(encoding="utf-8-sig")
        self.assertIn("模拟第二条下载失败", report)
        self.assertIn("失败明细", report)
        zip_path = Path(manifest["zip"])
        self.assertTrue(zip_path.exists())
        with zipfile.ZipFile(zip_path) as z:
            names = set(z.namelist())
            self.assertIn("发送用/表情_0001.gif", names)
            self.assertIn("原图备份/表情_0001.webp", names)
            self.assertIn("导出说明.txt", names)
        disk_manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(disk_manifest["session_dir"], str(session))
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
        disk_manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(disk_manifest["compression"]["strategy"], "size")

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
        self.assertTrue(all(x["preview_b64"] for x in request[0]["items"]))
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
        self.assertTrue((session / "发送用" / "表情_0001.gif").exists())
        self.assertFalse((session / "发送用" / "表情_0002.gif").exists())
        self.assertFalse((session / "原图备份" / "表情_0002.webp").exists())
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
        self.assertEqual(len(session_events), 1)
        self.assertFalse(Path(session_events[0]["dir"]).exists())
        out = self.tmp / "out_cancel"
        if out.exists():
            self.assertEqual([p for p in out.iterdir() if p.name != ".unused"], [])
        self.assertTrue(self.context.closed)


class GuiFlowTests(unittest.TestCase):
    def test_success_messages_enable_actions(self):
        import exporter.gui as gui

        tmp = Path(tempfile.mkdtemp(prefix="emoji_gui_flow_"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        session = tmp / "out" / "dy收藏表情_20260101_010101"
        session.mkdir(parents=True)
        (session / "发送用").mkdir()
        (session / "发送用" / "表情_0001.gif").write_bytes(b"GIF89a")
        zip_path = session.with_name(session.name + ".zip")
        zip_path.write_bytes(b"zip")
        manifest = {
            "found": 1, "selected": 1, "not_selected": 0, "succeeded": 1, "failed": 0,
            "session_dir": str(session), "zip": str(zip_path), "warnings": [],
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
        self.assertEqual(str(app.last_zip_path), str(zip_path))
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
        preview = _placeholder_preview_b64()

        def fake_worker(config, emit, cancel_event, selection_gate=None):
            self.assertIsNotNone(selection_gate)
            emit({"type": "phase", "phase": "select", "text": "正在生成预览..."})
            emit({"type": "preview_progress", "current": 2, "total": 2, "text": "生成预览 2/2…"})
            emit({
                "type": "selection_request",
                "total": 2,
                "items": [
                    {"key": "key_one", "preview_b64": preview, "animated_hint": False},
                    {"key": "key_two", "preview_b64": preview, "animated_hint": True},
                ],
            })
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
                    "session_dir": str(session), "zip": None, "warnings": [],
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
        self.assertEqual(len(app._selection_vars), 2)
        self.assertEqual(sum(v.get() for v in app._selection_vars), 0)
        self.assertEqual(str(app._selection_confirm_btn["state"]), "disabled")
        self.assertEqual(app._selection_confirm_btn.cget("bg"), "#ffffff")
        app._selection_vars[1].set(True)
        app._update_selection_count()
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
