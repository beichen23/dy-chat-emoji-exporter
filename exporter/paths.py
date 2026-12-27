"""On-disk locations used by the app (overridable for tests)."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys


APP_DIR_NAME = "DyEmojiExporter"


def default_data_dir() -> Path:
    override = os.environ.get("DOUYIN_EMOJI_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
    else:
        local = os.environ.get("XDG_DATA_HOME")
        base = Path(local) if local else Path.home() / ".local" / "share"
    return base / APP_DIR_NAME


def default_output_dir() -> Path:
    override = os.environ.get("DOUYIN_EMOJI_OUTPUT_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / "Pictures" / "DyEmojiExporter"


def profile_dir(data_dir: Path | None = None) -> Path:
    return (Path(data_dir) if data_dir else default_data_dir()) / "browser-profile"


def resource_path(relative: str) -> Path:
    """Resolve a bundled data file in both source checkout and PyInstaller."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / relative
    return Path(__file__).resolve().parent.parent / relative


def open_in_file_manager(target: Path) -> None:
    """Open a folder with the platform's normal file manager."""
    location = str(Path(target))
    if sys.platform == "darwin":
        subprocess.Popen(["open", location])
    elif sys.platform == "win32":
        os.startfile(location)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", location])


__all__ = [
    "APP_DIR_NAME",
    "default_data_dir",
    "default_output_dir",
    "open_in_file_manager",
    "profile_dir",
    "resource_path",
]
