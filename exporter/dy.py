"""Headed browser automation for dy chat-favorites emoji.

The application only drives the browser window that *it* opens. It never moves
the system mouse/keyboard and never sends messages. Flow:

    launch persistent Edge/Chrome window
    -> user scans the QR code (or an existing login profile is reused)
    -> open dy's chat page, click the first visible conversation, then
       click the smiley/emoji icon next to the message box
    -> the app switches the emoji panel to its third tab, the heart tab
       (getfavourite), then reads only that tab's stickers
    -> auto-scroll the panel and collect unique sticker image URLs

Frontend facts confirmed from dy's current IM bundle (build 1.0.0.1367):
tab order is Interactive(0), Small(1), Custom/heart(2), Gif(3). The heart tab
renders `.emojiEmojiItememojiItem` tiles inside `.componentsemojiemojiPanel`;
the scroll container is `.componentsemojitabPanel`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
import sys
import time
from typing import Any, Callable, Iterable


DY_HOME = "https://www.douyin.com/"
DY_CHAT = "https://www.douyin.com/chat"
LOGIN_COOKIE_NAMES = ("sessionid", "sessionid_ss", "sid_tt")
LOGIN_WAIT_SECONDS = 20 * 60
MANUAL_PANEL_WAIT_SECONDS = 20 * 60
EMPTY_CONFIRM_SECONDS = 8.0
AUTO_HINT_DELAY_SECONDS = 8.0
AUTO_UI_RETRY_SECONDS = 1.2
AUTO_CHAT_RETRY_SECONDS = 2.0
COLLECT_MAX_ROUNDS = 500
COLLECT_WAIT_MS = 750
COLLECT_STABLE_ROUNDS = 4


class CollectionCancelled(Exception):
    pass


class BrowserUnavailable(RuntimeError):
    pass


class DyCollectionError(RuntimeError):
    pass


@dataclass
class StickerItem:
    key: str
    url: str
    order: int
    animated_hint: bool = False
    width: int = 0
    height: int = 0
    alt: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CollectionResult:
    items: list[StickerItem]
    complete: bool
    rounds: int
    message: str = ""


# ---------------------------------------------------------------------------
# In-page helpers. All clicks happen inside the browser window launched by
# this app; this is ordinary web-page navigation, not operating-system input.
# ---------------------------------------------------------------------------

_JS_HELPERS = r"""
const __de = {
  visible(el) {
    if (!el) return false;
    const style = getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  },
  rawImgUrl(img) {
    if (!img) return "";
    let raw = img.currentSrc || img.getAttribute("src") ||
      img.getAttribute("data-src") || img.getAttribute("data-original") ||
      img.getAttribute("data-lazy-src") || "";
    if (!raw || raw.startsWith("data:") || raw.startsWith("blob:")) return "";
    return raw;
  },
  absUrl(raw) {
    try {
      const u = new URL(raw, location.href);
      if (!["http:", "https:"].includes(u.protocol)) return null;
      return u;
    } catch (e) { return null; }
  },
  keyInfo(raw) {
    const u = this.absUrl(raw);
    if (!u) return null;
    const fullPath = u.pathname || "";
    // CDN transformation tokens follow "~"; the path before it identifies
    // the same original sticker for animated and static variants.
    const basePath = fullPath.split("~")[0] || fullPath;
    if (!basePath || basePath === "/") return null;
    const key = u.hostname + basePath;
    return {key, url: raw, animated: /\.(awebp|gif)$/i.test(fullPath)};
  },
  findPanel() {
    const panels = [...document.querySelectorAll(".componentsemojiemojiPanel")];
    for (let i = panels.length - 1; i >= 0; i--) {
      const p = panels[i];
      if (this.visible(p)) return p;
    }
    return null;
  },
  getScroller(scope) {
    if (!scope) return null;
    return scope.querySelector(".componentsemojitabPanel") ||
      document.querySelector(".componentsemojitabPanel");
  },
  getTabs(panel) {
    if (!panel) return [];
    return [...panel.querySelectorAll(".emojiEmojisModalTabsubTab")].filter(
      (t) => this.visible(t)
    );
  },
  activeTabIndex(tabs) {
    for (let i = 0; i < tabs.length; i++) {
      const c = tabs[i].className || "";
      if (/emojiEmojisModalTabactive(?:Light|Dark)/.test(c)) return i;
    }
    return -1;
  },
  scrollInfo(scope) {
    const sc = this.getScroller(scope);
    if (!sc) return {mode: "none", scrollTop: 0, scrollHeight: 0,
      clientHeight: 0, atBottom: false, percent: 0};
    const top = sc.scrollTop || 0;
    const height = sc.scrollHeight || 0;
    const client = sc.clientHeight || 0;
    return {
      mode: "element", scrollTop: top, scrollHeight: height,
      clientHeight: client,
      atBottom: top + client >= height - 6,
      percent: height > client ? Math.min(100, Math.round(100 * top / (height - client))) : 100
    };
  },
  conversationItems() {
    return [...document.querySelectorAll('[data-e2e="conversation-item"]')]
      .filter((el) => this.visible(el));
  },
  messageInput() {
    const inputs = [...document.querySelectorAll('[data-e2e="msg-input"]')]
      .filter((el) => this.visible(el));
    for (const input of inputs) {
      const icons = [...input.querySelectorAll(".messageMsgInputiconAction")];
      if (icons.some((icon) => this.visible(icon))) return input;
    }
    return inputs[0] || null;
  },
  emojiButton() {
    const input = this.messageInput();
    if (!input) return null;
    const icons = [...input.querySelectorAll(".messageMsgInputiconAction")]
      .filter((icon) => this.visible(icon));
    return icons[0] || null;
  }
};
"""

JS_FIND_SCOPE = "() => {\n" + _JS_HELPERS + "\nreturn !!__de.findPanel();\n}"

# The third tab is rb.Custom ("heart" favorites) in the current dy web IM.
# Inspect this state periodically. We only return success when the heart tab is
# active and has rendered at least one sticker.
JS_PANEL_STATE = "() => {\n" + _JS_HELPERS + r"""
const panel = __de.findPanel();
if (!panel) return {panel: false, tabCount: 0, activeIndex: -1,
  heartActive: false, itemCount: 0, emptyVisible: false};
