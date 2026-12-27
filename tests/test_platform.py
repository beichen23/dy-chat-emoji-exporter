"""Cross-platform path, browser-choice and file-manager helpers."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from exporter.dy import browser_channel_candidates
from exporter import paths


class PlatformHelperTests(unittest.TestCase):
    def test_macos_data_dir_uses_application_support(self):
        home = Path("/Users/tester")
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(Path, "home", return_value=home), \
                mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                paths.default_data_dir(),
                home / "Library" / "Application Support" / paths.APP_DIR_NAME,
            )

    def test_windows_data_dir_uses_localappdata(self):
        home = Path("C:/Users/tester")
        env = {"LOCALAPPDATA": "C:/Users/tester/AppData/Local"}
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(paths.os, "name", "nt"), \
                mock.patch.object(Path, "home", return_value=home), \
                mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(
                paths.default_data_dir(),
                Path(env["LOCALAPPDATA"]) / paths.APP_DIR_NAME,
            )

    def test_data_dir_environment_override(self):
        with mock.patch.dict(os.environ, {"DOUYIN_EMOJI_DATA_DIR": "~/custom-data"}):
            self.assertEqual(paths.default_data_dir(), Path("~/custom-data").expanduser())

    def test_macos_prefers_chrome_then_edge(self):
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(
                [channel for channel, _label in browser_channel_candidates()],
                ["chrome", "msedge"],
            )

    def test_windows_prefers_edge_then_chrome(self):
        with mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(
                [channel for channel, _label in browser_channel_candidates()],
                ["msedge", "chrome"],
            )

    def test_open_folder_uses_platform_file_manager(self):
        target = Path("C:/example/output")
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(paths.subprocess, "Popen") as popen:
            paths.open_in_file_manager(target)
            popen.assert_called_once_with(["open", str(target)])
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(paths.os, "name", "nt"), \
                mock.patch.object(paths.os, "startfile", create=True) as startfile:
            paths.open_in_file_manager(target)
            startfile.assert_called_once_with(str(target))


if __name__ == "__main__":
    unittest.main()
