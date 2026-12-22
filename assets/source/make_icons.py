"""Generate the app icons.

Usage (macOS/Linux/Windows with Pillow installed):
    python assets/source/make_icons.py

The checked-in icon.ico / icon.icns / icon.png are generated from this script.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
FONT_CANDIDATES = [
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def _gradient(size: int, start: tuple[int, int, int], end: tuple[int, int, int]) -> Image.Image:
    image = Image.new("RGB", (size, size), start)
    draw = ImageDraw.Draw(image)
    for y in range(size):
        t = y / max(1, size - 1)
        color = tuple(
            round(a + (b - a) * t) for a, b in zip(start, end, strict=True)
        )
        draw.line([(0, y), (size, y)], fill=color)
    # Diagonal light band makes the small-size rendering less flat.
    overlay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    odraw.polygon(
        [(0, int(size * 0.64)), (size, int(size * 0.2)), (size, 0), (0, int(size * 0.42))],
        fill=(255, 255, 255, 26),
    )
    return Image.alpha_composite(image.convert("RGBA"), overlay)


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def build_icon(size: int = 1024) -> Image.Image:
    image = _gradient(size, (255, 151, 48), (243, 83, 8))
    # Rounded app tile mask.
    mask = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask)
    radius = int(size * 0.22)
    md.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    image.putalpha(mask)

    draw = ImageDraw.Draw(image)
    # Ticket body with side notches.  Colours use the same orange as the tile
    # so the notches look cut out even with the gradient behind them.
    left, top, right, bottom = (int(size * 0.22), int(size * 0.18), int(size * 0.78), int(size * 0.82))
    notch = int(size * 0.075)
    ticket_radius = int(size * 0.07)
    draw.rounded_rectangle((left, top, right, bottom), radius=ticket_radius, fill=(255, 250, 241, 255))
    mid_y = (top + bottom) // 2
    draw.ellipse((left - notch, mid_y - notch, left + notch, mid_y + notch), fill=(251, 112, 24, 255))
    draw.ellipse((right - notch, mid_y - notch, right + notch, mid_y + notch), fill=(251, 112, 24, 255))
    # A thin dashed divider hints at a ticket stub without hurting the icon at
    # 32px.
    dash_y = int(size * 0.69)
    for x in range(int(size * 0.29), int(size * 0.72), int(size * 0.06)):
        draw.rounded_rectangle(
            (x, dash_y, x + int(size * 0.03), dash_y + int(size * 0.012)),
            radius=int(size * 0.006),
            fill=(245, 141, 65, 150),
        )

    font = _load_font(int(size * 0.38))
    text = "芒"
    bbox = draw.textbbox((0, 0), text, font=font)
    text_w = bbox[2] - bbox[0]
    text_x = (size - text_w) / 2 - bbox[0]
    text_y = int(size * 0.405) - bbox[1]
    draw.text((text_x + max(2, size // 220), text_y + max(2, size // 220)), text, font=font, fill=(231, 86, 0, 60))
    draw.text((text_x, text_y), text, font=font, fill=(231, 78, 0, 255))
    return image


def main() -> None:
    icon = build_icon()
    png = ROOT / "icon.png"
    ico = ROOT / "icon.ico"
    icns = ROOT / "icon.icns"
    icon.save(png)

    icon_sizes = [16, 24, 32, 48, 64, 128, 256]
    ico_images = [icon.resize((s, s), Image.LANCZOS) for s in icon_sizes]
    ico_images[-1].save(ico, format="ICO", sizes=[(s, s) for s in icon_sizes])

    if shutil.which("iconutil"):
        with tempfile.TemporaryDirectory() as tmp:
            iconset = Path(tmp) / "icon.iconset"
            iconset.mkdir()
            for point_size in (16, 32, 128, 256, 512):
                for scale, suffix in ((1, ""), (2, "@2x")):
                    pixels = point_size * scale
                    target = iconset / f"icon_{point_size}x{point_size}{suffix}.png"
                    icon.resize((pixels, pixels), Image.LANCZOS).save(target)
            subprocess.run(
                ["iconutil", "-c", "icns", str(iconset), "-o", str(icns)],
                check=True,
            )


if __name__ == "__main__":
    main()