const tabs = __de.getTabs(panel);
const activeIndex = __de.activeTabIndex(tabs);
const itemRoots = [...panel.querySelectorAll(".emojiEmojiItememojiItem")];
let itemCount = 0;
for (const root of itemRoots) {
  const img = root.querySelector(".emojiEmojiItemimgBox img") || root.querySelector("img");
  if (!img) continue;
  if (!__de.keyInfo(__de.rawImgUrl(img))) continue;
  itemCount++;
}
const empty = panel.querySelector(".emojiCustomEmojiempty");
return {
  panel: true, tabCount: tabs.length, activeIndex,
  heartActive: activeIndex === 2,
  itemCount,
  emptyVisible: !!(empty && __de.visible(empty))
};
}"""

JS_CLICK_HEART_TAB = "() => {\n" + _JS_HELPERS + r"""
const panel = __de.findPanel();
if (!panel) return {clicked: false, reason: "no-panel"};
const tabs = __de.getTabs(panel);
if (tabs.length < 3) return {clicked: false, reason: "too-few-tabs", tabCount: tabs.length};
const activeIndex = __de.activeTabIndex(tabs);
if (activeIndex === 2) return {clicked: false, already: true, tabCount: tabs.length};
tabs[2].click();
return {clicked: true, tabCount: tabs.length, activeBefore: activeIndex};
}"""

# Current dy web IM chat UI (verified in the installed frontend bundle):
#   conversation row: [data-e2e="conversation-item"], selection on mousedown
#   message input:    [data-e2e="msg-input"]
#   smiley icon:      .messageMsgInputiconAction (inside that input, no label)
# The send button (.messageMsgInputpublishBtn) is deliberately never touched.
JS_CHAT_UI_STATE = "() => {\n" + _JS_HELPERS + r"""
return {
  conversationCount: __de.conversationItems().length,
  hasMessageInput: !!__de.messageInput(),
  hasEmojiButton: !!__de.emojiButton(),
  panelOpen: !!__de.findPanel()
};
}"""

# Fallback used only when Playwright's real mouse click could not be delivered.
# dy selects a conversation through React's onMouseDown handler, so unlike
# a bare el.click() this dispatches a left-button mousedown as a real user would.
JS_CLICK_FIRST_CHAT = "() => {\n" + _JS_HELPERS + r"""
const items = __de.conversationItems();
if (!items.length) return {clicked: false, reason: "no-chat"};
const el = items[0];
const base = {bubbles: true, cancelable: true, view: window, button: 0};
el.dispatchEvent(new MouseEvent("mousedown", {...base, buttons: 1}));
el.dispatchEvent(new MouseEvent("mouseup", {...base, buttons: 0}));
return {clicked: true, conversationCount: items.length};
}"""

JS_CLICK_EMOJI_BUTTON = "() => {\n" + _JS_HELPERS + r"""
const btn = __de.emojiButton();
if (!btn) return {clicked: false, reason: "no-button"};
btn.dispatchEvent(new MouseEvent("click", {
  bubbles: true, cancelable: true, view: window, button: 0
}));
return {clicked: true};
}"""

JS_RESET_TOP = "() => {\n" + _JS_HELPERS + r"""
const panel = __de.findPanel();
if (!panel) return {found: false, scroll: null};
const sc = __de.getScroller(panel);
if (sc) sc.scrollTop = 0;
return {found: true, scroll: __de.scrollInfo(panel)};
}"""

JS_SCROLL_STEP = "() => {\n" + _JS_HELPERS + r"""
const panel = __de.findPanel();
if (!panel) return {found: false, scroll: null};
const before = __de.scrollInfo(panel);
const sc = __de.getScroller(panel);
if (sc) {
  const delta = Math.max(210, Math.floor(before.clientHeight * 0.82));
  sc.scrollTop = Math.min(sc.scrollHeight, (sc.scrollTop || 0) + delta);
}
return {found: true, scroll: __de.scrollInfo(panel)};
}"""

JS_COLLECT = "() => {\n" + _JS_HELPERS + r"""
const panel = __de.findPanel();
if (!panel) return {found: false, count: 0, items: [], scroll: null};
const items = [];
const seen = new Set();
const roots = [...panel.querySelectorAll(".emojiEmojiItememojiItem")];
for (const root of roots) {
  // Only the heart-favorites grid inside the visible emoji panel. The preview
  // popover is rendered in a separate portal and is not part of these roots.
  const img = root.querySelector(".emojiEmojiItemimgBox img") || root.querySelector("img");
  if (!img) continue;
  const raw = __de.rawImgUrl(img);
  const info = __de.keyInfo(raw);
  if (!info || seen.has(info.key)) continue;
  seen.add(info.key);
  const r = img.getBoundingClientRect();
  items.push({
    key: info.key,
    url: raw,
    animated_hint: info.animated,
    width: img.naturalWidth || img.width || Math.round(r.width) || 0,
    height: img.naturalHeight || img.height || Math.round(r.height) || 0,
    alt: (img.getAttribute("alt") || img.getAttribute("title") || "").slice(0, 200)
  });
}
return {
  found: true,
  count: roots.length,
  items,
  scroll: __de.scrollInfo(panel)
};
}"""

JS_SHOW_LOGIN_DIALOG = "() => {\n" + _JS_HELPERS + r"""
const buttons = [...document.querySelectorAll('button,a,[role="button"]')];
const top = window.innerHeight * 0.25;
for (const el of buttons) {
  if (!__de.visible(el)) continue;
  const r = el.getBoundingClientRect();
  if (r.top > top) continue;
  const t = (el.innerText || "").trim();
  if (t === "登录" || t === "立即登录") { el.click(); return true; }
}
return false;
}"""


def _safe_eval(page: Any, script: str, arg: Any = None) -> Any:
    if arg is None:
        return page.evaluate(script)
    return page.evaluate(script, arg)


def context_has_login(context: Any) -> bool:
    try:
        cookies = context.cookies()
    except Exception:
        return False
    for c in cookies:
        name = str(c.get("name") or "")
        if name in LOGIN_COOKIE_NAMES and str(c.get("value") or ""):
            return True
    return False


def browser_channel_candidates() -> tuple[tuple[str, str], ...]:
    """Installed browser channels to try, in the best order for this OS."""
    if sys.platform == "darwin":
        return (("chrome", "Google Chrome"), ("msedge", "Microsoft Edge"))
    return (("msedge", "Microsoft Edge"), ("chrome", "Google Chrome"))


def launch_headless_browser(pw: Any) -> tuple[Any, str]:
    """Launch an installed browser for the self-test (no bundled browser)."""
    errors: list[str] = []
    for channel, label in browser_channel_candidates():
        try:
            return pw.chromium.launch(channel=channel, headless=True), label
        except Exception as exc:
            errors.append(f"{channel}: {type(exc).__name__}: {str(exc).splitlines()[0][:180]}")
    raise BrowserUnavailable(
        "未找到可用的 Google Chrome 或 Microsoft Edge。"
        "请先安装其中一个浏览器，再重新运行自检。\n" + "\n".join(errors)
    )


def launch_browser(pw: Any, profile_dir: str, log: Callable[[str], None]) -> Any:
    """Launch the app's own persistent headed browser."""
    errors: list[str] = []
    for channel, label in browser_channel_candidates():
        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=profile_dir,
                channel=channel,
                headless=False,
                viewport={"width": 1400, "height": 900},
                locale="zh-CN",
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-first-run",
                ],
                timeout=60_000,
            )
            log(f"已启动本机 {label}")
            try:
                if not ctx.pages:
                    ctx.new_page()
                ctx.pages[0].bring_to_front()
            except Exception:
                pass
            return ctx
        except Exception as exc:
            errors.append(f"{channel}: {type(exc).__name__}: {str(exc).splitlines()[0][:180]}")
    raise BrowserUnavailable(
        "未找到可用的 Google Chrome 或 Microsoft Edge。"
        "请先安装其中一个浏览器，再重新打开本程序。\n" + "\n".join(errors)
    )


