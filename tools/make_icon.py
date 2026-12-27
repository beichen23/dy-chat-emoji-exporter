"""Generate the app icon (coral gradient + smiling bubble + download arrow)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
ASSETS.mkdir(parents=True, exist_ok=True)


def make_icon() -> Image.Image:
    size = 1024
    pixels = bytearray()
    start = (255, 45, 92)    # coral
    end = (255, 136, 45)     # warm orange
    for y in range(size):
        for x in range(size):
            t = (x * 0.55 + y * 0.45) / size
            pixels.extend((
                int(start[0] + (end[0] - start[0]) * t),
                int(start[1] + (end[1] - start[1]) * t),
                int(start[2] + (end[2] - start[2]) * t),
            ))
    bg = Image.frombytes("RGB", (size, size), bytes(pixels)).convert("RGBA")

    # Subtle lighter highlight on the top-left for depth.
    highlight = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    hd = ImageDraw.Draw(highlight)
    hd.ellipse((-220, -330, 720, 460), fill=(255, 255, 255, 26))
    bg = Image.alpha_composite(bg, highlight)

    mask = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle((32, 32, size - 32, size - 32), radius=208, fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(bg, (0, 0), mask)

    # Smiling speech bubble.
    bubble = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bubble)
    white = (255, 255, 255, 255)
    ink = (27, 31, 48, 255)
    bd.rounded_rectangle((176, 174, 812, 666), radius=155, fill=white)
    bd.polygon([(250, 610), (346, 806), (466, 622)], fill=white)
    # Eyes and smile.
    bd.ellipse((350, 352, 446, 458), fill=ink)
    bd.ellipse((548, 352, 644, 458), fill=ink)
    bd.arc((386, 395, 610, 566), start=8, end=172, fill=ink, width=44)
    out = Image.alpha_composite(out, bubble)

    # Download badge in the lower-right corner.
    badge = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    dd = ImageDraw.Draw(badge)
    cx, cy, r = 772, 782, 158
    dd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255, 255))
    arrow = (255, 45, 92, 255)
    dd.rounded_rectangle((cx - 26, cy - 92, cx + 26, cy + 6), radius=16, fill=arrow)
    dd.polygon([(cx - 88, cy - 14), (cx + 88, cy - 14), (cx, cy + 92)], fill=arrow)
    out = Image.alpha_composite(out, badge)
    return out


def main() -> None:
    icon = make_icon()
    icon.resize((512, 512), Image.LANCZOS).save(ASSETS / "app.png")
    icon.save(ASSETS / "app.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    icon.save(
        ASSETS / "app.icns",
        format="ICNS",
        sizes=[(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512)],
    )
    print(f"wrote {ASSETS / 'app.ico'}, app.icns and app.png")


if __name__ == "__main__":
    main()
