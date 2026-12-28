"""Turn downloaded dy sticker images into WeChat/QQ-friendly files.

dy favorites are WebP images. Animated stickers are usually animated WebP
with a `.awebp` CDN suffix; static stickers are plain `.webp` (sometimes `.png`).
The exporter deliberately keeps a copy of the untouched original and creates:

* animated  -> GIF (infinite loop, transparency kept, frame delays preserved)
* static    -> PNG

``max_bytes`` is a ceiling, never a quality target. Three policies are
available: quality-first (only reduce dimensions when needed), size-first
(also drop frames and reduce colours), or a custom combination.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from io import BytesIO
import math
from pathlib import Path
import struct
from typing import Callable, Iterable, Sequence

from PIL import Image


DEFAULT_MAX_BYTES = 4_500_000
DEFAULT_GIF_MAX_SIDE = 240
MIN_GIF_SIDE = 96
MAX_STORED_FRAMES = 500
COMPRESSION_QUALITY = "quality"
COMPRESSION_SIZE = "size"
COMPRESSION_CUSTOM = "custom"
COMPRESSION_LABELS = {
    COMPRESSION_QUALITY: "画质优先",
    COMPRESSION_SIZE: "体积优先",
    COMPRESSION_CUSTOM: "自定义",
}
DEFAULT_COMPRESSION = COMPRESSION_QUALITY


@dataclass(frozen=True)
class CompressionPolicy:
    """How hard the converter may work to fit the byte ceiling."""

    strategy: str = DEFAULT_COMPRESSION
    allow_resize: bool = True
    allow_drop_frames: bool = False
    allow_palette_reduce: bool = False

    def __post_init__(self) -> None:
        strategy = str(self.strategy or DEFAULT_COMPRESSION).strip().lower()
        if strategy not in COMPRESSION_LABELS:
            strategy = DEFAULT_COMPRESSION
        object.__setattr__(self, "strategy", strategy)
        if strategy == COMPRESSION_QUALITY:
            object.__setattr__(self, "allow_resize", True)
            object.__setattr__(self, "allow_drop_frames", False)
            object.__setattr__(self, "allow_palette_reduce", False)
        elif strategy == COMPRESSION_SIZE:
            object.__setattr__(self, "allow_resize", True)
            object.__setattr__(self, "allow_drop_frames", True)
            object.__setattr__(self, "allow_palette_reduce", True)
        else:
            object.__setattr__(self, "allow_resize", bool(self.allow_resize))
            object.__setattr__(self, "allow_drop_frames", bool(self.allow_drop_frames))
            object.__setattr__(self, "allow_palette_reduce", bool(self.allow_palette_reduce))

    @property
    def label(self) -> str:
        return COMPRESSION_LABELS.get(self.strategy, self.strategy)

    def to_dict(self) -> dict[str, object]:
        return {
            "strategy": self.strategy,
            "label": self.label,
            "allow_resize": self.allow_resize,
            "allow_drop_frames": self.allow_drop_frames,
            "allow_palette_reduce": self.allow_palette_reduce,
        }


class ConversionError(RuntimeError):
    """Raised when downloaded bytes cannot be converted."""


@dataclass
class ConversionResult:
    kind: str  # "gif" or "png"
    width: int
    height: int
    frames: int
    duration_ms: int
    size_bytes: int
    original_format: str
    original_width: int
    original_height: int
    original_frames: int
    original_size_bytes: int
    note: str = ""
    strategy: str = DEFAULT_COMPRESSION
    colors: int = 256
    within_limit: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


def sniff_format(data: bytes) -> str:
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:2] == b"\xff\xd8":
        return "jpeg"
    if data[:4] == b"II*\x00" or data[:4] == b"MM\x00*":
        return "tiff"
    if data[:2] == b"BM":
        return "bmp"
    return "unknown"


def parse_webp_durations(data: bytes) -> list[int]:
    """Read per-frame durations (ms) from WebP ANMF chunks.

    Pillow 12.3 does not expose WebP frame durations reliably, so read them
    straight from the container. Each ANMF payload starts with a 16-byte frame
    header; the 24-bit little-endian duration lives at bytes 12..15.
    """
    if sniff_format(data) != "webp":
        return []
    durations: list[int] = []
    pos = 12
    total = len(data)
    while pos + 8 <= total:
        fourcc = data[pos : pos + 4]
        size = struct.unpack_from("<I", data, pos + 4)[0]
        if fourcc == b"ANMF" and size >= 16:
            base = pos + 8
            durations.append(
                data[base + 12] | (data[base + 13] << 8) | (data[base + 14] << 16)
            )
        pos += 8 + size + (size & 1)
    return durations


def _webp_loop(data: bytes) -> int:
    """Return the animated WebP loop count (0 = infinite)."""
    if sniff_format(data) != "webp":
        return 0
    pos = 12
    total = len(data)
    while pos + 8 <= total:
        fourcc = data[pos : pos + 4]
        size = struct.unpack_from("<I", data, pos + 4)[0]
        if fourcc == b"ANIM" and size >= 6:
            return struct.unpack_from("<H", data, pos + 8 + 4)[0]
        pos += 8 + size + (size & 1)
    return 0


def _normalise_durations(raw: Sequence[int], count: int) -> list[int]:
    values = [int(v or 0) for v in raw[:count]]
    if len(values) < count:
        values.extend([0] * (count - len(values)))
    positive = [v for v in values if v > 0]
    if not positive:
        return [100] * count
    fallback = int(sum(positive) / len(positive))
    return [v if v > 0 else fallback for v in values]


def _frame_durations(im: Image.Image, data: bytes, count: int) -> list[int]:
    """Extract durations for a multi-frame image in any supported format."""
    if sniff_format(data) == "webp":
        values = parse_webp_durations(data)
        if len(values) < count:
            # Some malformed/edge WebPs may not expose every ANMF. Fill from
            # Pillow's info or a sane default rather than dropping animation.
            extra = []
            for i in range(count):
                try:
                    im.seek(i)
                    extra.append(int(im.info.get("duration") or 0))
                except Exception:
                    extra.append(0)
            values = values + extra[len(values) :]
        return _normalise_durations(values, count)

    values = []
    for i in range(count):
        try:
            im.seek(i)
            values.append(int(im.info.get("duration") or 0))
        except Exception:
            values.append(0)
    return _normalise_durations(values, count)


def _resize_frame(frame: Image.Image, max_side: int) -> Image.Image:
    w, h = frame.size
    longest = max(w, h)
    if longest <= max_side or longest <= 0:
        return frame
    scale = max_side / float(longest)
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    return frame.resize(size, Image.Resampling.LANCZOS)


def _drop_frames(
    frames: Sequence[Image.Image], durations: Sequence[int], step: int
) -> tuple[list[Image.Image], list[int]]:
    if step <= 1:
        return list(frames), list(durations)
    out_frames: list[Image.Image] = []
    out_durations: list[int] = []
    n = len(frames)
    for i in range(0, n, step):
        out_frames.append(frames[i])
        out_durations.append(sum(durations[i : min(i + step, n)]))
    return out_frames, out_durations


def _quantize_rgba_frame(frame: Image.Image, colors: int) -> Image.Image:
    """Quantize one RGBA frame to a P frame while keeping 1-bit transparency.

    Pillow's built-in RGBA -> GIF path only offers a 256-colour palette. When a
    smaller palette is requested, quantize RGB ourselves and add one dedicated
    transparent palette slot. Pixels with alpha < 128 become transparent.
    """
    colors = max(2, min(255, int(colors)))
    alpha = frame.getchannel("A")
    has_transparency = alpha.getextrema()[0] < 128

    if not has_transparency:
        return frame.convert("RGB").quantize(
            colors=colors,
            method=Image.Quantize.MEDIANCUT,
            dither=Image.Dither.FLOYDSTEINBERG,
        )

    rgb = frame.convert("RGB")
    q = rgb.quantize(
        colors=max(2, colors - 1),
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.FLOYDSTEINBERG,
    )
    palette = list(q.getpalette() or [])
    used = max(1, colors - 1)
    if len(palette) < used * 3:
        palette.extend([0] * (used * 3 - len(palette)))
    palette = palette[: used * 3]
    transparent_index = used
    # Pad with a transparent-colour placeholder. GIF only needs the index to
    # be marked transparent; RGB bytes for that slot are ignored.
    palette.extend([0, 0, 0])
    while len(palette) % 3:
        palette.append(0)

    raw = bytearray(q.tobytes())
    mask = alpha.point(lambda a: 255 if a < 128 else 0).tobytes()
    for i, flag in enumerate(mask):
        if flag:
            raw[i] = transparent_index

    out = Image.frombytes("P", frame.size, bytes(raw))
    out.putpalette(palette)
    out.info["transparency"] = transparent_index
    return out


def encode_gif(
    frames: Sequence[Image.Image],
    durations: Sequence[int],
    *,
    colors: int = 256,
    loop: int = 0,
) -> bytes:
    """Encode RGBA frames into an animated GIF and return its bytes."""
    if not frames:
        raise ConversionError("没有可编码的动画帧")
    colors = max(2, min(256, int(colors)))
    if colors < 256:
        seq: list[Image.Image] = [_quantize_rgba_frame(f, colors) for f in frames]
    else:
        seq = list(frames)
    # GIF delays are centisecond-resolution; Pillow rounds to 10 ms. Clamp to
    # avoid zero-delay frames that browsers/WeChat decoders may skip or slow.
    delays = [max(20, int(d)) for d in durations]
    buf = BytesIO()
    seq[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=seq[1:],
        duration=delays,
        loop=max(0, int(loop)),
        disposal=2,
        optimize=True,
    )
    return buf.getvalue()


def encode_static_png(image: Image.Image) -> bytes:
    """Encode a static image as PNG, preserving alpha when present."""
    has_alpha = image.mode in ("RGBA", "LA") or "transparency" in image.info
    if has_alpha:
        if image.mode != "RGBA":
            image = image.convert("RGBA")
        # Drop an all-opaque alpha channel to make the PNG smaller.
        if image.getchannel("A").getextrema()[0] == 255:
            image = image.convert("RGB")
    elif image.mode != "RGB":
        image = image.convert("RGB")
    buf = BytesIO()
    image.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _encode_animated(
    frames_base: Sequence[Image.Image],
    durations_base: Sequence[int],
    *,
    limit: int,
    loop: int,
    initial_step: int,
    source_frames: int,
    src_size: tuple[int, int],
    src_format: str,
    src_bytes: int,
    policy: CompressionPolicy,
) -> tuple[bytes, ConversionResult]:
    """Fit the byte ceiling using the quality reductions allowed by ``policy``."""
    base_side = max(frames_base[0].size)
    side = base_side
    step = 1
    colors = 256
    best_bytes: bytes | None = None
    best_meta: tuple[int, int, int, int] = (base_side, 1, 256, 0)
    attempts = 0
    notes: list[str] = []

    if initial_step > 1:
        notes.append(f"原图帧多，按每 {initial_step} 帧取样")

    while attempts < 24:
        attempts += 1
        frames = [_resize_frame(f, side) for f in frames_base]
        durs = list(durations_base)
        if step > 1:
            frames, durs = _drop_frames(frames, durs, step)
        blob = encode_gif(frames, durs, colors=colors, loop=loop)
        if best_bytes is None or len(blob) < len(best_bytes):
            best_bytes = blob
            best_meta = (side, step, colors, len(frames))
        if len(blob) <= limit:
            break

        # Not small enough: choose the next reduction the policy allows.
        if step == 1:
            if policy.allow_resize and side > 140:
                ratio = math.sqrt(limit / float(len(blob))) * 0.94
                new_side = max(140, min(side - 8, int(side * ratio)))
                if new_side < side:
                    side = new_side
                    continue
            if policy.allow_drop_frames:
                step = 2
                notes.append("抽帧至约 1/2")
                continue

        if step < 4:
            if policy.allow_resize and side > MIN_GIF_SIDE:
                ratio = math.sqrt(limit / float(len(blob))) * 0.94
                new_side = max(MIN_GIF_SIDE, min(side - 8, int(side * ratio)))
                if new_side < side:
                    side = new_side
                    continue
            if policy.allow_drop_frames:
                step = 4
                notes.append("抽帧至约 1/4")
                continue

        if policy.allow_palette_reduce and colors > 96:
            colors = 96
            notes.append("降低颜色数")
            continue
        if policy.allow_resize and side > 80:
            side = max(80, int(side * 0.85))
            continue
        if policy.allow_drop_frames and step < 8:
            step = 8
            notes.append("大幅抽帧")
            continue
        if policy.allow_palette_reduce and colors > 64:
            colors = 64
            continue
        if policy.allow_resize and side > 64:
            side = 64
            continue
        break

    assert best_bytes is not None
    final_side, final_step, final_colors, final_frames = best_meta
    final_frames_img = [_resize_frame(f, final_side) for f in frames_base]
    final_durs = list(durations_base)
    if final_step > 1:
        final_frames_img, final_durs = _drop_frames(
            final_frames_img, final_durs, final_step
        )
    width, height = final_frames_img[0].size
    if final_side < base_side:
        notes.append(f"缩小至 {final_side}px")
    if final_colors < 256:
        notes.append(f"颜色数 {final_colors}")
    if len(best_bytes) > limit:
        if policy.strategy == COMPRESSION_QUALITY:
            notes.append("已缩到最低档仍超过上限；画质优先不抽帧、不降色")
        elif policy.strategy == COMPRESSION_CUSTOM:
            notes.append("已尽力压缩但仍超过上限")
        else:
            notes.append("已尽力压缩但仍超过上限")

    result = ConversionResult(
        kind="gif",
        width=width,
        height=height,
        frames=len(final_frames_img),
        duration_ms=sum(final_durs),
        size_bytes=len(best_bytes),
        original_format=src_format,
        original_width=src_size[0],
        original_height=src_size[1],
        original_frames=source_frames,
        original_size_bytes=src_bytes,
        note="，".join(dict.fromkeys(n for n in notes if n)),
        strategy=policy.strategy,
        colors=final_colors,
        within_limit=len(best_bytes) <= limit,
    )
    return best_bytes, result


def convert_bytes_to_files(
    data: bytes,
    output_stem: str | Path,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    gif_max_side: int = DEFAULT_GIF_MAX_SIDE,
    compression_strategy: str = DEFAULT_COMPRESSION,
    allow_resize: bool = True,
    allow_drop_frames: bool = False,
    allow_palette_reduce: bool = False,
) -> tuple[Path, ConversionResult]:
    """Convert raw original image bytes and write the send-ready file.

    ``output_stem`` must not include the extension; ``.gif`` or ``.png`` will
    be appended in the same directory.
    """
    stem = Path(output_stem)
    stem.parent.mkdir(parents=True, exist_ok=True)
    fmt = sniff_format(data)
    if fmt == "unknown":
        raise ConversionError("下载到的文件不是可识别的图片（可能链接已过期）")
    if max_bytes < 50_000:
        max_bytes = 50_000
    gif_max_side = max(64, int(gif_max_side))
    policy = CompressionPolicy(
        strategy=compression_strategy,
        allow_resize=allow_resize,
        allow_drop_frames=allow_drop_frames,
        allow_palette_reduce=allow_palette_reduce,
    )

    try:
        im = Image.open(BytesIO(data))
        im.load()
    except Exception as exc:
        raise ConversionError(f"图片解码失败：{exc}") from exc

    n_frames = int(getattr(im, "n_frames", 1) or 1)
    src_w, src_h = im.size
    if n_frames <= 1:
        frame = im.copy()
        if getattr(im, "is_animated", False):
            try:
                im.seek(0)
            except Exception:
                pass
            frame = im.copy()
        image = frame.convert("RGBA") if (
            frame.mode in ("RGBA", "LA") or "transparency" in frame.info
        ) else frame.convert("RGB")
        png = encode_static_png(image)
        note = ""
        can_shrink_png = policy.strategy != COMPRESSION_CUSTOM or policy.allow_resize
        while len(png) > max_bytes and max(image.size) > 96 and can_shrink_png:
            ratio = math.sqrt(max_bytes / float(len(png))) * 0.92
            new_side = max(96, int(max(image.size) * min(ratio, 0.9)))
            if new_side >= max(image.size):
                new_side = max(96, max(image.size) - 16)
            image = _resize_frame(image, new_side)
            png = encode_static_png(image)
            note = f"原 PNG 过大，缩小至 {max(image.size)}px"
        if len(png) > max_bytes:
            if policy.strategy == COMPRESSION_CUSTOM and not policy.allow_resize:
                note = (note + "；" if note else "") + "超过上限；自定义模式未启用缩小画面"
            else:
                note = (note + "；" if note else "") + "已尽力压缩但仍超过上限"
        out = stem.with_suffix(".png")
        out.write_bytes(png)
        return out, ConversionResult(
            kind="png",
            width=image.size[0],
            height=image.size[1],
            frames=1,
            duration_ms=0,
            size_bytes=len(png),
            original_format=fmt,
            original_width=src_w,
            original_height=src_h,
            original_frames=1,
            original_size_bytes=len(data),
            note=note,
            strategy=policy.strategy,
            colors=0,
            within_limit=len(png) <= max_bytes,
        )

    # Size-first decodes at a small working size. The other policies decode at
    # the original size so untouched frames keep their original detail.
    # Very long animations are subsampled at decode time to keep memory bounded.
    try:
        durations_all = _frame_durations(im, data, n_frames)
    except Exception:
        durations_all = [100] * n_frames
    step0 = max(1, math.ceil(n_frames / MAX_STORED_FRAMES))
    frames_base: list[Image.Image] = []
    durations_base: list[int] = []
    try:
        for i in range(0, n_frames, step0):
            im.seek(i)
            frame = im.convert("RGBA")
            if policy.strategy == COMPRESSION_SIZE:
                frame = _resize_frame(frame, gif_max_side)
            frames_base.append(frame)
            durations_base.append(sum(durations_all[i : min(i + step0, n_frames)]))
    except Exception as exc:
        raise ConversionError(f"动图帧解码失败：{exc}") from exc
    if not frames_base:
        raise ConversionError("动图没有可用帧")
    loop = 0
    if fmt == "gif":
        try:
            loop = int(im.info.get("loop") or 0)
        except Exception:
            loop = 0
    elif fmt == "webp":
        loop = _webp_loop(data)
    if loop < 0:
        loop = 0

    blob, result = _encode_animated(
        frames_base,
        durations_base,
        limit=int(max_bytes),
        loop=loop,
        initial_step=step0,
        source_frames=n_frames,
        src_size=(src_w, src_h),
        src_format=fmt,
        src_bytes=len(data),
        policy=policy,
    )
    out = stem.with_suffix(".gif")
    out.write_bytes(blob)
    return out, result


class ConversionCancelled(Exception):
    """Cancelled by the caller between frames/items."""


__all__ = [
    "COMPRESSION_CUSTOM",
    "COMPRESSION_LABELS",
    "COMPRESSION_QUALITY",
    "COMPRESSION_SIZE",
    "CompressionPolicy",
    "ConversionCancelled",
    "ConversionError",
    "ConversionResult",
    "DEFAULT_COMPRESSION",
    "DEFAULT_GIF_MAX_SIDE",
    "DEFAULT_MAX_BYTES",
    "convert_bytes_to_files",
    "encode_gif",
    "encode_static_png",
    "parse_webp_durations",
    "sniff_format",
]