def _current_page(context: Any) -> Any:
    pages = [p for p in context.pages if not p.is_closed()]
    if not pages:
        return context.new_page()
    # Prefer a dy tab if more than one exists.
    for p in reversed(pages):
        try:
            if "douyin.com" in p.url:
                return p
        except Exception:
            continue
    return pages[-1]


def show_login_dialog_if_needed(page: Any) -> bool:
    try:
        return bool(page.evaluate(JS_SHOW_LOGIN_DIALOG))
    except Exception:
        return False


def wait_for_login(
    context: Any,
    page: Any,
    cancel_event: Any,
    log: Callable[[str], None],
    emit: Callable[[dict[str, Any]], None],
    *,
    timeout: float = LOGIN_WAIT_SECONDS,
) -> None:
    """Wait until the persistent browser has a dy login session cookie."""
    started = time.monotonic()
    deadline = started + timeout
    attempt_at = started + 3.5
    cta_done = False
    last_log = 0.0
    while time.monotonic() < deadline:
        if cancel_event.is_set():
            raise CollectionCancelled()
        if context_has_login(context):
            log("已检测到dy登录状态。")
            emit({"type": "login", "state": "ok"})
            return
        try:
            if page.is_closed():
                page = _current_page(context)
            current = _current_page(context)
            if current is not page and "douyin.com" in (current.url or ""):
                page = current
        except Exception:
            pass
        now = time.monotonic()
        if not cta_done and now >= attempt_at:
            show_login_dialog_if_needed(page)
            cta_done = True
        if now - last_log >= 20:
            log("等待扫码登录：请在弹出的浏览器窗口用dy App 扫码（已有登录记录会自动跳过）。")
            emit({"type": "login", "state": "waiting"})
            last_log = now
        cancel_event.wait(0.6)
    raise DyCollectionError("等待扫码登录超时。请重试，并在浏览器窗口中完成扫码。")


