"""Read-only GitHub Releases update check.

The application only checks for a newer published release. It never downloads
or installs an update by itself; the user chooses whether to open the release
page in a browser.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Callable
import urllib.error
import urllib.request


REPO_SLUG = "beichen23/dy-chat-emoji-exporter"
LATEST_RELEASE_API = f"https://api.github.com/repos/{REPO_SLUG}/releases/latest"
LATEST_RELEASE_PAGE = f"https://github.com/{REPO_SLUG}/releases/latest"
USER_AGENT = "dy-emoji-exporter-updater"
_VERSION_RE = re.compile(r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-+].*)?$")


class UpdateError(RuntimeError):
    """The release information could not be fetched or understood."""


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    tag: str
    page_url: str
    name: str = ""
    published_at: str = ""
    notes: str = ""


def parse_version(value: str) -> tuple[int, int, int] | None:
    """Parse simple numeric versions such as ``v1.4.0`` or ``1.4``."""
    match = _VERSION_RE.match(str(value or "").strip())
    if not match:
        return None
    return tuple(int(part or 0) for part in match.groups())  # type: ignore[return-value]


def is_newer(latest: str, current: str) -> bool:
    latest_tuple = parse_version(latest)
    current_tuple = parse_version(current)
    if latest_tuple is None or current_tuple is None:
        return False
    return latest_tuple > current_tuple


def fetch_latest_release(timeout: float = 6.0) -> dict[str, Any]:
    """Fetch the latest published GitHub release without using any token."""
    request = urllib.request.Request(
        LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise UpdateError(f"无法获取更新信息：{exc}") from exc
    if not isinstance(payload, dict):
        raise UpdateError("更新信息格式不正确")
    return payload


def check_for_update(
    current_version: str,
    fetcher: Callable[[], dict[str, Any]] = fetch_latest_release,
) -> UpdateInfo | None:
    """Return the newer release, or ``None`` when already up to date."""
    try:
        payload = fetcher()
    except UpdateError:
        raise
    except Exception as exc:
        raise UpdateError(f"无法获取更新信息：{exc}") from exc
    if not isinstance(payload, dict):
        raise UpdateError("更新信息格式不正确")
    tag = str(payload.get("tag_name") or "").strip()
    if parse_version(tag) is None:
        raise UpdateError("最新发布版本号无法识别")
    if not is_newer(tag, current_version):
        return None
    page_url = str(payload.get("html_url") or "").strip()
    if not page_url.startswith("https://github.com/"):
        page_url = LATEST_RELEASE_PAGE
    return UpdateInfo(
        version=tag.lstrip("vV"),
        tag=tag,
        page_url=page_url,
        name=str(payload.get("name") or ""),
        published_at=str(payload.get("published_at") or ""),
        notes=str(payload.get("body") or ""),
    )


__all__ = [
    "LATEST_RELEASE_API",
    "LATEST_RELEASE_PAGE",
    "REPO_SLUG",
    "UpdateError",
    "UpdateInfo",
    "check_for_update",
    "fetch_latest_release",
    "is_newer",
    "parse_version",
]
