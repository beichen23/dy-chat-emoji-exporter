"""Offline unit tests for the read-only GitHub release checker."""

from __future__ import annotations

import unittest
import urllib.error
from unittest.mock import patch

from exporter.updater import (
    LATEST_RELEASE_PAGE,
    UpdateError,
    UpdateInfo,
    check_for_update,
    fetch_latest_release,
    is_newer,
    parse_version,
)


def payload(**overrides):
    body = {
        "tag_name": "v1.4.0",
        "html_url": "https://github.com/beichen23/dy-chat-emoji-exporter/releases/tag/v1.4.0",
        "name": "v1.4.0",
        "published_at": "2026-12-28T00:00:00Z",
        "body": "release notes",
    }
    body.update(overrides)
    return body


class VersionTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(parse_version("v1.4.0"), (1, 4, 0))
        self.assertEqual(parse_version("1.4"), (1, 4, 0))
        self.assertEqual(parse_version("V2"), (2, 0, 0))
        self.assertEqual(parse_version("1.4.0-rc1"), (1, 4, 0))
        for bad in ("", None, "latest", "v1.x.0", "1.2.3.4"):
            self.assertIsNone(parse_version(bad))

    def test_is_newer_only_for_higher_valid_semver(self):
        self.assertTrue(is_newer("v1.4.0", "1.3.0"))
        self.assertFalse(is_newer("v1.3.0", "1.3.0"))
        self.assertFalse(is_newer("v1.2.9", "v1.3.0"))
        self.assertFalse(is_newer("invalid", "1.3.0"))
        self.assertFalse(is_newer("v1.4.0", "invalid"))


class CheckForUpdateTests(unittest.TestCase):
    def test_newer_release_is_reported(self):
        info = check_for_update("1.3.0", fetcher=lambda: payload())
        self.assertIsInstance(info, UpdateInfo)
        self.assertEqual(info.version, "1.4.0")
        self.assertEqual(info.tag, "v1.4.0")
        self.assertEqual(info.name, "v1.4.0")
        self.assertEqual(info.notes, "release notes")
        self.assertTrue(info.page_url.endswith("/releases/tag/v1.4.0"))

    def test_same_or_older_release_returns_none(self):
        self.assertIsNone(check_for_update("1.4.0", fetcher=lambda: payload()))
        self.assertIsNone(
            check_for_update("1.4.0", fetcher=lambda: payload(tag_name="v1.3.9"))
        )

    def test_untrusted_release_url_falls_back_to_official_release_page(self):
        info = check_for_update(
            "1.3.0", fetcher=lambda: payload(html_url="https://evil.example/download")
        )
        self.assertEqual(info.page_url, LATEST_RELEASE_PAGE)

    def test_malformed_payloads_raise_update_error(self):
        for bad in ({}, {"tag_name": "latest"}, payload(tag_name=None)):
            with self.assertRaises(UpdateError):
                check_for_update("1.3.0", fetcher=lambda p=bad: p)
        with self.assertRaises(UpdateError):
            check_for_update("1.3.0", fetcher=lambda: ["not", "a", "dict"])

    def test_fetcher_failure_is_wrapped_or_preserved(self):
        with self.assertRaises(UpdateError):
            check_for_update("1.3.0", fetcher=lambda: (_ for _ in ()).throw(RuntimeError("offline")))

    def test_fetch_network_error_becomes_update_error(self):
        with patch("exporter.updater.urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(UpdateError):
                fetch_latest_release(timeout=0.01)

if __name__ == "__main__":
    unittest.main(verbosity=2)
