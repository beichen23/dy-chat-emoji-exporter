"""End-to-end dy chat-favorites exporter orchestration and packaging."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
from html import escape
import io
import os
from pathlib import Path
import shutil
import threading
import time
import traceback
from typing import Any, Callable
from urllib.parse import quote

from PIL import Image, ImageDraw

from .converter import (
    COMPRESSION_CUSTOM,
    COMPRESSION_LABELS,
    COMPRESSION_QUALITY,
    COMPRESSION_SIZE,
    DEFAULT_MAX_BYTES,
    CompressionPolicy,
    ConversionError,
    convert_bytes_to_files,
    sniff_format,
)
from .dy import (
    BrowserUnavailable,
    CollectionCancelled,
    DyCollectionError,
    StickerItem,
    collect_emoji_items,
    context_has_login,
    launch_browser,
    open_chat_page,
    wait_for_login,
    wait_until_heart_favorites,
    _current_page,
)


APP_NAME = "dy收藏表情导出工具"
APP_VERSION = "1.5.0"
REPORT_NAME = "导出说明.txt"
RESULT_NAME = "导出结果.html"
READY_DIR_NAME = "表情"
PREVIEW_BATCH_SIZE = 4


class ExportCancelled(Exception):
    pass


class ExportError(RuntimeError):
    pass


class SelectionGate:
    """Thread-safe handoff for the GUI's checkbox selection.

    The worker emits one ``selection_request`` after collecting previews, then
    waits in :meth:`wait`. The GUI calls :meth:`choose` with the selected keys
    or :meth:`reject` when the user cancels the checklist. If no gate is passed
    to ``run_export`` (automation/self-tests), all collected stickers are used.
    """

    def __init__(self) -> None:
        self._event = threading.Event()
        self._keys: set[str] | None = None
        self._rejected = False

    def choose(self, keys: Any) -> None:
        self._keys = {str(key) for key in keys}
        self._rejected = False
        self._event.set()

    def reject(self) -> None:
        self._keys = None
        self._rejected = True
        self._event.set()

    @property
    def decided(self) -> bool:
        return self._event.is_set()

    def wait(self, cancel_event: Any) -> set[str] | None:
        while not self._event.wait(0.08):
            if cancel_event.is_set():
                return None
        if self._rejected or cancel_event.is_set():
            return None
        return set(self._keys or set())


def _placeholder_preview_b64() -> str:
    img = Image.new("RGB", (96, 96), "#eef1f6")
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((8, 8, 88, 88), radius=14, outline="#c5ccd8", width=2)
    draw.line((30, 30, 66, 66), fill="#9aa6b8", width=3)
    draw.line((66, 30, 30, 66), fill="#9aa6b8", width=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _make_preview_b64(data: bytes, max_side: int = 92) -> str:
    """Return a small PNG thumbnail (first frame) as base64 for Tk PhotoImage."""
    with Image.open(io.BytesIO(data)) as src:
        try:
            src.seek(0)
        except Exception:
            pass
        frame = src.convert("RGBA")
        frame.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", frame.size, (255, 255, 255, 0))
        canvas.alpha_composite(frame)
        buf = io.BytesIO()
        canvas.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


_JS_FETCH_PREVIEW_BATCH = r"""
async (urls) => {
  const one = async (url) => {
    try {
      const resp = await fetch(url, {credentials: "include", cache: "no-store"});
      if (!resp.ok) return {ok: false, status: resp.status};
      const bytes = new Uint8Array(await resp.arrayBuffer());
      let binary = "";
      const chunk = 0x8000;
      for (let i = 0; i < bytes.length; i += chunk) {
        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
      }
      return {ok: true, status: resp.status, b64: btoa(binary)};
    } catch (err) {
      return {ok: false, error: String(err)};
    }
  };
  return await Promise.all(urls.map(one));
}
"""


def _fetch_preview_batch(
    context: Any, page: Any, items: list[StickerItem]
) -> list[dict[str, Any]]:
    """Fetch/decode up to four previews at once without touching Tk.

    The browser's own fetch runs the four requests concurrently. Only this
    worker thread handles the returned bytes; Pillow decoding stays here too.
    A failed item gets one normal sequential retry so a transient network
    failure does not unnecessarily turn into a placeholder.
    """
    if page is None or page.is_closed():
        raise DyCollectionError("浏览器窗口已被关闭，无法继续生成预览。请重新开始并保持浏览器窗口打开。")
    fetched: Any = None
    batch_error = ""
    try:
        fetched = page.evaluate(_JS_FETCH_PREVIEW_BATCH, [item.url for item in items])
    except Exception as exc:
        if page.is_closed():
            raise DyCollectionError("浏览器窗口已被关闭，无法继续生成预览。请重新开始并保持浏览器窗口打开。")
        batch_error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:140]}"

    results: list[dict[str, Any]] = []
    for pos, item in enumerate(items):
        result = fetched[pos] if isinstance(fetched, list) and pos < len(fetched) else None
        preview_b64: str | None = None
        preview_error: str | None = None
        if isinstance(result, dict) and result.get("ok") and result.get("b64"):
            try:
                data = base64.b64decode(str(result["b64"]))
                if sniff_format(data) == "unknown":
                    raise ExportError("返回内容不是可识别的图片")
                preview_b64 = _make_preview_b64(data)
            except Exception as exc:
                preview_error = f"{type(exc).__name__}: {exc}"
        else:
            if isinstance(result, dict):
                preview_error = str(result.get("status") or result.get("error") or "浏览器内抓取失败")
            elif batch_error:
                preview_error = batch_error
            else:
                preview_error = "浏览器内抓取未返回结果"

        if preview_b64 is None:
            # One conventional retry: context.request first, then page fetch.
            if page is None or page.is_closed():
                raise DyCollectionError("浏览器窗口已被关闭，无法继续生成预览。请重新开始并保持浏览器窗口打开。")
            try:
                data, _status = _download_bytes(context, page, item.url)
                preview_b64 = _make_preview_b64(data)
                preview_error = None
            except DyCollectionError:
                raise
            except Exception as exc:
                detail = f"{type(exc).__name__}: {str(exc).splitlines()[0][:120]}"
                preview_error = f"{preview_error}; 重试失败: {detail}" if preview_error else detail
        results.append({
            "key": item.key,
            "preview_b64": preview_b64,
            "preview_error": preview_error,
        })
    return results


def format_size(num_bytes: int) -> str:
    n = float(max(0, num_bytes))
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.2f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{int(n)} B"


@dataclass
class ExportConfig:
    output_dir: Path
    data_dir: Path
    max_bytes: int = DEFAULT_MAX_BYTES
    compression_strategy: str = COMPRESSION_QUALITY
    allow_resize: bool = True
    allow_drop_frames: bool = False
    allow_palette_reduce: bool = False


def create_session_directory(output_root: Path) -> Path:
    """Create a unique per-run snapshot directory."""
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    for suffix in range(0, 100):
        name = f"dy收藏表情_{stamp}" + (f"_{suffix}" if suffix else "")
        path = output_root / name
        try:
            path.mkdir(parents=False, exist_ok=False)
            return path
        except FileExistsError:
            continue
    raise ExportError("无法创建导出文件夹，请检查输出目录是否可写。")


def _emit(emit: Callable[[dict[str, Any]], None], payload: dict[str, Any]) -> None:
    try:
        emit(payload)
    except Exception:
        pass


def _log(emit: Callable[[dict[str, Any]], None], text: str) -> None:
    _emit(emit, {"type": "log", "text": str(text)})


def _download_bytes(context: Any, page: Any, url: str) -> tuple[bytes, int]:
    """Download a sticker URL using the browser context's cookies.

    Returns (bytes, http_status). Raises ExportError on failure.
    """
    last_error = ""
    headers = {
        "Referer": "https://www.douyin.com/",
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    }
    try:
        response = context.request.get(url, headers=headers, timeout=45_000)
        status = int(response.status)
        if response.ok:
            body = response.body()
            if body and sniff_format(body) != "unknown":
                return body, status
            last_error = "返回内容不是图片"
        else:
            last_error = f"HTTP {status}"
    except Exception as exc:
        last_error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:160]}"

    # Fallback: fetch inside the page. This sometimes works when the cookie-
    # sharing APIRequestContext is blocked by a CDN anti-hotlink rule.
    if page is not None and not page.is_closed():
        try:
            js_fetch = r"""
