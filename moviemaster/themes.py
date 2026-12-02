"""Theme presets: the built-in colour schemes and the user's saved ones.

The built-in schemes are made from the base ("Coffee") palette by moving each colour's hue and
saturation, then re-solving its lightness so its *luminance* (perceived brightness) is exactly what
it was. Every light/dark relationship, and so all the contrast, carries over: only the colour
changes. Task-state colours (in progress, finished, failed) keep their meaning and stay as they are.

Saved presets are JSON files in %APPDATA%\\V4CMovieMaster\\profiles\\theme\\, the same as saved logins,
so they can be imported, exported and shared.
"""

from __future__ import annotations

import colorsys

from .palette import COFFEE_PALETTE, PALETTE_KEYS

ACCENT_KEYS = {"accent", "accent_hi", "accent_dim", "accent_text", "select", "select_border", "tab_border",
               "encode_pill"}
FIXED_KEYS = {"running", "running_card", "done", "done_card", "failed", "failed_card", "danger_text"}
DEFAULT_NAME = "Midnight"     # the app's default scheme
BASE_NAME = "Coffee"          # the scheme the others are derived from


def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_: str) -> float:
    """WCAG relative luminance of an sRGB colour."""
    r, g, b = (int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _hex(r: float, g: float, b: float) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v * 255))):02x}" for v in (r, g, b))


def recolour(hex_: str, hue_shift: float, sat_mult: float) -> str:
    """Rotate the hue by ``hue_shift`` degrees and scale the saturation, keeping the luminance."""
    r, g, b = (int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    h = (h + hue_shift / 360) % 1.0
    s = max(0.0, min(1.0, s * sat_mult))
    target = luminance(hex_)
    lo, hi = 0.0, 1.0
    for _ in range(40):                       # luminance rises with lightness: bisect
        mid = (lo + hi) / 2
        if luminance(_hex(*colorsys.hls_to_rgb(h, mid, s))) < target:
            lo = mid
        else:
            hi = mid
    return _hex(*colorsys.hls_to_rgb(h, (lo + hi) / 2, s))


def derive(name: str, surface_shift: float, surface_sat: float, accent_shift: float,
           accent_sat: float) -> dict:
    out = {}
    for k in PALETTE_KEYS:
        v = COFFEE_PALETTE[k]
        if k in FIXED_KEYS:
            out[k] = v
        elif k in ACCENT_KEYS:
            out[k] = recolour(v, accent_shift, accent_sat)
        else:
            out[k] = recolour(v, surface_shift, surface_sat)
    return out


# name: (surface hue shift°, surface saturation ×, accent hue shift°, accent saturation ×)
# Coffee's surfaces and caramel accent sit around 25–30°.
_RECIPES = {
    "Midnight": (190, 1.25, 175, 1.0),      # navy greys, sky-blue accent
    "Twilight": (212, 1.2, 198, 1.0),       # Midnight leaning lavender: violet-navy greys, periwinkle accent
    "Forest": (110, 0.9, 15, 1.05),         # green greys, golden accent
    "Plum": (265, 1.0, 305, 0.95),          # aubergine greys, rose accent
    "Slate": (180, 0.35, 150, 0.9),         # near-neutral cool greys, teal accent
}

_FIRST = (DEFAULT_NAME, "Twilight")          # listed first: the default and its lavender twin
BUILTIN: dict[str, dict] = {n: derive(n, *_RECIPES[n]) for n in _FIRST}
BUILTIN[BASE_NAME] = dict(COFFEE_PALETTE)
BUILTIN.update({n: derive(n, *r) for n, r in _RECIPES.items() if n not in _FIRST})


def matching(palette: dict) -> str | None:
    """The built-in scheme a palette is identical to, if any."""
    from .theme import DEFAULT_PALETTE
    full = {k: palette.get(k, DEFAULT_PALETTE[k]).lower() for k in PALETTE_KEYS}
    for name, p in BUILTIN.items():
        if all(full[k] == p[k].lower() for k in PALETTE_KEYS):
            return name
    return None
