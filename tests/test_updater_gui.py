"""Tk-level checks for compression settings and the optional update prompt."""

from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

import exporter.gui as gui
from exporter.converter import COMPRESSION_CUSTOM, COMPRESSION_QUALITY
from exporter.updater import UpdateInfo


class UpdaterGuiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="emoji_updater_gui_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.root = gui.tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        self.app = gui.ExporterApp(self.root, data_dir=self.tmp / "data", auto_check_updates=False)

    def _destroy_root(self):
        try:
            self.root.destroy()
        except gui.tk.TclError:
            pass

    def _drain_until_idle(self, timeout=5.0):
        deadline = time.time() + timeout
        while self.app.update_checking and time.time() < deadline:
            self.app._poll_queue()
            self.root.update_idletasks()
            time.sleep(0.01)
        self.app._poll_queue()
        self.root.update_idletasks()
        self.assertFalse(self.app.update_checking)

    def test_compression_preferences_are_used_and_persisted(self):
        self.assertEqual(self.app._compression_key(), COMPRESSION_QUALITY)
        self.assertEqual(self.app.size_var.get(), "上限 8 MB（推荐）")
        self.assertEqual(str(self.app.compression_box["state"]), "readonly")
        self.assertTrue(all(str(x["state"]) == "disabled" for x in self.app.custom_checkbuttons))
        self.app.compression_var.set("自定义")
        self.app._on_compression_changed()
        self.assertEqual(self.app._compression_key(), COMPRESSION_CUSTOM)
        self.assertTrue(all(str(x["state"]) == "normal" for x in self.app.custom_checkbuttons))
        self.app.allow_drop_frames_var.set(True)
        self.app.allow_resize_var.set(False)
        self.app._save_settings()
        self.root.destroy()
        self.root = gui.tk.Tk()
        self.root.withdraw()
        self.app = gui.ExporterApp(self.root, data_dir=self.tmp / "data", auto_check_updates=False)
        self.assertEqual(self.app._compression_key(), COMPRESSION_CUSTOM)
        self.assertTrue(self.app.allow_drop_frames_var.get())
        self.assertFalse(self.app.allow_resize_var.get())
        self.assertEqual(str(self.app.custom_checkbuttons[0]["state"]), "normal")

    def test_new_release_updates_button_and_asks_before_opening(self):
        info = UpdateInfo(
            version="9.9.9",
            tag="v9.9.9",
            page_url="https://github.com/beichen23/dy-chat-emoji-exporter/releases/tag/v9.9.9",
            name="v9.9.9",
        )
        with patch.object(gui, "check_for_update", return_value=info) as checker, \
                patch.object(gui.messagebox, "askyesno", return_value=True) as ask, \
                patch.object(gui.webbrowser, "open", return_value=True) as opener:
            self.app._start_update_check(silent=True)
            self._drain_until_idle()
            checker.assert_called_once_with(gui.APP_VERSION)
            self.assertEqual(self.app.update_info, info)
            self.assertIn("v9.9.9", self.app.update_btn["text"])
            self.assertEqual(str(self.app.update_btn["state"]), "normal")
            ask.assert_called_once()
            opener.assert_called_once_with(info.page_url, new=2)
            # The button now opens the already-known release page without re-checking.
            self.app._on_update_button()
            self.assertEqual(opener.call_count, 2)
            checker.assert_called_once()

    def test_silent_no_update_or_failure_does_not_pop_up(self):
        with patch.object(gui, "check_for_update", return_value=None), \
                patch.object(gui.messagebox, "showinfo") as info_box, \
                patch.object(gui.messagebox, "showwarning") as warning_box:
            self.app._start_update_check(silent=True)
            self._drain_until_idle()
            info_box.assert_not_called()
            warning_box.assert_not_called()
            self.assertIsNone(self.app.update_info)
            self.assertEqual(self.app.update_btn["text"], "检查更新")
        with patch.object(gui, "check_for_update", side_effect=OSError("offline")), \
                patch.object(gui.messagebox, "showwarning") as warning_box:
            self.app._start_update_check(silent=True)
            self._drain_until_idle()
            warning_box.assert_not_called()
            self.assertIsNone(self.app.update_info)


if __name__ == "__main__":
    unittest.main(verbosity=2)