def _navigate(page: Any, url: str, log: Callable[[str], None]) -> None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    except PlaywrightTimeoutError as exc:
        # Sometimes the page is usable even though one subresource hangs. Check
        # that the document is actually there before failing the whole export.
        try:
            if not page.url or not page.evaluate("() => document.body !== null"):
                raise
            log("页面加载较慢，但主体已显示，继续等待。")
        except Exception:
            raise DyCollectionError(
                "打开dy页面超时。请检查网络连接后重试。"
            ) from exc
    except Exception as exc:
        raise DyCollectionError(f"无法打开dy页面：{exc}") from exc


def open_chat_page(
    context: Any,
    page: Any,
    cancel_event: Any,
    log: Callable[[str], None],
    emit: Callable[[dict[str, Any]], None],
) -> Any:
    """Go to the messages page; the following step opens its first chat."""
    if page.is_closed():
        page = _current_page(context)
    if cancel_event.is_set():
        raise CollectionCancelled()
    emit({
        "type": "phase",
        "phase": "prepare",
        "text": "正在进入dy消息页，将自动打开第一个聊天和表情图标…",
    })
    _navigate(page, DY_CHAT, log)
    # Give client-side routing / chat data a moment. Keep checking for an
    # unexpected login redirect for a short period.
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if cancel_event.is_set():
            raise CollectionCancelled()
        if page.is_closed():
            raise DyCollectionError("浏览器窗口已被关闭。请重新点击开始。")
        cancel_event.wait(0.5)
    try:
        log(f"已进入消息页面（当前地址：{page.url}）。")
    except Exception:
        pass
    if not context_has_login(context):
        raise DyCollectionError(
            "登录状态已失效。请在弹出的浏览器窗口中重新登录dy后，再点击开始。"
        )
    return page


