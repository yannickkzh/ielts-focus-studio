# -*- coding: utf-8 -*-
"""Generate a clean multi-size Windows .ico icon for IELTS Focus Studio (target-agnostic)."""

import math
import os
from PIL import Image, ImageDraw, ImageFont

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_PATH = os.path.join(OUT_DIR, "app_icon.ico")
ASSETS_DIR = os.path.join(OUT_DIR, "assets")
PREVIEW_PATH = os.path.join(ASSETS_DIR, "icon.png")


def load_bold_font(size: int):
    candidates = [
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\calibrib.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def render_icon(size: int = 512) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bg_draw = ImageDraw.Draw(img)

    pad = int(size * 0.04)
    radius = int(size * 0.22)
    bg_draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(15, 23, 42, 255),
        outline=(59, 130, 246, 175),
        width=max(2, int(size * 0.018)),
    )

    cx, cy = size // 2, size // 2
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow)
    for i in range(8, 0, -1):
        r = int(size * (0.14 + i * 0.036))
        g_draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(16, 185, 129, 9))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img)

    # Track ring
    ring_pad = int(size * 0.14)
    ring_w = max(8, int(size * 0.072))
    bbox = [ring_pad, ring_pad, size - ring_pad, size - ring_pad]
    draw.arc(bbox, start=0, end=360, fill=(30, 41, 59, 255), width=ring_w)

    # Progress arc (emerald -> cyan -> blue)
    start_deg = -90
    total_sweep = 278
    steps = 90
    for s in range(steps):
        t = s / float(steps - 1)
        if t < 0.5:
            u = t * 2.0
            r = int(16 + (6 - 16) * u)
            g = int(185 + (182 - 185) * u)
            b = int(129 + (212 - 129) * u)
        else:
            u = (t - 0.5) * 2.0
            r = int(6 + (59 - 6) * u)
            g = int(182 + (130 - 182) * u)
            b = int(212 + (246 - 212) * u)
        a0 = start_deg + t * total_sweep
        a1 = a0 + (total_sweep / steps) + 1.5
        draw.arc(bbox, start=a0, end=a1, fill=(r, g, b, 255), width=ring_w)

    # Rounded end caps
    ring_r = (size - 2 * ring_pad - ring_w) / 2.0
    for deg, col in [(start_deg, (16, 185, 129, 255)), (start_deg + total_sweep, (59, 130, 246, 255))]:
        rad = math.radians(deg)
        px = cx + ring_r * math.cos(rad)
        py = cy + ring_r * math.sin(rad)
        cr = ring_w / 2.0
        draw.ellipse([px - cr, py - cr, px + cr, py + cr], fill=col)

    # Generic crisp wordmark "IELTS" + minimal "FOCUS" pill (no hardcoded target band)
    font_main = load_bold_font(int(size * 0.19))
    text = "IELTS"
    tb = draw.textbbox((0, 0), text, font=font_main)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    tx = cx - tw / 2.0 - tb[0]
    ty = cy - th / 2.0 - tb[1] - int(size * 0.045)
    draw.text((tx, ty), text, font=font_main, fill=(248, 250, 252, 255))

    font_sub = load_bold_font(int(size * 0.072))
    sub = "FOCUS"
    sb = draw.textbbox((0, 0), sub, font=font_sub)
    sw, sh = sb[2] - sb[0], sb[3] - sb[1]
    sx = cx - sw / 2.0 - sb[0]
    sy = cy + int(size * 0.125) - sb[1]
    pill_px = int(size * 0.042)
    pill_py = int(size * 0.016)
    draw.rounded_rectangle(
        [cx - sw / 2.0 - pill_px, sy + sb[1] - pill_py, cx + sw / 2.0 + pill_px, sy + sb[1] + sh + pill_py],
        radius=int(size * 0.04),
        fill=(16, 185, 129, 235),
    )
    draw.text((sx, sy), sub, font=font_sub, fill=(255, 255, 255, 255))

    return img


def main():
    os.makedirs(ASSETS_DIR, exist_ok=True)
    base = render_icon(512)
    base.save(PREVIEW_PATH, format="PNG")
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base.save(ICON_PATH, format="ICO", sizes=sizes)
    print(f"[OK] Icon generated: {ICON_PATH}")
    print(f"[OK] Preview saved:  {PREVIEW_PATH}")


if __name__ == "__main__":
    main()
