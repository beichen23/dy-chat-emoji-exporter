"""Headless browser checks for the chat-opening automation (no dy needed).

The mock reproduces the parts of dy's current IM markup the exporter relies
on: conversations select on mousedown, the smiley lives inside `msg-input`,
and the heart tab is the third emoji tab. It also asserts the send button is
never clicked and that the manual panel fallback still works.
"""

from __future__ import annotations

import threading
import time
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - optional when running outside the venv
    sync_playwright = None

from exporter.dy import (
    JS_CHAT_UI_STATE,
    JS_CLICK_EMOJI_BUTTON,
    JS_CLICK_FIRST_CHAT,
    JS_CLICK_HEART_TAB,
    JS_PANEL_STATE,
    _click_chat_emoji_button,
    _click_first_conversation,
    launch_headless_browser,
    wait_until_heart_favorites,
)


CHAT_HTML = r"""<!doctype html><html><head><style>
body { font-family: sans-serif; }
#conversations { width: 240px; }
[data-e2e="conversation-item"] { height: 44px; margin: 4px; background: #eef; }
#chat-body { margin-top: 20px; }
[data-e2e="msg-input"] { width: 420px; height: 80px; background: #f6f6f6; }
.messageMsgInputiconAction { width: 24px; height: 24px; display: inline-block; }
.componentsemojiemojiPanel { width: 340px; background: #fff; border: 1px solid #ccc; }
.emojiEmojisModalTabsubTab { display: inline-block; width: 60px; height: 28px; }
.componentsemojitabPanel { height: 180px; width: 320px; display: flex; flex-wrap: wrap; }
.emojiEmojiItememojiItem { width: 75px; height: 75px; }
</style></head><body>
<div id="conversations">
  <div data-e2e="conversation-item" onmousedown="eventLog('chat'); openChat()">Alice</div>
  <div data-e2e="conversation-item" onmousedown="eventLog('chat2'); openChat()">Bob</div>
</div>
<div id="chat-body"></div>
<div id="manual-area"></div>
<script>
window.__events = [];
window.__sent = 0;
function eventLog(name) { window.__events.push(name); }
function tile(key) {
  return '<div class="emojiEmojiItememojiItem"><div class="emojiEmojiItemimgBox">' +
    '<img style="width:70px;height:70px" src="https://p3.douyinpic.com/im-emoticon/' +
    key + '~tplv-dy.webp"></div></div>';
}
function setActive(idx) {
  const tabs = [...document.querySelectorAll('.emojiEmojisModalTabsubTab')];
  tabs.forEach((t, i) => {
    t.className = 'emojiEmojisModalTabsubTab' +
      (i === idx ? ' emojiEmojisModalTabactiveLight' : '');
  });
}
function heartClicked() {
  eventLog('heart');
  setActive(2);
  const list = document.getElementById('list');
  list.innerHTML = tile('aaaaaaaaaaaaaaaaaaaaaaaa') +
    tile('bbbbbbbbbbbbbbbbbbbbbbbb');
}
function openEmoji() {
  eventLog('emoji');
  if (document.querySelector('.componentsemojiemojiPanel')) return;
  document.getElementById('chat-body').insertAdjacentHTML('beforeend',
    '<div class="componentsemojiemojiPanel">' +
    '<div class="emojiEmojisModalTab">' +
    '<div class="emojiEmojisModalTabsubTab emojiEmojisModalTabactiveLight">互动</div>' +
    '<div class="emojiEmojisModalTabsubTab">小表情</div>' +
    '<div class="emojiEmojisModalTabsubTab" onclick="heartClicked()">爱心</div>' +
    '<div class="emojiEmojisModalTabsubTab">GIF</div></div>' +
    '<div class="componentsemojitabPanel" id="list" style="height:180px;width:300px;' +
    'overflow-y:auto;display:flex;flex-wrap:wrap;align-content:flex-start"></div></div>');
}
function openChat() {
  eventLog('open-chat');
  document.getElementById('chat-body').innerHTML =
    '<div data-e2e="msg-input" class="messageMsgInputcontainer">' +
      '<textarea style="width:200px;height:40px"></textarea>' +
      '<div class="messageMsgInputinputAction">' +
        '<svg class="messageMsgInputiconAction" viewBox="0 0 24 24" onclick="openEmoji()">' +
          '<circle cx="12" cy="12" r="10" fill="none" stroke="black"/>' +
          '<circle cx="8" cy="9" r="1"/><circle cx="16" cy="9" r="1"/>' +
          '<path d="M7 15 Q12 19 17 15" fill="none" stroke="black"/>' +
        '</svg>' +
        '<button class="messageMsgInputpublishBtn" onclick="window.__sent++">发送</button>' +
      '</div>' +
    '</div>';
}
function openManualPanel() {
  document.getElementById('manual-area').innerHTML =
    '<div class="componentsemojiemojiPanel">' +
    '<div class="emojiEmojisModalTab">' +
    '<div class="emojiEmojisModalTabsubTab emojiEmojisModalTabactiveLight">互动</div>' +
    '<div class="emojiEmojisModalTabsubTab">小表情</div>' +
    '<div class="emojiEmojisModalTabsubTab" onclick="heartClicked()">爱心</div>' +
    '<div class="emojiEmojisModalTabsubTab">GIF</div></div>' +
    '<div class="componentsemojitabPanel" id="list" style="height:180px;width:300px;' +
    'overflow-y:auto;display:flex;flex-wrap:wrap;align-content:flex-start"></div></div>';
}
</script></body></html>"""