def _click_first_conversation(page: Any) -> bool:
    """Open the first visible chat. Never touches its messages or send button."""
    try:
        page.locator('[data-e2e="conversation-item"]:visible').first.click(
            timeout=2500
        )
        return True
    except Exception:
        # Playwright may time out after its mousedown already reached the
        # conversation row. The row opens the chat from mousedown, so check
        # first and do not dispatch a second click to another conversation.
        try:
            state = page.evaluate(JS_CHAT_UI_STATE)
            if isinstance(state, dict) and (
                state.get("hasMessageInput") or state.get("panelOpen")
            ):
                return True
        except Exception:
            pass
    try:
        result = page.evaluate(JS_CLICK_FIRST_CHAT)
    except Exception:
        return False
    return isinstance(result, dict) and bool(result.get("clicked"))


def _click_chat_emoji_button(page: Any) -> bool:
    """Click the smiley icon inside this app's chat input (never the send key)."""
    try:
        page.locator(
            '[data-e2e="msg-input"] .messageMsgInputiconAction:visible'
        ).first.click(timeout=2500)
        return True
    except Exception:
        # A click can also time out after the page already handled it. Avoid
        # toggling the smiley panel closed with a second dispatch.
        try:
            state = page.evaluate(JS_PANEL_STATE)
            if isinstance(state, dict) and state.get("panel"):
                return True
        except Exception:
            pass
    try:
        result = page.evaluate(JS_CLICK_EMOJI_BUTTON)
    except Exception:
        return False
    return isinstance(result, dict) and bool(result.get("clicked"))


