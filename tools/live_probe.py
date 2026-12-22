"""One-shot headed connectivity probe for dy's public home page.

Development diagnostic only: opens a temporary browser profile, loads the
home page, records what the login wall looks like, and closes the browser.
It never scans a QR code, logs in, or reads favorites.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from exporter.dy import show_login_dialog_if_needed


def main() -> None:
    temp = Path(tempfile.mkdtemp(prefix="dy_live_probe_"))
    screenshot = ROOT / "tests" / "live_home_probe.png"
    report: dict = {"temp_profile": str(temp)}
    try:
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(temp),
                channel="msedge",
                headless=False,
                viewport={"width": 1200, "height": 900},
                locale="zh-CN",
                args=["--disable-blink-features=AutomationControlled", "--no-first-run"],
                timeout=60_000,
            )
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                response = page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=45_000)
                page.wait_for_timeout(6000)
                report["status"] = response.status if response else None
                report["url"] = page.url
                report["title"] = page.title()
                report["body_head"] = page.evaluate("() => (document.body.innerText || '').slice(0, 500)")
                visible = page.evaluate(
                    """() => {
                    const out = [];
                    for (const el of document.querySelectorAll('button, [role="button"], div, span, a')) {
                        const text = (el.innerText || el.textContent || '').trim();
                        if (!text || text.length > 12 || !el.getClientRects().length) continue;
                        const s = getComputedStyle(el);
                        if (s.visibility === 'hidden' || s.display === 'none') continue;
                        const r = el.getBoundingClientRect();
                        if (r.width < 8 || r.height < 8) continue;
                        if (['登录', '立即登录', '扫码登录', '验证码登录'].includes(text)) out.push({text, tag: el.tagName, cls: (el.className || '').toString().slice(0, 80)});
                    }
                    return out.slice(0, 20);
                    }"""
                )
                report["login_like_elements"] = visible
                page.screenshot(path=str(screenshot), full_page=False)
                report["screenshot"] = str(screenshot)
                report["login_clicked"] = show_login_dialog_if_needed(page)
                page.wait_for_timeout(3000)
                login_shot = ROOT / "tests" / "live_login_probe.png"
                page.screenshot(path=str(login_shot), full_page=False)
                report["login_screenshot"] = str(login_shot)
                report["login_dialog_text"] = page.evaluate(
                    """() => {
                    const texts = ['扫码登录', '手机号登录', '验证码登录', '二维码', '登录后', '\u8bf7\u4f7f\u7528\u6296\u97f3App\u626b\u4e00\u626b'];
                    const body = (document.body.innerText || '');
                    return texts.filter(t => body.includes(t));
                    }"""
                )
            finally:
                ctx.close()
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        shutil.rmtree(temp, ignore_errors=True)
        report["temp_profile_removed"] = not temp.exists()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("error"):
        sys.exit(1)


if __name__ == "__main__":
    main()