@unittest.skipIf(sync_playwright is None, "Playwright is not installed in this Python")
class ChatUiAutomationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        try:
            cls.browser, cls.browser_label = launch_headless_browser(cls.pw)
        except Exception as exc:  # pragma: no cover - machine without Edge
            cls.pw.stop()
            raise unittest.SkipTest(f"Chrome/Edge headless unavailable: {exc}") from exc

    @classmethod
    def tearDownClass(cls):
        try:
            cls.browser.close()
        finally:
            cls.pw.stop()

    def test_auto_opens_first_chat_and_smiley_then_switches_to_heart(self):
        page = self.browser.new_page(viewport={"width": 1000, "height": 800})
        try:
            page.set_content(CHAT_HTML)
            before = page.evaluate(JS_CHAT_UI_STATE)
            self.assertEqual(before["conversationCount"], 2)
            self.assertFalse(before["hasMessageInput"])
            self.assertFalse(before["hasEmojiButton"])
            self.assertFalse(before["panelOpen"])

            cancel = threading.Event()
            emitted = []
            logs = []
            started = time.monotonic()
            page = wait_until_heart_favorites(
                self.browser, page, cancel, logs.append, emitted.append,
                timeout=25,
            )
            elapsed = time.monotonic() - started

            active = page.evaluate(JS_PANEL_STATE)
            self.assertTrue(active["panel"])
            self.assertTrue(active["heartActive"])
            self.assertEqual(active["itemCount"], 2)
            self.assertLess(elapsed, 15.0, logs)
            events = page.evaluate("window.__events")
            self.assertEqual(events[:3], ["chat", "open-chat", "emoji"])
            self.assertIn("heart", events[3:])
            # No message was sent, and the second chat was never opened.
            self.assertEqual(page.evaluate("window.__sent"), 0)
            self.assertNotIn("chat2", events)
            self.assertTrue(any("自动打开" in line or "自动点击" in line for line in logs), logs)
        finally:
            page.close()

    def test_manual_panel_fallback_still_works_without_chat_ui(self):
        page = self.browser.new_page(viewport={"width": 1000, "height": 800})
        try:
            page.set_content(CHAT_HTML)
            page.evaluate("document.getElementById('conversations').remove()")
            page.evaluate("openManualPanel()")
            self.assertTrue(page.evaluate(JS_PANEL_STATE)["panel"])
            page.click(".emojiEmojisModalTabsubTab:nth-child(3)")
            page.evaluate("setActive(0)")  # exporter must switch back to heart
            self.assertFalse(page.evaluate(JS_PANEL_STATE)["heartActive"])
            cancel = threading.Event()
            page = wait_until_heart_favorites(
                self.browser, page, cancel, lambda _s: None, lambda _m: None,
                timeout=20,
            )
            state = page.evaluate(JS_PANEL_STATE)
            self.assertTrue(state["heartActive"])
            self.assertEqual(state["itemCount"], 2)
            self.assertEqual(page.evaluate("window.__sent"), 0)
        finally:
            page.close()

    def test_js_dispatch_fallbacks_use_real_mousedown_and_click_handlers(self):
        page = self.browser.new_page(viewport={"width": 1000, "height": 800})
        try:
            page.set_content(CHAT_HTML)
            self.assertTrue(page.evaluate(JS_CLICK_FIRST_CHAT)["clicked"])
            self.assertEqual(
                page.evaluate("window.__events"), ["chat", "open-chat"]
            )
            self.assertTrue(page.evaluate(JS_CHAT_UI_STATE)["hasEmojiButton"])
            self.assertTrue(page.evaluate(JS_CLICK_EMOJI_BUTTON)["clicked"])
            self.assertIn("emoji", page.evaluate("window.__events"))
            self.assertTrue(page.evaluate(JS_CLICK_HEART_TAB)["clicked"])
            state = page.evaluate(JS_PANEL_STATE)
            self.assertTrue(state["heartActive"])
            self.assertEqual(state["itemCount"], 2)
            self.assertEqual(page.evaluate("window.__sent"), 0)
        finally:
            page.close()

    def test_timed_out_click_fallbacks_do_not_repeat_an_already_handled_click(self):
        class Locator:
            class First:
                @staticmethod
                def click(**kwargs):
                    raise RuntimeError("click timed out after mousedown")

            first = First()

        class PartiallyTimedOutPage:
            def __init__(self, state):
                self.state = state
                self.evaluated = []

            def locator(self, selector):
                return Locator()

            def evaluate(self, script):
                self.evaluated.append(script)
                return self.state

        chat_page = PartiallyTimedOutPage(
            {"hasMessageInput": True, "panelOpen": False,
             "conversationCount": 2, "hasEmojiButton": False}
        )
        self.assertTrue(_click_first_conversation(chat_page))
        self.assertEqual(chat_page.evaluated, [JS_CHAT_UI_STATE])

        emoji_page = PartiallyTimedOutPage({"panel": True})
        self.assertTrue(_click_chat_emoji_button(emoji_page))
        self.assertEqual(emoji_page.evaluated, [JS_PANEL_STATE])


if __name__ == "__main__":
    unittest.main()
