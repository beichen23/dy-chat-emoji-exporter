"""Generate the repository's original, synthetic test pictures.

No platform stickers or third-party artwork are used.  Every pixel is drawn by
this script with Pillow so the public test fixtures have a clear provenance.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures"


def _face(size: int, phase: float, color: tuple[int, int, int]) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    bounce = round(4 * math.sin(phase * 2 * math.pi))
    pad = max(8, size // 10)
    box = (pad, pad + bounce, size - pad, size - pad + bounce)
    draw.ellipse(box, fill=(*color, 255), outline=(32, 42, 60, 255), width=max(2, size // 24))
    eye_y = round(size * 0.43 + bounce)
    eye_dx = round(size * 0.16)
    eye_r = max(3, size // 24)
    for dx in (-eye_dx, eye_dx):
        draw.ellipse(
            (size // 2 + dx - eye_r, eye_y - eye_r, size // 2 + dx + eye_r, eye_y + eye_r),
            fill=(32, 42, 60, 255),
        )
    mouth_box = (
        round(size * 0.32),
        round(size * 0.57 + bounce),
        round(size * 0.68),
        round(size * 0.74 + bounce),
    )
    draw.arc(mouth_box, 20, 160, fill=(32, 42, 60, 255), width=max(2, size // 32))
    return image


def _write_animation(name: str, color: tuple[int, int, int], size: int, frames: int, step_ms: int) -> None:
    images = [_face(size, frame / frames, color) for frame in range(frames)]
    images[0].save(
        OUT / name,
        format="WEBP",
        save_all=True,
        append_images=images[1:],
        duration=step_ms,
        loop=0,
        lossless=True,
        background=(0, 0, 0, 0),
        method=4,
    )


def _write_static(name: str) -> None:
    image = Image.new("RGBA", (480, 300), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((18, 18, 462, 282), radius=36, fill=(224, 242, 255, 255), outline=(20, 116, 168, 255), width=5)
    draw.ellipse((58, 82, 158, 182), fill=(255, 193, 94, 255))
    draw.ellipse((166, 146, 306, 286), fill=(107, 197, 152, 255))
    draw.polygon([(310, 78), (354, 164), (438, 128), (400, 210), (288, 196)], fill=(187, 144, 236, 255))
    draw.text((28, 236), "ORIGINAL TEST ART", fill=(22, 48, 72, 255))
    image.save(OUT / name, format="PNG")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    _write_animation("dy表情_01.webp", (85, 190, 255), 120, 8, 80)
    _write_animation("dy表情_02.webp", (255, 160, 90), 160, 28, 70)
    _write_static("dy表情_03.png")
    _write_animation("dy表情_04.webp", (240, 120, 190), 132, 10, 90)
    for path in sorted(OUT.iterdir()):
        print(f"{path.name}: {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
