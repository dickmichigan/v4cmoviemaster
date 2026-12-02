"""Builds the app's optional "Robert" backgrounds from the app icon (moviemaster/assets/icon.png):
moviemaster/assets/robert_bg.png (normal) and robert_bg_evil.png ("Evil mode": the negative).
Run it again after changing the icon:

    python tools/make_robert_background.py

Steps: standard Lanczos scaling (no AI upscaling) to 1440 px tall -> (Evil mode: negative) -> black and white ->
strong contrast curve -> posterized -> film grain -> a 45-degree newsprint halftone dot screen -> a
little speckle; in Evil mode the pupils glow (a solid bright core with a soft halo, in a darkened eye). Earlier
versions are kept in tools/robert_backups/. The
result is greyscale: black means "no effect" and the white dots are what the app blends over the
window (tinted with the theme's colours; see theme.RobertBackground). Needs Pillow and numpy (both
only for this script, not for the app).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "moviemaster" / "assets" / "icon.png"
DST = ROOT / "moviemaster" / "assets" / "robert_bg.png"
DST_EVIL = ROOT / "moviemaster" / "assets" / "robert_bg_evil.png"

HEIGHT = 1440          # "1440p"
CONTRAST = 1.7         # S-curve strength around mid-grey (1 = none)
CUTOFF = 3             # % of darkest / brightest pixels clipped by autocontrast
LEVELS = 4             # posterize bands
CELL = 7.0             # halftone cell size in px (at 1440p)
ANGLE = 45.0           # classic newsprint screen angle
GRAIN = 0.08           # film grain before screening (0..1 of full range)
SPECKLE = 0.012        # stray ink specks after screening (share of pixels)
SEED = 1440            # fixed: the same output every time
# Evil mode: the pupils, in icon.png pixels (x, y), and how big they glow (also icon pixels)
PUPILS = ((169.0, 81.0), (228.0, 82.0))
PUPIL_CORE = 2.8       # solid bright centre
PUPIL_GLOW = 4.5       # soft halo around it
PUPIL_DARK = 10.0      # the eye around it is darkened, so the pupil pops


def build(src: Path = SRC, dst: Path = DST, negative: bool = False) -> Path:
    rng = np.random.default_rng(SEED)
    im = Image.open(src).convert("RGBA")
    k = HEIGHT / im.height                                              # icon px -> output px
    w = round(im.width * HEIGHT / im.height)
    im = im.resize((w, HEIGHT), Image.Resampling.LANCZOS)            # standard scaling

    alpha = np.asarray(im.getchannel("A"), dtype=np.float32) / 255.0
    rgb = im.convert("RGB")
    if negative:
        rgb = ImageOps.invert(rgb)                                      # Evil mode: negative
    grey = ImageOps.autocontrast(rgb.convert("L"), cutoff=CUTOFF)       # black and white
    grey = grey.filter(ImageFilter.GaussianBlur(1.2))
    g = np.asarray(grey, dtype=np.float32) / 255.0
    g = 1.0 / (1.0 + np.exp(-CONTRAST * 4.0 * (g - 0.5)))                # contrast S-curve
    g = (g - g.min()) / max(1e-6, g.max() - g.min())

    g = np.round(g * (LEVELS - 1)) / (LEVELS - 1)                       # posterize
    g = np.clip(g + rng.normal(0.0, GRAIN, g.shape), 0.0, 1.0)          # grain

    # halftone: a dot per cell of a 45-degree grid, its area proportional to the brightness
    yy, xx = np.mgrid[0:g.shape[0], 0:g.shape[1]].astype(np.float32)
    core = np.zeros_like(g)
    if negative:                                                        # Evil mode: glowing pupils
        for px, py in PUPILS:
            d = np.hypot(xx - px * k, yy - py * k) / k                  # distance in icon pixels
            g = g * (1.0 - 0.8 * np.exp(-(d / PUPIL_DARK) ** 4))         # dark socket around it
            g = np.maximum(g, np.exp(-(d / PUPIL_GLOW) ** 2))           # halo: bright, still dotted
            core = np.maximum(core, np.clip((PUPIL_CORE - d) * 1.5, 0.0, 1.0))
    a = np.deg2rad(ANGLE)
    u = (xx * np.cos(a) + yy * np.sin(a)) / CELL
    v = (-xx * np.sin(a) + yy * np.cos(a)) / CELL
    du, dv = u - np.floor(u) - 0.5, v - np.floor(v) - 0.5
    dist = np.sqrt(du * du + dv * dv)                                   # 0 at the cell centre
    radius = np.sqrt(np.clip(g, 0.0, 1.0) / np.pi) * 1.05                # dot area = brightness
    ink = np.clip((radius - dist) * CELL * 1.6 + 0.5, 0.0, 1.0)         # soft-edged (antialiased) dots

    speck = rng.random(g.shape) < SPECKLE                               # paper fibres / dust
    ink = np.where(speck, 1.0 - ink * 0.6, ink)
    ink = np.maximum(ink, core)                                         # solid pupils (Evil mode)
    out = (ink * alpha * 255.0).round().astype(np.uint8)                # nothing outside the figure
    Image.fromarray(out, "L").save(dst, optimize=True)
    return dst


if __name__ == "__main__":
    for p in (build(), build(dst=DST_EVIL, negative=True)):
        print(f"wrote {p} ({p.stat().st_size // 1024} KiB)")
