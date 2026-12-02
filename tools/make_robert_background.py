"""Builds the app's optional "Robert" backgrounds from the app icon (moviemaster/assets/icon.png):
moviemaster/assets/robert_bg.png (normal) and robert_bg_evil.png ("Evil mode": the negative).
Run it again after changing the icon:

    python tools/make_robert_background.py

Steps: standard Lanczos scaling (no AI upscaling) to 1440 px tall -> (Evil mode: negative) -> black and white ->
strong contrast curve -> posterized -> film grain -> a 45-degree newsprint halftone dot screen -> a
little speckle. The teeth (traced from the icon) are lifted to full brightness (dark in Evil mode)
with their own detail and a contrasting lip line, and the pupils are drawn as solid discs on top, so
both stay distinct. Earlier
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
# Features kept crisp (drawn solid, not as halftone dots), in icon.png pixels:
PUPILS = ((169.0, 81.0), (228.0, 82.0))   # centres
PUPIL_R = 2.8                              # radius: a clean disc, dark (normal) / bright (Evil mode)
# the teeth, traced from the icon (left corner, along the top, right corner, back along the bottom)
TEETH = ((180.0, 135.6), (186.0, 134.6), (194.0, 134.1), (202.0, 134.0), (210.0, 134.1), (218.0, 134.6),
         (223.0, 135.6), (220.0, 138.6), (213.0, 141.2), (202.0, 142.0), (191.0, 141.2), (184.0, 138.8))
TEETH_EDGE = 1.0                           # contrasting outline (lips) around them, icon pixels
TEETH_LIFT = 0.55                          # teeth brightness floor (normal) before their own detail


def build(src: Path = SRC, dst: Path = DST, negative: bool = False) -> Path:
    rng = np.random.default_rng(SEED)
    im = Image.open(src).convert("RGBA")
    k = HEIGHT / im.height                                              # icon px -> output px
    w = round(im.width * HEIGHT / im.height)
    im = im.resize((w, HEIGHT), Image.Resampling.LANCZOS)            # standard scaling

    alpha = np.asarray(im.getchannel("A"), dtype=np.float32) / 255.0
    teeth, edge = _teeth_masks(im.size, HEIGHT / Image.open(src).height)   # 0..1, at output size
    src_lum = np.asarray(im.convert("L"), dtype=np.float32) / 255.0
    rgb = im.convert("RGB")
    if negative:
        rgb = ImageOps.invert(rgb)                                      # Evil mode: negative
    grey = ImageOps.autocontrast(rgb.convert("L"), cutoff=CUTOFF)       # black and white
    grey = grey.filter(ImageFilter.GaussianBlur(1.2))
    g = np.asarray(grey, dtype=np.float32) / 255.0
    g = 1.0 / (1.0 + np.exp(-CONTRAST * 4.0 * (g - 0.5)))                # contrast S-curve
    g = (g - g.min()) / max(1e-6, g.max() - g.min())

    # teeth: bright (dark in Evil mode), with their own detail stretched to full contrast so the
    # gaps between them still show, and a contrasting outline from the lips
    sel = teeth > 0.5
    lo, hi = np.percentile(src_lum[sel], 5), np.percentile(src_lum[sel], 95)
    t = np.clip((src_lum - lo) / max(1e-6, hi - lo), 0.0, 1.0)
    t = TEETH_LIFT + (1.0 - TEETH_LIFT) * t
    if negative:
        t = 1.0 - t
    g = g * (1 - teeth) + t * teeth
    g = g * (1 - edge) + (1.0 if negative else 0.0) * edge
    g = np.round(g * (LEVELS - 1)) / (LEVELS - 1)                       # posterize
    g = np.clip(g + rng.normal(0.0, GRAIN, g.shape), 0.0, 1.0)          # grain

    # halftone: a dot per cell of a 45-degree grid, its area proportional to the brightness
    yy, xx = np.mgrid[0:g.shape[0], 0:g.shape[1]].astype(np.float32)
    a = np.deg2rad(ANGLE)
    u = (xx * np.cos(a) + yy * np.sin(a)) / CELL
    v = (-xx * np.sin(a) + yy * np.cos(a)) / CELL
    du, dv = u - np.floor(u) - 0.5, v - np.floor(v) - 0.5
    dist = np.sqrt(du * du + dv * dv)                                   # 0 at the cell centre
    radius = np.sqrt(np.clip(g, 0.0, 1.0) / np.pi) * 1.05                # dot area = brightness
    ink = np.clip((radius - dist) * CELL * 1.6 + 0.5, 0.0, 1.0)         # soft-edged (antialiased) dots

    speck = rng.random(g.shape) < SPECKLE                               # paper fibres / dust
    ink = np.where(speck, 1.0 - ink * 0.6, ink)

    # round pupils drawn solid over the dots, so their shape stays distinct
    pupils = np.zeros_like(ink)
    for px, py in PUPILS:
        d = np.hypot(xx - px * k, yy - py * k) / k
        pupils = np.maximum(pupils, np.clip((PUPIL_R - d) * 2.0, 0.0, 1.0))   # antialiased disc
    ink = ink * (1 - pupils) + (1.0 if negative else 0.0) * pupils
    out = (ink * alpha * 255.0).round().astype(np.uint8)                # nothing outside the figure
    Image.fromarray(out, "L").save(dst, optimize=True)
    return dst


def _teeth_masks(size: tuple[int, int], k: float) -> tuple[np.ndarray, np.ndarray]:
    """The traced teeth and a thin ring around them, as 0..1 arrays at ``size`` (antialiased)."""
    from PIL import ImageDraw
    ss = 4                                                                # supersample the outline
    big = Image.new("L", (size[0] * ss, size[1] * ss), 0)
    ImageDraw.Draw(big).polygon([(x * k * ss, y * k * ss) for x, y in TEETH], fill=255)
    inner = big.resize(size, Image.Resampling.BOX)
    grow = max(3, int(round(TEETH_EDGE * 2 * k)) | 1)
    outer = inner.filter(ImageFilter.MaxFilter(grow)).filter(ImageFilter.GaussianBlur(1.0))
    teeth = np.asarray(inner, dtype=np.float32) / 255.0
    ring = np.clip(np.asarray(outer, dtype=np.float32) / 255.0 - teeth, 0.0, 1.0)
    return teeth, ring


if __name__ == "__main__":
    for p in (build(), build(dst=DST_EVIL, negative=True)):
        print(f"wrote {p} ({p.stat().st_size // 1024} KiB)")