def wait_until_heart_favorites(
    context: Any,
    page: Any,
    cancel_event: Any,
    log: Callable[[str], None],
    emit: Callable[[dict[str, Any]], None],
    *,
    timeout: float = MANUAL_PANEL_WAIT_SECONDS,
) -> Any:
    """Automatically open the first chat and its emoji panel, then the heart tab.

    When a chat list and message input are present, the app opens the first
    visible conversation, clicks the smiley icon next to the input, and then
    clicks the heart tab (index 2). No message is ever sent. If dy changes
    its UI, the existing manual fallback still works: the user may open any
    chat and the smiley panel themselves. Return once the heart tab is active
    and has rendered at least one sticker.
    """
    started = time.monotonic()
    deadline = started + timeout
    hinted = False
    last_log = started
    next_click_try = 0.0
    next_ui_try = 0.0
    heart_active_since: float | None = None
    click_logged = 0
    auto_chat_clicks = 0
    auto_icon_clicks = 0
    while True:
        if cancel_event.is_set():
            raise CollectionCancelled()
        if page.is_closed():
            try:
                page = _current_page(context)
            except Exception:
                raise DyCollectionError("浏览器窗口已被关闭。请重新点击开始。")
            if page.is_closed():
                raise DyCollectionError("浏览器窗口已被关闭。请重新点击开始。")

        now = time.monotonic()
        try:
            state = page.evaluate(JS_PANEL_STATE)
        except Exception as exc:
            if page.is_closed():
                raise DyCollectionError("浏览器窗口已被关闭。请重新点击开始。") from exc
            state = {}
        if not isinstance(state, dict):
            state = {}

        if state.get("panel"):
            if state.get("heartActive"):
                if heart_active_since is None:
                    heart_active_since = now
                    log("已切到聊天表情面板的「爱心收藏」标签。")
                    emit({
                        "type": "phase",
                        "phase": "collect",
                        "text": "正在读取聊天表情收藏，请稍候…",
                    })
                count = int(state.get("itemCount") or 0)
                if count > 0:
                    log("已找到爱心收藏表情，开始自动滚动读取全部列表。")
                    emit({"type": "panel", "state": "found", "count": count})
                    return page
                # The custom-list component briefly renders its empty state
                # while the signed API request is still in flight. Wait a few
                # seconds before deciding that the favorites list is truly empty.
                if (bool(state.get("emptyVisible"))
                        and now - heart_active_since >= EMPTY_CONFIRM_SECONDS):
                    text = (
                        "这个账号的聊天表情收藏（爱心）里暂时没有表情。"
                        "请先在dy聊天表情面板中收藏几个，再重新点击开始。"
                    )
                    log(text)
                    raise DyCollectionError(text)
            else:
                heart_active_since = None
                if now >= next_click_try:
                    next_click_try = now + 1.4
                    try:
                        clicked = page.evaluate(JS_CLICK_HEART_TAB)
                    except Exception:
                        clicked = None
                    if isinstance(clicked, dict) and clicked.get("clicked"):
                        click_logged += 1
                        if click_logged == 1 or click_logged % 10 == 0:
                            log("已找到表情面板，正在自动切换到「爱心收藏」标签…")
                    elif isinstance(clicked, dict) and clicked.get("reason") == "too-few-tabs":
                        if now - last_log >= 10:
                            log("表情面板还在加载标签，继续等待…")
        else:
            heart_active_since = None
            if now >= next_ui_try:
                try:
                    ui_state = page.evaluate(JS_CHAT_UI_STATE)
                except Exception as exc:
                    if page.is_closed():
                        raise DyCollectionError("浏览器窗口已被关闭。请重新点击开始。") from exc
                    ui_state = {}
                if not isinstance(ui_state, dict):
                    ui_state = {}
                if ui_state.get("panelOpen"):
                    # A panel appeared between the two reads; the next round
                    # handles its tabs through JS_PANEL_STATE.
                    next_ui_try = now + AUTO_UI_RETRY_SECONDS
                elif ui_state.get("hasEmojiButton"):
                    next_ui_try = now + AUTO_UI_RETRY_SECONDS
                    if _click_chat_emoji_button(page):
                        auto_icon_clicks += 1
                        if auto_icon_clicks == 1 or auto_icon_clicks % 10 == 0:
                            log("已自动点击聊天表情（笑脸）图标，正在等待表情面板…")
                elif ui_state.get("hasMessageInput"):
                    # The chat is open; give the input row a moment to render
                    # its smiley icon. Do not click another conversation.
                    next_ui_try = now + AUTO_UI_RETRY_SECONDS
                elif int(ui_state.get("conversationCount") or 0) > 0:
                    next_ui_try = now + AUTO_CHAT_RETRY_SECONDS
                    if _click_first_conversation(page):
                        auto_chat_clicks += 1
                        if auto_chat_clicks == 1 or auto_chat_clicks % 5 == 0:
                            log("正在自动打开消息列表里的第一个聊天…")
                else:
                    next_ui_try = now + AUTO_UI_RETRY_SECONDS

        if not hinted and now - started >= AUTO_HINT_DELAY_SECONDS:
            hinted = True
            text = (
                "自动打开聊天表情还没成功。如果页面加载较慢请稍等，也可以手动在浏览器中"
                "点开任意一个人的聊天，再点输入框旁的「表情」（笑脸）图标；不需要发送消息，"
                "程序会继续自动切到爱心收藏。"
            )
            log(text)
            emit({"type": "hint", "text": text})
        if now - last_log >= 15:
            last_log = now
            log(
                "仍在等待聊天表情面板；程序会自动打开列表里的第一个聊天并点击笑脸图标。"
                "也可手动打开任意聊天和表情面板（可点击“取消”终止）。"
            )
        if now >= deadline:
            raise DyCollectionError(
                "没有检测到聊天表情面板。请确认已登录dy并打开消息页面；"
                "程序会自动点开第一个聊天和表情（笑脸）图标。"
                "如果dy页面结构变化导致未能自动打开，请手动在浏览器中打开："
                "消息 → 任意一个人的聊天 → 输入框旁的表情（笑脸）图标，然后重试。"
            )
        cancel_event.wait(0.65)