async (url) => {
  try {
    const resp = await fetch(url, {credentials: "include", cache: "no-store"});
    if (!resp.ok) return {ok: false, status: resp.status};
    const buf = new Uint8Array(await resp.arrayBuffer());
    let binary = "";
    const chunk = 0x8000;
    for (let i = 0; i < buf.length; i += chunk) {
      binary += String.fromCharCode.apply(null, buf.subarray(i, i + chunk));
    }
    return {ok: true, status: resp.status, b64: btoa(binary)};
  } catch (e) {
    return {ok: false, error: String(e)};
  }
}
"""
            result = page.evaluate(js_fetch, url)
            if isinstance(result, dict) and result.get("ok") and result.get("b64"):
                body = base64.b64decode(result["b64"])
                if sniff_format(body) != "unknown":
                    return body, int(result.get("status") or 200)
                last_error = (last_error + "; " if last_error else "") + "浏览器内抓取不是图片"
            else:
                detail = ""
                if isinstance(result, dict):
                    detail = str(result.get("status") or result.get("error") or "")
                last_error = (last_error + "; " if last_error else "") + f"浏览器内抓取失败 {detail}".strip()
        except Exception as exc:
            if page.is_closed():
                raise DyCollectionError("浏览器窗口已被关闭，无法继续下载表情。")
            last_error = (last_error + "; " if last_error else "") + f"浏览器内抓取异常: {exc}"
    raise ExportError(f"下载失败：{last_error or '未知错误'}")


def _write_report(session_dir: Path, manifest: dict[str, Any]) -> Path:
    path = session_dir / REPORT_NAME
    lines: list[str] = []
    lines.append(f"{APP_NAME} {APP_VERSION}")
    lines.append("=" * 40)
    lines.append(f"导出时间：{manifest.get('started_at', '')} ～ {manifest.get('finished_at', '')}")
    lines.append("")
    lines.append("文件夹说明")
    lines.append(f"  {READY_DIR_NAME}/      已转换好的 GIF / PNG，用来发送或添加为表情")
    lines.append(f"  {RESULT_NAME}   带缩略图的导出结果页，双击用浏览器打开")
    lines.append(f"  {REPORT_NAME}    本说明文件")
    lines.append("")
    lines.append("结果统计")
    lines.append(f"  爱心收藏发现：{manifest.get('found', 0)} 个")
    lines.append(f"  你选择导出：{manifest.get('selected', manifest.get('found', 0))} 个")
    lines.append(f"  未选择：{manifest.get('not_selected', 0)} 个")
    lines.append(f"  导出成功：{manifest.get('succeeded', 0)} 个")
    lines.append(f"  失败：{manifest.get('failed', 0)} 个")
    lines.append(f"  导出结果总体积：{format_size(int(manifest.get('ready_total_bytes', 0)))}")
    lines.append(f"  单个文件体积上限：{format_size(int(manifest.get('max_bytes', DEFAULT_MAX_BYTES)))}")
    over_limit = int(manifest.get("over_limit", 0))
    if over_limit:
        lines.append(f"  仍超过上限：{over_limit} 个（原因和备注见「导出结果.html」中各表情的说明）")
    lines.append("")
    lines.append("转换方式")
    lines.append("  · 来源：dy → 消息 → 聊天（自动打开首个聊天）→ 自动点击表情图标 → 爱心收藏标签。")
    lines.append("  · 只导出你在缩略图勾选清单里选中的表情；未勾选的不会保存或转换。")
    lines.append("    （为显示缩略图会临时读取图片，但未勾选的不会写入导出文件夹，内存中用完即丢。）")
    compression = manifest.get("compression") or {}
    strategy = str(compression.get("strategy") or COMPRESSION_QUALITY)
    label = COMPRESSION_LABELS.get(strategy, "画质优先")
    if strategy == COMPRESSION_QUALITY:
        mode_detail = "保留原图尺寸、帧和颜色数（最多 256 色）；只有单个文件超过上限时才缩小画面，不抽帧、不额外降色。"
    elif strategy == COMPRESSION_SIZE:
        mode_detail = "从 240px 工作边长开始；超限时自动缩小画面、抽帧并降低颜色数，尽量压到上限以内。"
    else:
        switches: list[str] = []
        if compression.get("allow_resize", True):
            switches.append("缩小画面")
        if compression.get("allow_drop_frames", False):
            switches.append("抽帧")
        if compression.get("allow_palette_reduce", False):
            switches.append("降低颜色数")
        mode_detail = ("超限时允许：" + "、".join(switches) + "。") if switches else "不做额外压缩，仅转换格式。"
    lines.append(f"  · 压缩策略：{label}——{mode_detail}")
    lines.append("  · 体积上限只是上限，不是压缩目标；不会为了接近上限而刻意降低画质。")
    lines.append("  · 动态 WebP → GIF：保留帧顺序、每帧时长、循环和透明背景。")
    lines.append("  · 静态 WebP/PNG → PNG：保留透明背景；只有策略允许且 PNG 超过上限时才缩小。")
    if over_limit:
        lines.append("  · 有文件在策略允许的范围内处理后仍超过上限；它们没有被强行降到不可接受的低画质。")
    lines.append("  · 只保存转换后的 GIF / PNG；不再保存原图备份，也不生成 ZIP 或 manifest.json。")
    lines.append("")
    lines.append("使用提示")
    lines.append("  · 在wx或 QQ 中打开「表情」文件夹里的 GIF/PNG，保存为自定义表情；")
    lines.append("    不同版本客户端对表情大小、尺寸和动态格式的支持可能不同。")
    lines.append("  · 想缩小本工具导出的 GIF，可在界面把体积上限改小（例如 1MB）后重新导出。")
    lines.append("  · 每个文件的实际设置和是否达到上限见「导出结果.html」中卡片下方的说明。")
    lines.append("")
    failures = [x for x in manifest.get("items", []) if x.get("status") != "ok"]
    if failures:
        lines.append("失败明细")
        for x in failures:
            lines.append(f"  - 表情 #{int(x.get('index', 0)) + 1:04d}：{x.get('error') or '未知错误'}")
        lines.append("")
    warnings = manifest.get("warnings") or []
    if warnings:
        lines.append("提示 / 警告")
        for w in warnings:
            lines.append(f"  - {w}")
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return path


def _write_result_html(session_dir: Path, manifest: dict[str, Any]) -> Path:
    """Write a local, human-readable result page (no script, no JSON)."""
    path = session_dir / RESULT_NAME
    esc = lambda value: escape(str(value), quote=True)
    items = list(manifest.get("items") or [])
    cards: list[str] = []
    for rec in items:
        number = int(rec.get("index", 0)) + 1
        title = f"表情 #{number:04d}"
        if rec.get("status") == "ok" and rec.get("ready"):
            ready = rec["ready"]
            src = "/".join(quote(part) for part in str(ready.get("file", "")).split("/"))
            kind = str(ready.get("format") or ready.get("kind") or "图片").upper()
            frames = int(ready.get("frames") or 1)
            meta = (
                f"{int(ready.get('width') or 0)}×{int(ready.get('height') or 0)} px"
                f" · {frames} 帧 · {format_size(int(ready.get('size_bytes') or 0))}"
            )
            tags = f'<span class="tag">{esc(kind)}</span>'
            if ready.get("within_limit") is False:
                tags += '<span class="tag warn">仍超过上限</span>'
            note = str(ready.get("note") or "")
            note_html = f'<p class="note">{esc(note)}</p>' if note else ""
            cards.append(
                '<article class="card">'
                f'<div class="thumb"><img loading="lazy" src="{esc(src)}" alt="{esc(title)}"></div>'
                f'<div class="card-head"><strong>{esc(title)}</strong><span class="tags">{tags}</span></div>'
                f'<p class="meta">{esc(meta)}</p>{note_html}'
                '</article>'
            )
        else:
            err = str(rec.get("error") or "未知错误")
            cards.append(
                '<article class="card failed">'
                f'<div class="thumb fail-mark">×<span>未能导出</span></div>'
                f'<div class="card-head"><strong>{esc(title)}</strong>'
                '<span class="tag bad">失败</span></div>'
                f'<p class="error">{esc(err)}</p>'
                '</article>'
            )
    warnings = [str(w) for w in (manifest.get("warnings") or []) if str(w)]
    css = r"""
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif; color: #172033; background: #f1f4f8; }
main { max-width: 1180px; margin: 0 auto; padding: 30px 24px 44px; }
header { background: #111d33; color: #fff; border-radius: 14px; padding: 22px 26px; }
h1 { margin: 0; font-size: 24px; letter-spacing: .5px; }
header p { margin: 8px 0 0; color: #bec9dd; font-size: 13px; }
.stats { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 16px; }
.stat { background: #1c2c48; border-radius: 8px; padding: 7px 12px; font-size: 13px; color: #e6edf8; }
.stat b { color: #fff; font-size: 16px; margin-right: 3px; }
.warnbox { background: #fff7df; border: 1px solid #eedfaf; border-radius: 10px; padding: 12px 16px; margin-top: 16px; color: #715613; font-size: 13px; }
.note-top { margin: 14px 2px 0; font-size: 13px; color: #51617a; line-height: 1.7; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(206px, 1fr)); gap: 14px; margin-top: 16px; }
.card { background: #fff; border: 1px solid #dbe2eb; border-radius: 12px; padding: 12px; min-width: 0; }
.thumb { height: 176px; display: flex; align-items: center; justify-content: center; background: #f7f8fb; border-radius: 8px; overflow: hidden; }
.thumb img { max-width: 100%; max-height: 170px; width: auto; height: auto; object-fit: contain; }
.card-head { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-top: 10px; font-size: 13px; }
.tags { display: inline-flex; gap: 4px; align-items: center; flex-wrap: wrap; justify-content: flex-end; }
.tag { background: #eaf1fd; color: #285796; border-radius: 5px; padding: 2px 6px; font-size: 11px; font-weight: bold; }
.tag.warn { background: #fff1c9; color: #8a6100; }
.tag.bad { background: #feecec; color: #a22929; }
.meta { margin: 6px 0 0; font-size: 11px; color: #56657b; }
.note { margin: 7px 0 0; font-size: 11px; line-height: 1.55; color: #51617a; word-break: break-word; }
.failed .thumb { flex-direction: column; gap: 5px; color: #98a5b8; font-size: 44px; font-weight: 300; }
.fail-mark span { font-size: 12px; font-weight: normal; }
.error { margin: 8px 0 0; font-size: 11px; line-height: 1.55; color: #a22929; word-break: break-word; }
footer { margin-top: 24px; color: #76859a; font-size: 12px; }
"""
    parts: list[str] = [
        '<!doctype html>',
        '<html lang="zh-CN">',
        '<head>',
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<title>dy收藏表情导出结果</title>',
        f'<style>{css}</style>',
        '</head>',
        '<body><main>',
        '<header>',
        '<h1>dy收藏表情导出结果</h1>',
        f'<p>{esc(APP_NAME)} {esc(APP_VERSION)} · 导出时间：{esc(manifest.get("started_at", ""))} ～ {esc(manifest.get("finished_at", ""))}</p>',
        '<div class="stats">',
        f'<span class="stat"><b>{int(manifest.get("found", 0))}</b>爱心收藏</span>',
        f'<span class="stat"><b>{int(manifest.get("selected", 0))}</b>已选择</span>',
        f'<span class="stat"><b>{int(manifest.get("succeeded", 0))}</b>成功</span>',
        f'<span class="stat"><b>{int(manifest.get("failed", 0))}</b>失败</span>',
        f'<span class="stat"><b>{esc(format_size(int(manifest.get("ready_total_bytes", 0))))}</b>导出总体积</span>',
        '</div></header>',
        '<p class="note-top">带缩略图的导出结果。图片来自同目录的「表情」文件夹，请保持相对位置不变。<br>'
        '体积上限只是上限，不是压缩目标；超限时按所选策略处理，处理后在允许范围内仍超限的会明确标注。</p>',
    ]
    if warnings:
        parts.append('<div class="warnbox"><strong>提示</strong><ul>')
        for warning in warnings:
            parts.append(f'<li>{esc(warning)}</li>')
        parts.append('</ul></div>')
    parts.append('<section class="grid">')
    parts.extend(cards)
    parts.append('</section>')
    parts.append('<footer>双击「表情」里的文件即可用于发送；不同版本的客户端对大小、尺寸和动态格式的支持可能不同。</footer>')
    parts.append('</main></body></html>')
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return path


def run_export(
    config: ExportConfig,
    emit: Callable[[dict[str, Any]], None],
    cancel_event: threading.Event | Any,
    selection: SelectionGate | None = None,
) -> dict[str, Any]:
    """Run login → collect → thumbnails/selection → convert selected.

    The function blocks in the calling worker thread. UI messages are sent
    through ``emit``; this function never touches Tk.
    """
    started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    data_dir = Path(config.data_dir)
    output_root = Path(config.output_dir)
    profile_dir = data_dir / "browser-profile"
    data_dir.mkdir(parents=True, exist_ok=True)
    profile_dir.mkdir(parents=True, exist_ok=True)

    session_dir: Path | None = None
    context: Any = None
    policy = CompressionPolicy(
        strategy=config.compression_strategy,
        allow_resize=config.allow_resize,
        allow_drop_frames=config.allow_drop_frames,
        allow_palette_reduce=config.allow_palette_reduce,
    )
    manifest: dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "started_at": started_at,
        "finished_at": "",
        "found": 0,
        "selected": 0,
        "not_selected": 0,
        "succeeded": 0,
        "failed": 0,
        "ready_total_bytes": 0,
        "max_bytes": int(config.max_bytes),
        "compression": policy.to_dict(),
        "over_limit": 0,
        "items": [],
        "warnings": [],
    }

    try:
        _emit(emit, {"type": "phase", "phase": "launch", "text": "正在启动本程序专用浏览器窗口..."})
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            try:
                context = launch_browser(pw, str(profile_dir), lambda t: _log(emit, t))
                page = _current_page(context)
                try:
                    page.bring_to_front()
                except Exception:
                    pass
                _emit(emit, {"type": "phase", "phase": "login", "text": "等待扫码登录：请在弹出的浏览器窗口用dy App 扫码"})
                if not context_has_login(context):
                    from .dy import _navigate, DY_HOME

                    _navigate(page, DY_HOME, lambda t: _log(emit, t))
                if not context_has_login(context):
                    wait_for_login(
                        context,
                        page,
                        cancel_event,
                        lambda t: _log(emit, t),
                        emit,
                    )
                else:
                    _log(emit, "复用了本机保存的登录状态，无需重新扫码。")
                    _emit(emit, {"type": "login", "state": "ok"})

                page = open_chat_page(
                    context,
                    page,
                    cancel_event,
                    lambda t: _log(emit, t),
                    emit,
                )
                page = wait_until_heart_favorites(
                    context,
                    page,
                    cancel_event,
                    lambda t: _log(emit, t),
                    emit,
                )
                _emit(emit, {"type": "phase", "phase": "collect", "text": "正在自动滚动读取聊天表情的爱心收藏..."})
                collection = collect_emoji_items(
                    page,
                    cancel_event,
                    lambda t: _log(emit, t),
                    emit,
                )
                if not collection.complete:
                    manifest["warnings"].append(collection.message)
                items = collection.items
                manifest["found"] = len(items)
                _log(emit, f"收集完成：爱心收藏共有 {len(items)} 个不重复的表情。")

                if cancel_event.is_set():
                    raise CollectionCancelled()

                selected_keys: set[str] | None
                if selection is None:
                    # No interactive selector (automation / self-test): use all.
                    selected_keys = {item.key for item in items}
                else:
                    _log(emit, f"已读取 {len(items)} 个爱心收藏，勾选清单会立即打开；缩略图将在后台分批加载。")
                    _emit(emit, {
                        "type": "phase",
                        "phase": "select",
                        "text": f"已读取 {len(items)} 个表情：正在打开勾选清单并加载缩略图…",
                    })
                    initial_items = [
                        {
                            "key": item.key,
                            "number": idx,
                            "animated_hint": item.animated_hint,
                            "preview_b64": None,
                            "preview_error": None,
                            "loading": True,
                        }
                        for idx, item in enumerate(items, 1)
                    ]
                    _emit(emit, {
                        "type": "selection_request",
                        "items": initial_items,
                        "total": len(items),
                        "placeholder_b64": _placeholder_preview_b64(),
                        "preview_loading": True,
                    })
                    # Deliberately emit the request before any network work:
                    # the dialog opens immediately using placeholders, and each
                    # completed batch of at most four previews updates only the
                    # affected cards in place.
                    preview_failed = 0
                    preview_loaded = 0
                    while preview_loaded < len(items):
                        if cancel_event.is_set():
                            raise CollectionCancelled()
                        if selection.decided:
                            # The user already confirmed (possibly using some
                            # placeholders). Do not keep them waiting for the
                            # rest of the thumbnails.
                            break
                        batch = items[preview_loaded:preview_loaded + PREVIEW_BATCH_SIZE]
                        batch_results = _fetch_preview_batch(context, page, batch)
                        updates: list[dict[str, Any]] = []
                        for result in batch_results:
                            preview_failed += 1 if result.get("preview_error") else 0
                            preview_loaded += 1
                            updates.append({
                                "key": result["key"],
                                "preview_b64": result.get("preview_b64"),
                                "preview_error": result.get("preview_error"),
                                "loading": False,
                            })
                        _emit(emit, {
                            "type": "preview_updates",
                            "updates": updates,
                            "current": preview_loaded,
                            "total": len(items),
                            "preview_failed": preview_failed,
                        })
                        _emit(emit, {
                            "type": "preview_progress",
                            "current": preview_loaded,
                            "total": len(items),
                            "text": f"正在加载缩略图 {preview_loaded}/{len(items)}…",
                        })
                    if cancel_event.is_set():
                        raise CollectionCancelled()
                    if not selection.decided:
                        if preview_failed:
                            manifest["warnings"].append(
                                f"有 {preview_failed} 个表情在预览阶段未能生成缩略图；"
                                "仍可勾选，转换阶段会重新下载和验证。"
                            )
                            _log(emit, f"缩略图加载完成，其中 {preview_failed} 个下载失败（仍可选择，转换时会重试）。")
                        else:
                            _log(emit, "缩略图加载完成，请在清单中筛选、翻页并勾选要导出的表情。")
                        _emit(emit, {
                            "type": "previews_done",
                            "total": len(items),
                            "loaded": preview_loaded,
                            "preview_failed": preview_failed,
                        })
                    selected_keys = selection.wait(cancel_event)
                    if selected_keys is None:
                        raise CollectionCancelled()
                    if not selected_keys:
                        raise ExportCancelled("没有选择任何表情，已取消导出。")
                    items = [item for item in items if item.key in selected_keys]
                    if not items:
                        raise ExportError("所选表情已经不在当前列表中，请重新开始读取。")
                    _log(emit, f"已选择 {len(items)} / {manifest['found']} 个表情，只导出所选内容。")

                manifest["selected"] = len(items)
                manifest["not_selected"] = max(0, int(manifest["found"]) - len(items))

                session_dir = create_session_directory(output_root)
                ready_dir = session_dir / READY_DIR_NAME
                ready_dir.mkdir(parents=True, exist_ok=True)
                manifest["session_dir"] = str(session_dir)
                _emit(emit, {"type": "session", "dir": str(session_dir)})
                _log(emit, f"导出文件夹：{session_dir}")
                _emit(emit, {"type": "phase", "phase": "convert", "text": f"正在下载并转换所选 {len(items)} 个表情..."})

                successful = 0
                failed = 0
                browser_closed_message = (
                    "浏览器窗口已被关闭，无法继续下载。请重新开始，并在转换完成前"
                    "保持程序打开的专用浏览器窗口不要关闭。"
                )
                browser_closed = False
                browser_closed_logged = False
                for idx, item in enumerate(items, 1):
                    if cancel_event.is_set():
                        raise CollectionCancelled()
                    base_name = f"表情_{idx:04d}"
                    record: dict[str, Any] = {
                        "index": idx - 1,
                        "key": item.key,
                        "source": item.to_dict(),
                        "status": "failed",
                        "original": None,
                        "ready": None,
                        "error": None,
                    }
                    if browser_closed or context is None or page.is_closed():
                        browser_closed = True
                        failed += 1
                        record["error"] = browser_closed_message
                        if not browser_closed_logged:
                            _log(emit, browser_closed_message)
                            browser_closed_logged = True
                        manifest["items"].append(record)
                        manifest["succeeded"] = successful
                        manifest["failed"] = failed
                        _emit(emit, {
                            "type": "progress",
                            "current": idx,
                            "total": len(items),
                            "text": f"已处理 {idx}/{len(items)}：成功 {successful}，失败 {failed}",
                        })
                        continue
                    _emit(emit, {
                        "type": "progress",
                        "current": idx,
                        "total": len(items),
                        "text": f"处理 {idx}/{len(items)}：下载 {item.key[:12]}…",
                    })
                    try:
                        data, status = _download_bytes(context, page, item.url)
                        fmt = sniff_format(data)
                        if fmt == "unknown":
                            raise ExportError("下载到的内容不是可识别的图片格式")
                        out, result = convert_bytes_to_files(
                            data,
                            ready_dir / base_name,
                            max_bytes=int(config.max_bytes),
                            compression_strategy=policy.strategy,
                            allow_resize=policy.allow_resize,
                            allow_drop_frames=policy.allow_drop_frames,
                            allow_palette_reduce=policy.allow_palette_reduce,
                        )
                        record["ready"] = {
                            "file": f"{READY_DIR_NAME}/{out.name}",
                            "kind": result.kind,
                            "format": result.kind,
                            "width": result.width,
                            "height": result.height,
                            "frames": result.frames,
                            "duration_ms": result.duration_ms,
                            "size_bytes": result.size_bytes,
                            "note": result.note,
                            "target_limit_bytes": int(config.max_bytes),
                            "compression_strategy": result.strategy,
                            "colors": result.colors,
                            "within_limit": result.within_limit,
                            "original_width": result.original_width,
                            "original_height": result.original_height,
                            "original_frames": result.original_frames,
                        }
                        record["original"] = {
                            "format": fmt,
                            "size_bytes": len(data),
                            "http_status": status,
                            "width": result.original_width,
                            "height": result.original_height,
                            "frames": result.original_frames,
                        }
                        record["status"] = "ok"
                        successful += 1
                        manifest["ready_total_bytes"] += result.size_bytes
                        if not result.within_limit:
                            manifest["over_limit"] += 1
                        note = f"（{result.note}）" if result.note else ""
                        _log(emit, (
                            f"[{idx}/{len(items)}] {out.name}  {result.width}×{result.height}"
                            f"  {result.size_bytes / 1024 / 1024:.2f}MB{note}"
                        ))
                    except CollectionCancelled:
                        raise
                    except Exception as exc:
                        failed += 1
                        if page.is_closed():
                            browser_closed = True
                            record["error"] = browser_closed_message
                            if not browser_closed_logged:
                                _log(emit, browser_closed_message)
                                browser_closed_logged = True
                        else:
                            record["error"] = f"{type(exc).__name__}: {exc}"
                            _log(emit, f"[{idx}/{len(items)}] 失败：{record['error']}")
                    manifest["items"].append(record)
                    manifest["succeeded"] = successful
                    manifest["failed"] = failed
                    _emit(emit, {
                        "type": "progress",
                        "current": idx,
                        "total": len(items),
                        "text": f"已处理 {idx}/{len(items)}：成功 {successful}，失败 {failed}",
                    })

                manifest["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if successful == 0:
                    errors = [
                        str(r.get("error")) for r in manifest["items"]
                        if r.get("status") == "failed" and r.get("error")
                    ]
                    reasons: list[tuple[str, int]] = []
                    for error in errors:
                        for pos, (known, count) in enumerate(reasons):
                            if known == error:
                                reasons[pos] = (known, count + 1)
                                break
                        else:
                            reasons.append((error, 1))
                    if not reasons:
                        reasons.append(("未知错误", 1))
                    detail_lines = [
                        f"- {error}" + (f"（{count} 个）" if count > 1 else "")
                        for error, count in reasons
                    ]
                    try:
                        shutil.rmtree(session_dir)
                        cleaned = True
                    except Exception:
                        cleaned = False
                    message = (
                        "没有成功导出任何表情。"
                        + ("本次未保留空导出文件夹。" if cleaned else "未能自动清理本次空的导出文件夹。")
                        + "\n失败原因：\n"
                        + "\n".join(detail_lines)
                    )
                    _log(emit, message)
                    session_dir = None
                    _emit(emit, {"type": "session", "dir": ""})
                    raise ExportError(message)
                if failed:
                    manifest["warnings"].append(
                        f"有 {failed} 个表情未能导出；它们仍列在导出结果页中，可滚动查看失败原因。"
                    )
                _emit(emit, {"type": "phase", "phase": "package", "text": "正在生成导出结果页与导出说明..."})
                html_path = _write_result_html(session_dir, manifest)
                report_path = _write_report(session_dir, manifest)
                _log(emit, f"已生成导出结果页：{html_path.name}；已生成说明：{report_path.name}")
                if cancel_event.is_set():
                    raise CollectionCancelled()
                summary = f"全部完成：成功 {successful} 个，失败 {failed} 个。"
                if manifest["over_limit"]:
                    summary += f" 其中 {manifest['over_limit']} 个在策略允许的压缩后仍超过上限，详见导出结果页。"
                _log(emit, summary)
                return manifest
            finally:
                if context is not None:
                    try:
                        context.close()
                    except Exception:
                        pass
    except CollectionCancelled:
        if session_dir is not None:
            try:
                shutil.rmtree(session_dir)
                _log(emit, "已取消并清理本次未完成的导出文件夹。")
            except Exception:
                pass
            _emit(emit, {"type": "session", "dir": ""})
        raise ExportCancelled("已取消导出。")
    except ExportCancelled:
        raise
    except (BrowserUnavailable, DyCollectionError, ExportError):
        raise


def worker_main(
    config: ExportConfig,
    emit: Callable[[dict[str, Any]], None],
    cancel_event: threading.Event,
    selection: SelectionGate | None = None,
) -> None:
    """Thread entry point. Converts every failure into a UI message."""
    try:
        manifest = run_export(config, emit, cancel_event, selection)
        _emit(emit, {"type": "done", "manifest": manifest})
    except ExportCancelled as exc:
        _emit(emit, {"type": "cancelled", "text": str(exc) or "已取消导出。"})
    except (BrowserUnavailable, DyCollectionError, ExportError) as exc:
        _emit(emit, {"type": "error", "text": str(exc), "detail": traceback.format_exc()})
    except Exception as exc:
        _emit(emit, {
            "type": "error",
            "text": f"发生未预期的错误：{type(exc).__name__}: {exc}",
            "detail": traceback.format_exc(),
        })


__all__ = [
    "APP_NAME",
    "APP_VERSION",
    "ExportConfig",
    "ExportError",
    "ExportCancelled",
    "SelectionGate",
    "create_session_directory",
    "format_size",
    "run_export",
    "worker_main",
]
