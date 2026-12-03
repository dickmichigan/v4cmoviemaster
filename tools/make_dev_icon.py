"""Build the dev-build app icons from moviemaster/assets/icon.png: Robert in greyscale with glowing
green eyes.

    python tools/make_dev_icon.py

Writes moviemaster/assets/icon_dev.png (large sizes) and icon_dev_small.png (48 px and below, where
the eyes are drawn bigger so they still show). Dev builds use them (see moviemaster/icon.py).
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

ASSETS = Path(__file__).resolve().parent.parent / "moviemaster" / "assets"
EYES = ((172, 81.5), (228, 81.5))          # pupil centres in icon.png (378 × 283)
K = 8                                       # supersampling


def make(core: float, glow: float, blur: float, glow_alpha: int, highlight: float) -> Image.Image:
    src = Image.open(ASSETS / "icon.png").convert("RGBA")
    r, g, b, a = src.split()
    grey = ImageOps.autocontrast(Image.merge("RGB", (r, g, b)).convert("L"), cutoff=0.5)
    base = Image.merge("RGBA", (grey, grey, grey, a))
    w, h = base.size
    big = base.resize((w * K, h * K), Image.LANCZOS)
    halo = Image.new("RGBA", big.size, (0, 0, 0, 0))
    dots = Image.new("RGBA", big.size, (0, 0, 0, 0))
    dh, dd = ImageDraw.Draw(halo), ImageDraw.Draw(dots)
    for x, y in EYES:
        cx, cy = x * K, y * K
        rr = glow * K
        dh.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(60, 255, 110, glow_alpha))
        rr = core * K
        dd.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(70, 255, 120, 255))
        if highlight:
            rr, ox, oy = highlight * K, -0.25 * core * K, -0.3 * core * K
            dd.ellipse([cx + ox - rr, cy + oy - rr, cx + ox + rr, cy + oy + rr], fill=(220, 255, 225, 255))
    halo = halo.filter(ImageFilter.GaussianBlur(blur * K))
    out = Image.alpha_composite(Image.alpha_composite(big, halo), dots).resize((w, h), Image.LANCZOS)
    out.putalpha(a)
    return out


def main() -> None:
    make(core=2.6, glow=7, blur=3.2, glow_alpha=110, highlight=1.0).save(ASSETS / "icon_dev.png")
    make(core=8.5, glow=15, blur=5, glow_alpha=150, highlight=0).save(ASSETS / "icon_dev_small.png")
    print("wrote", ASSETS / "icon_dev.png", "and", ASSETS / "icon_dev_small.png")


if __name__ == "__main__":
    main()