def _merge_items(
    store: dict[str, StickerItem], incoming: Iterable[dict[str, Any]]
) -> int:
    added = 0
    for raw in incoming:
        key = str(raw.get("key") or "").strip()
        url = str(raw.get("url") or "").strip()
        if not key or not url:
            continue
        item = StickerItem(
            key=key,
            url=url,
            order=len(store),
            animated_hint=bool(raw.get("animated_hint")),
            width=int(raw.get("width") or 0),
            height=int(raw.get("height") or 0),
            alt=str(raw.get("alt") or "")[:200],
        )
        old = store.get(key)
        if old is None:
            store[key] = item
            added += 1
        elif item.animated_hint and not old.animated_hint:
            # Prefer the animated CDN URL if both a poster and animation URL
            # were observed for the same sticker.
            old.url = item.url
            old.animated_hint = True
    return added


def collect_emoji_items(
    page: Any,
    cancel_event: Any,
    log: Callable[[str], None],
    emit: Callable[[dict[str, Any]], None],
    *,
    max_rounds: int = COLLECT_MAX_ROUNDS,
    wait_ms: int = COLLECT_WAIT_MS,
) -> CollectionResult:
    """Scroll the open heart-favorites panel and gather unique image URLs.

    This must only be called after ``wait_until_heart_favorites`` confirms the
    heart tab is active. It reads items only from the visible emoji panel and
    never clicks sticker tiles (clicking a sticker would send it to the chat).
    """
    store: dict[str, StickerItem] = {}
    try:
        page.evaluate(JS_RESET_TOP)
    except Exception:
        pass
    cancel_event.wait(0.8)
    stable = 0
    previous_total = 0
    previous_height = 0
    last_progress_emit = 0.0
    last_scroll: dict[str, Any] | None = None
    complete = False
    rounds = 0
    for rounds in range(1, max_rounds + 1):
        if cancel_event.is_set():
            raise CollectionCancelled()
        try:
            snapshot = page.evaluate(JS_COLLECT)
        except Exception as exc:
            if page.is_closed():
                raise DyCollectionError("浏览器窗口已被关闭。请重新点击开始。")
            raise DyCollectionError(f"读取爱心收藏列表失败：{exc}") from exc
        if not isinstance(snapshot, dict) or not snapshot.get("found"):
            raise DyCollectionError(
                "聊天表情面板似乎已关闭。请重新点击开始，并在浏览器中重新打开"
                "任意聊天 → 表情 → 爱心收藏。"
            )
        added = _merge_items(store, snapshot.get("items") or [])
        total = len(store)
        scroll = snapshot.get("scroll") or {}
        if added:
            log(f"已读取 {total} 个爱心收藏表情…")
            emit({"type": "collected", "count": total})
        try:
            step = page.evaluate(JS_SCROLL_STEP) or {}
            scroll = step.get("scroll") or scroll
        except Exception:
            pass
        last_scroll = scroll if isinstance(scroll, dict) else None
        height = int((last_scroll or {}).get("scrollHeight") or 0)
        at_bottom = bool((last_scroll or {}).get("atBottom"))
        if at_bottom and total == previous_total and height == previous_height:
            stable += 1
        else:
            stable = 0
        previous_total = total
        previous_height = height
        now = time.monotonic()
        if now - last_progress_emit >= 0.8:
            last_progress_emit = now
            pct = int((last_scroll or {}).get("percent") or 0)
            emit({
                "type": "collect_progress",
                "count": total,
                "round": rounds,
                "percent": pct,
                "text": f"正在滚动加载爱心收藏：已发现 {total} 个（页面进度约 {pct}%）",
            })
        if stable >= COLLECT_STABLE_ROUNDS:
            complete = True
            break
        cancel_event.wait(wait_ms / 1000.0)

    # After reaching the bottom, make sure a few extra snapshots were included
    # in the stable check. Return to the top so the beginning is visible again.
    try:
        page.evaluate(JS_RESET_TOP)
    except Exception:
        pass
    items = sorted(store.values(), key=lambda x: x.order)
    if not items:
        message = (
            "已找到爱心收藏面板，但没有发现可下载的表情图片。"
            "请确认爱心收藏不是空的；如果页面确实有表情，请反馈页面结构以便适配。"
        )
        raise DyCollectionError(message)
    message = ""
    if not complete:
        message = f"已达到最大滚动次数 {max_rounds} 轮，列表可能没有完全加载。"
        log("提示：" + message)
    return CollectionResult(items=items, complete=complete, rounds=rounds, message=message)


def is_probable_dy_url(url: str) -> bool:
    return bool(re.match(r"^https?://([a-z0-9-]+\.)*douyinpic\.com/", url, re.I))


__all__ = [
    "BrowserUnavailable",
    "CollectionCancelled",
    "CollectionResult",
    "DyCollectionError",
    "JS_CHAT_UI_STATE",
    "JS_CLICK_EMOJI_BUTTON",
    "JS_CLICK_FIRST_CHAT",
    "JS_CLICK_HEART_TAB",
    "JS_COLLECT",
    "JS_FIND_SCOPE",
    "JS_PANEL_STATE",
    "JS_SCROLL_STEP",
    "StickerItem",
    "browser_channel_candidates",
    "collect_emoji_items",
    "context_has_login",
    "launch_browser",
    "launch_headless_browser",
    "open_chat_page",
    "show_login_dialog_if_needed",
    "wait_for_login",
    "wait_until_heart_favorites",
]
