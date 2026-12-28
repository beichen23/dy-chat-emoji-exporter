"""End-to-end dy chat-favorites exporter orchestration and packaging."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
import io
import json
import os
from pathlib import Path
import shutil
import threading
import time
import traceback
from typing import Any, Callable
import zipfile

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
APP_VERSION = "1.4.0"
MANIFEST_NAME = "manifest.json"
REPORT_NAME = "导出说明.txt"
READY_DIR_NAME = "发送用"
ORIGINAL_DIR_NAME = "原图备份"
ORIGINAL_EXTENSIONS = {
    "webp": ".webp",
    "png": ".png",
    "gif": ".gif",
    "jpeg": ".jpg",
    "bmp": ".bmp",
    "tiff": ".tiff",
}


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


def _write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _write_report(
    session_dir: Path,
    manifest: dict[str, Any],
    zip_name: str | None,
) -> Path:
    path = session_dir / REPORT_NAME
    lines: list[str] = []
    lines.append(f"{APP_NAME} {APP_VERSION}")
    lines.append("=" * 40)
    lines.append(f"导出时间：{manifest.get('started_at', '')} ～ {manifest.get('finished_at', '')}")
    lines.append("")
    lines.append("文件夹说明")
    lines.append(f"  {READY_DIR_NAME}/     已转换好的 GIF / PNG，用来发送或添加为表情")
    lines.append(f"  {ORIGINAL_DIR_NAME}/   原始下载文件（多为 WebP），留作备份和重新转换")
    lines.append(f"  {MANIFEST_NAME}        每个表情的来源、尺寸、帧数、体积和备注")
    if zip_name:
        lines.append(f"  {zip_name}  完整打包文件（含发送用、原图备份和说明）")
    lines.append("")
    lines.append("结果统计")
    lines.append(f"  爱心收藏发现：{manifest.get('found', 0)} 个")
    lines.append(f"  你选择导出：{manifest.get('selected', manifest.get('found', 0))} 个")
    lines.append(f"  未选择：{manifest.get('not_selected', 0)} 个")
    lines.append(f"  导出成功：{manifest.get('succeeded', 0)} 个")
    lines.append(f"  失败：{manifest.get('failed', 0)} 个")
    lines.append(f"  发送用文件总体积：{format_size(int(manifest.get('ready_total_bytes', 0)))}")
    lines.append(f"  原图备份总体积：{format_size(int(manifest.get('original_total_bytes', 0)))}")
    lines.append(f"  单个文件体积上限：{format_size(int(manifest.get('max_bytes', DEFAULT_MAX_BYTES)))}")
    over_limit = int(manifest.get("over_limit", 0))
    if over_limit:
        lines.append(f"  仍超过上限：{over_limit} 个（原因和备注见 manifest.json 或各文件的 note 字段）")
    lines.append("")
    lines.append("转换方式")
    lines.append("  · 来源：dy → 消息 → 聊天（自动打开首个聊天）→ 自动点击表情图标 → 爱心收藏标签。")
    lines.append("  · 只导出你在缩略图勾选清单里选中的表情；未勾选的不会保存、转换或打包。")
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
    lines.append("  · 原图不做任何修改，单独保存在「原图备份」中。")
    lines.append("")
    lines.append("使用提示")
    lines.append("  · 在wx或 QQ 中打开「发送用」里的 GIF/PNG，保存为自定义表情；")
    lines.append("    不同版本客户端对表情大小、尺寸和动态格式的支持可能不同。")
    lines.append("  · 想缩小本工具导出的 GIF，可在界面把体积上限改小（例如 1MB）后重新导出。")
    lines.append("  · 每个文件的实际设置与是否达到目标体积见 manifest.json 的 note 字段。")
    lines.append("")
    failures = [x for x in manifest.get("items", []) if x.get("status") != "ok"]
    if failures:
        lines.append("失败明细")
        for x in failures:
            lines.append(f"  - 表情 #{int(x.get('index', 0)) + 1:04d}：{x.get('error') or '未知错误'}")
            lines.append(f"    链接：{x.get('source', {}).get('url', '')}")
        lines.append("")
    warnings = manifest.get("warnings") or []
    if warnings:
        lines.append("提示 / 警告")
        for w in warnings:
            lines.append(f"  - {w}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    return path


def _zip_session(session_dir: Path, zip_path: Path, log: Callable[[str], None]) -> None:
    temp_path = zip_path.with_name(zip_path.name + ".part")
    if temp_path.exists():
        temp_path.unlink()
    files: list[Path] = []
    for p in sorted(session_dir.rglob("*")):
        if p.is_file() and p.resolve() != zip_path.resolve():
            files.append(p)
    stored_ext = {".gif", ".png", ".webp", ".jpg", ".jpeg", ".zip"}
    try:
        with zipfile.ZipFile(temp_path, "w", allowZip64=True) as zf:
            for i, p in enumerate(files, 1):
                arc = p.relative_to(session_dir).as_posix()
                compression = zipfile.ZIP_STORED if p.suffix.lower() in stored_ext else zipfile.ZIP_DEFLATED
                zf.write(p, arcname=arc, compress_type=compression, compresslevel=None if compression == zipfile.ZIP_STORED else 6)
                if i % 20 == 0 or i == len(files):
                    log(f"正在打包 ZIP：{i}/{len(files)} 个文件")
        os.replace(temp_path, zip_path)
    except Exception:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except Exception:
            pass
        raise


def run_export(
    config: ExportConfig,
    emit: Callable[[dict[str, Any]], None],
    cancel_event: threading.Event | Any,
    selection: SelectionGate | None = None,
) -> dict[str, Any]:
    """Run login → collect → thumbnails/selection → convert selected → ZIP.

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
    zip_path: Path | None = None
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
        "original_total_bytes": 0,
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
                    _log(emit, "正在为每个表情下载缩略图并生成勾选清单，请稍候…")
                    _emit(emit, {
                        "type": "phase",
                        "phase": "select",
                        "text": f"正在生成 {len(items)} 个表情的缩略图，请稍候…",
                    })
                    previews: list[dict[str, Any]] = []
                    preview_failed = 0
                    for pidx, item in enumerate(items, 1):
                        if cancel_event.is_set():
                            raise CollectionCancelled()
                        if context is None or page.is_closed():
                            raise DyCollectionError(
                                "浏览器窗口已被关闭，无法继续生成预览。请重新开始。"
                            )
                        _emit(emit, {
                            "type": "preview_progress",
                            "current": pidx,
                            "total": len(items),
                            "text": f"生成预览 {pidx}/{len(items)}…",
                        })
                        preview_b64 = _placeholder_preview_b64()
                        preview_error: str | None = None
                        try:
                            pdata, _pstatus = _download_bytes(context, page, item.url)
                            preview_b64 = _make_preview_b64(pdata)
                        except CollectionCancelled:
                            raise
                        except Exception as exc:
                            preview_failed += 1
                            preview_error = f"{type(exc).__name__}: {exc}"
                            if preview_failed <= 3:
                                _log(emit, f"第 {pidx} 个表情缩略图生成失败（仍可勾选，导出时会重试）：{preview_error}")
                        previews.append({
                            "key": item.key,
                            "preview_b64": preview_b64,
                            "preview_error": preview_error,
                            "animated_hint": item.animated_hint,
                        })
                    if cancel_event.is_set():
                        raise CollectionCancelled()
                    if preview_failed:
                        manifest["warnings"].append(
                            f"有 {preview_failed} 个表情在预览阶段未能生成缩略图；"
                            "仍可勾选，转换阶段会重新下载和验证。"
                        )
                        _log(emit, f"预览生成完成，其中 {preview_failed} 个下载失败（已用占位图显示，仍可选择重试）。")
                    else:
                        _log(emit, "预览生成完成，请在清单中勾选要导出的表情。")
                    _emit(emit, {
                        "type": "selection_request",
                        "items": previews,
                        "total": len(items),
                        "preview_failed": preview_failed,
                    })
                    selected_keys = selection.wait(cancel_event)
                    # The thumbnails were only needed while the checklist was
                    # open. Do not keep the downloaded preview data around
                    # while converting the chosen items.
                    del previews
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
                original_dir = session_dir / ORIGINAL_DIR_NAME
                ready_dir.mkdir(parents=True, exist_ok=True)
                original_dir.mkdir(parents=True, exist_ok=True)
                manifest["session_dir"] = str(session_dir)
                _emit(emit, {"type": "session", "dir": str(session_dir)})
                _log(emit, f"导出文件夹：{session_dir}")
                _emit(emit, {"type": "phase", "phase": "convert", "text": f"正在下载并转换所选 {len(items)} 个表情..."})

                successful = 0
                failed = 0
                for idx, item in enumerate(items, 1):
                    if cancel_event.is_set():
                        raise CollectionCancelled()
                    if context is None or page.is_closed():
                        raise DyCollectionError("浏览器窗口已被关闭，无法继续下载。请重新开始。")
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
                    _emit(emit, {
                        "type": "progress",
                        "current": idx,
                        "total": len(items),
                        "text": f"处理 {idx}/{len(items)}：下载 {item.key[:12]}…",
                    })
                    try:
                        data, status = _download_bytes(context, page, item.url)
                        fmt = sniff_format(data)
                        ext = ORIGINAL_EXTENSIONS.get(fmt)
                        if ext is None:
                            raise ExportError(f"不支持的原始格式：{fmt}")
                        orig_path = original_dir / (base_name + ext)
                        orig_path.write_bytes(data)
                        record["original"] = {
                            "file": f"{ORIGINAL_DIR_NAME}/{orig_path.name}",
                            "format": fmt,
                            "size_bytes": len(data),
                            "http_status": status,
                        }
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
                        record["original"]["width"] = result.original_width
                        record["original"]["height"] = result.original_height
                        record["original"]["frames"] = result.original_frames
                        record["status"] = "ok"
                        successful += 1
                        manifest["ready_total_bytes"] += result.size_bytes
                        manifest["original_total_bytes"] += len(data)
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
                _emit(emit, {"type": "phase", "phase": "package", "text": "正在写入清单、说明并打包 ZIP..."})
                _write_json(session_dir / MANIFEST_NAME, manifest)
                zip_path = output_root / (session_dir.name + ".zip")
                zip_name: str | None = zip_path.name
                # The report must be written before zipping so it is included in
                # the archive; it is rewritten below if ZIP packaging fails.
                _write_report(session_dir, manifest, zip_name)
                try:
                    _zip_session(session_dir, zip_path, lambda t: _log(emit, t))
                    zip_name = zip_path.name
                    manifest["zip"] = str(zip_path)
                    manifest["zip_size_bytes"] = zip_path.stat().st_size
                    _write_json(session_dir / MANIFEST_NAME, manifest)
                    _log(emit, f"ZIP 打包完成：{zip_path.name}（{format_size(zip_path.stat().st_size)}）")
                except Exception as exc:
                    manifest["warnings"].append(f"ZIP 打包失败：{type(exc).__name__}: {exc}")
                    _log(emit, f"ZIP 打包失败（文件夹中的结果仍然保留）：{exc}")
                    manifest["zip"] = None
                    _write_json(session_dir / MANIFEST_NAME, manifest)
                _write_report(session_dir, manifest, zip_name if manifest.get("zip") else None)
                # Rewrite manifest one last time (report omitted self-reference).
                _write_json(session_dir / MANIFEST_NAME, manifest)
                if successful == 0:
                    raise ExportError(
                        "没有成功导出任何表情。失败原因已写入导出说明.txt：\n"
                        + str(session_dir)
                    )
                if cancel_event.is_set():
                    raise CollectionCancelled()
                summary = f"全部完成：成功 {successful} 个，失败 {failed} 个。"
                if manifest["over_limit"]:
                    summary += f" 其中 {manifest['over_limit']} 个在策略允许的压缩后仍超过上限，详见导出说明。"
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
        if zip_path is not None:
            try:
                zip_path.unlink(missing_ok=True)
            except Exception:
                pass
        raise ExportCancelled("已取消导出。")
    except ExportCancelled:
        raise
    except (BrowserUnavailable, DyCollectionError, ExportError):
        raise
    finally:
        if session_dir is not None:
            pass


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
