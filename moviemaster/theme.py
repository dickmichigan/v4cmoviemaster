"""Dark coffee theme, pill tags and a wrapping flow layout."""

from __future__ import annotations

import sys
import time

import tempfile
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPalette, QPen,
                           QPolygonF, QRegion)
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QGraphicsEffect, QListWidget, QPushButton, QHBoxLayout, QLabel, QLayout, QLineEdit,
                               QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget)

# ---------------------------------------------------------------- palette
from . import palette as _palette                        # the raw data, kept importable from here
COFFEE_PALETTE, PALETTE_GROUPS, PALETTE_KEYS = _palette.COFFEE_PALETTE, _palette.PALETTE_GROUPS, _palette.PALETTE_KEYS


# ---------------------------------------------------------------- UI scale
# Text and 1 px lines only render evenly when the final scale (Windows' display scale × the app's
# own) is a "clean" value: 100 %, 125 %, 150 %, 200 %... An odd total such as 0.95 (a 1080p screen at
# 100 % shrunk by 5 %) or 1.9 (4K at 200 %) rounds letter positions and lines differently from one
# pixel to the next, so text looks uneven. So "100 %" in Settings → Theme → UI scale is exactly what
# Windows uses (the same sharpness as every other app), and any other choice is rounded so the total
# lands on a multiple of SCALE_STEP.
SCALE_STEP = 0.125


def windows_scale() -> float | None:
    """The primary monitor's display scale in Windows (1.0 = 100 %, 1.5 = 150 %...), read before Qt
    starts; None elsewhere or if it can't be read. Asks per-monitor-aware for this thread only, so
    Qt still sets up the process its own way."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        user32, shcore = ctypes.windll.user32, ctypes.windll.shcore
        user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.MonitorFromPoint.restype = ctypes.c_void_p
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        shcore.GetDpiForMonitor.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_uint),
                                            ctypes.POINTER(ctypes.c_uint)]
        old = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))      # per-monitor aware v2
        try:
            mon = user32.MonitorFromPoint(wintypes.POINT(0, 0), 1)            # the primary monitor
            x, y = ctypes.c_uint(), ctypes.c_uint()
            if shcore.GetDpiForMonitor(mon, 0, ctypes.byref(x), ctypes.byref(y)) == 0 and x.value:
                return x.value / 96.0                                         # 96 dpi = 100 %
        finally:
            if old:
                user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))
    except Exception:
        pass
    return None


def qt_scale_factor(ui_scale: float, os_scale: float | None = None) -> float:
    """QT_SCALE_FACTOR for the UI scale picked in Settings (1.0 = "100 %"): the total with Windows'
    own scale rounded to a clean value, as a factor on top of Windows' scale. 1.0 = leave it alone."""
    ui_scale = float(ui_scale or 1.0)
    if abs(ui_scale - 1.0) < 0.001:
        return 1.0                                       # exactly Windows' scale: always clean
    if not os_scale:
        return ui_scale
    total = max(SCALE_STEP * 4, round(os_scale * ui_scale / SCALE_STEP) * SCALE_STEP)   # at least 50 %
    return total / os_scale


def _default_palette() -> dict:
    from .themes import BUILTIN, DEFAULT_NAME      # themes.py derives the schemes from COFFEE_PALETTE
    return dict(BUILTIN[DEFAULT_NAME])


# The app's default colours ("Midnight"). Saved themes are stored as the roles that differ from it.
DEFAULT_PALETTE = _default_palette()
STATE_GROUPS = ("In progress", "Finished", "Failed")     # Theme tab: each has its own Reset

# pill kind -> (text colour, rgb for tinted background/border). "accent" and "neutral" follow the
# palette (see set_palette); the others keep their meaning in every theme.
PILLS = {
    "copy":    ("#a9d89c", (128, 196, 112)),
    "encode":  ("#eabd7a", (226, 168, 84)),
    "info":    ("#a9c4dc", (120, 160, 200)),
    "warn":    ("#f2a865", (240, 140, 60)),
    "error":   ("#f2908a", (230, 96, 90)),
    "sub":     ("#c9b1e6", (170, 130, 220)),
    "audio":   ("#93d4c8", (100, 190, 175)),
    "neutral": ("#d6cbc1", (200, 190, 180)),
    "accent":  ("#e7b88a", (200, 146, 95)),
}

RADIUS = 4       # buttons, inputs, small surfaces
RADIUS_CARD = 5  # cards and list rows
READY_SOFT = 0.12      # how far the resting metadata / subs green eases towards the card
CARD_HI_LUM = 1.15     # a hovered or selected card's fill: the resting fill with 15 % more luminance
CARD_EDGE_SHADE = 0.22  # a selected card's outline: this much darker at the top, lighter at the bottom
CARD_FILE_FADE = 0.4    # the file name under a card's title: the faint text this far towards the card
RADIUS_PANEL = 7  # the big panels


def _rgb(c: str) -> tuple[int, int, int]:
    q = QColor(c)
    return q.red(), q.green(), q.blue()


def mix(a: str, b: str, t: float) -> str:
    """``a`` blended ``t`` of the way towards ``b``."""
    (r1, g1, b1), (r2, g2, b2) = _rgb(a), _rgb(b)
    return QColor(round(r1 + (r2 - r1) * t), round(g1 + (g2 - g1) * t), round(b1 + (b2 - b1) * t)).name()


def grey(c: str) -> str:
    """A neutral grey exactly as bright (same WCAG luminance) as colour ``c``."""
    def lin(v):
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (v / 255 for v in _rgb(c))
    y = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    v = 12.92 * y if y <= 0.0031308 else 1.055 * y ** (1 / 2.4) - 0.055
    n = max(0, min(255, round(v * 255)))
    return QColor(n, n, n).name()


def full_palette(pal: dict | None) -> dict:
    """The default palette with ``pal``'s valid colours on top."""
    out = dict(DEFAULT_PALETTE)
    for k, v in (pal or {}).items():
        if k in out and isinstance(v, str) and QColor(v).isValid():
            out[k] = QColor(v).name()
    return out


CURRENT: dict = {}
# Filled in by set_palette() (one module-level name per role, e.g. BG, ACCENT, BUTTON_HOVER):
BG = PANEL = PANEL_HI = CARD = CARD_HI = CARD_BORDER = CARD_BORDER_HI = ""
INPUT = INPUT_HI = BORDER = BORDER_HI = TRACK = TEXT = MUTED = FAINT = ""
ACCENT = ACCENT_HI = ACCENT_DIM = ACCENT_TEXT = SELECT = SELECT_BORDER = TAB_BORDER = ""
BUTTON = BUTTON_HOVER = BUTTON_PRESSED = BUTTON_BORDER = BUTTON_BORDER_HOVER = ""
DONE = FAILED = DANGER_TEXT = GREEN = RED = BADGE_TODO = RUNNING = RUNNING_HI = RUNNING_DIM = ""
RUNNING_CARD = ("", "", "", "")
RUNNING_RGB = (0, 0, 0)
LIST_CARD = LIST_CARD_HI = LIST_BORDER = LIST_BORDER_HI = LIST_CARD_SEL = LIST_BORDER_SEL = ""
GREEN_TINT = ACCENT_RGB = (0, 0, 0)
DONE_CARD = FAILED_CARD = ("", "", "", "")


def set_palette(pal: dict | None = None) -> dict:
    """Make ``pal`` the app's palette: updates the module-level colour names every painted widget
    reads (BG, ACCENT, …) and the derived tints. Returns the complete palette."""
    p = full_palette(pal)
    CURRENT.clear()
    CURRENT.update(p)
    g = globals()
    for k, v in p.items():
        g[k.upper()] = v
    g["TRACK"] = p["bg"]                       # empty progress = the dark page the cards sit on
    g["GREEN"], g["RED"] = p["done"], p["failed"]
    g["GREEN_TINT"] = _rgb(p["done"])
    g["ACCENT_RGB"] = _rgb(p["accent"])
    # finished / failed cards: the panel tinted with the status colour
    # finished / failed cards: (normal, hover, selected, outline), shaded from the card tint
    g["RUNNING_HI"] = mix(p["running"], p["text"], 0.22)
    g["RUNNING_DIM"] = mix(p["running"], p["panel"], 0.6)
    g["RUNNING_RGB"] = _rgb(p["running"])
    PILLS["running"] = (mix(g["RUNNING_HI"], p["text"], 0.15), _rgb(p["running"]))
    for key, line in (("running", "RUNNING_CARD"), ("done", "DONE_CARD"), ("failed", "FAILED_CARD")):
        c, s = p[key + "_card"], p[key]
        g[line] = (c, mix(c, s, 0.05), mix(c, s, 0.09), mix(c, s, 0.32))
    g["BADGE_TODO"] = mix(g["RUNNING_DIM"], p["running"], 0.45)
    # List rows (queue, Library) in a neutral state are plain grey, so colour only ever means
    # something: selected (accent), finished (green), failed (red). Same brightness as the cards.
    g["LIST_CARD"], g["LIST_CARD_HI"] = grey(p["card"]), grey(p["card_hi"])
    # a selected (neutral) card: a lighter grey with a light grey outline, no theme colour
    g["LIST_CARD_SEL"] = grey(mix(p["card_hi"], p["text"], 0.035))
    g["LIST_BORDER_SEL"] = grey(mix(p["card_border_hi"], p["text"], 0.28))
    g["LIST_BORDER"], g["LIST_BORDER_HI"] = grey(p["card_border"]), grey(p["card_border_hi"])
    PILLS["accent"] = (mix(p["accent_hi"], p["text"], 0.15), _rgb(p["accent"]))
    PILLS["neutral"] = (mix(p["text"], p["muted"], 0.4), _rgb(mix(p["text"], p["muted"], 0.55)))
    # what gets encoded (1080p 3200k, H.264 x264 2-pass, ...): Settings → Theme → Encode pills, a
    # near-neutral grey with a hint of the accent
    PILLS["encode"] = encode_pill_colours(p)
    # every pill kind eased towards the card ("<kind>_faint"): information that isn't clickable, e.g. the
    # Upload tab's cards. "ready_faint" (= faint "copy" green) is also the metadata pill's resting look.
    cr, cg, cb = _rgb(p["card"])
    for k in [k for k in PILLS if not k.endswith("_faint")]:
        fg, (r, g, b) = PILLS[k]
        PILLS[k + "_faint"] = (mix(fg, p["card"], 0.4),
                               (round(r + (cr - r) * 0.45), round(g + (cg - g) * 0.45), round(b + (cb - b) * 0.45)))
    PILLS["ready_faint"] = PILLS["copy_faint"]
    # the Encode card's subs pill and the metadata pill at rest: green, as strong as the other pills there
    fg, (r, g, b) = PILLS["copy"]
    k = READY_SOFT
    PILLS["ready_soft"] = (mix(fg, p["card"], k),
                           (round(r + (cr - r) * k), round(g + (cg - g) * k), round(b + (cb - b) * k)))
    GO.update(go_colors(p))
    return p


GO: dict[str, str] = {}


def encode_pill_colours(p: dict) -> tuple[str, tuple[int, int, int]]:
    """(text colour, outline/fill rgb) of the "encode" pills for palette ``p``."""
    c = p.get("encode_pill") or mix(p["text"], p["muted"], 0.15)
    return c, _rgb(mix(c, p["muted"], 0.15))


def section_state_qss() -> str:
    """Settings section tabs for the tools and services wear their top-bar pill's colour
    (``state`` property = the pill kind): a tinted outline and fill, brighter on hover / selected."""
    out = []
    for kind in ("copy", "warn", "error"):
        fg, (r, g, b) = PILLS[kind]
        sel = f'QPushButton#SectionTab[state="{kind}"]'
        out.append(f"{sel} {{ border-color: rgba({r},{g},{b},0.55); background: rgba({r},{g},{b},0.07); }}\n"
                   f"{sel}:hover:!checked {{ background: rgba({r},{g},{b},0.17); }}\n"
                   f"{sel}:checked {{ border-color: rgba({r},{g},{b},0.95); background: rgba({r},{g},{b},0.13); }}\n")
    return "".join(out)


def go_colors(p: dict) -> dict:
    """The "ready" greens for the Encode / Upload buttons (filled "Go" and tinted "GoSoft").
    Built from the finished-task green, so they stay green in every colour scheme."""
    g = p["done"]
    text = mix(g, "#000000", 0.78)
    soft = mix(p["button"], g, 0.16)
    return {
        "fill": g, "fill_hover": mix(g, "#ffffff", 0.16), "fill_pressed": mix(g, "#000000", 0.12),
        "text": text, "dim": mix(g, p["panel"], 0.68), "dim_text": mix(g, p["panel"], 0.25),
        "soft": soft, "soft_hover": mix(p["button"], g, 0.27), "soft_pressed": mix(p["button"], g, 0.10),
        "soft_border": mix(p["button_border"], g, 0.55), "soft_text": mix(g, p["text"], 0.22),
        "soft_dim": mix(p["panel_hi"], g, 0.06), "soft_dim_border": mix(p["border"], g, 0.25),
        "soft_dim_text": mix(p["faint"], g, 0.35),
    }


set_palette()

def build_qss(pal: dict | None = None) -> str:
    """The app stylesheet for a palette (the current one by default)."""
    p = full_palette(pal if pal is not None else CURRENT)
    BG, PANEL, PANEL_HI, CARD, CARD_HI = p["bg"], p["panel"], p["panel_hi"], p["card"], p["card_hi"]
    CARD_BORDER, CARD_BORDER_HI = p["card_border"], p["card_border_hi"]
    INPUT, INPUT_HI, BORDER, BORDER_HI = p["input"], p["input_hi"], p["border"], p["border_hi"]
    TRACK, TEXT, MUTED, FAINT = p["bg"], p["text"], p["muted"], p["faint"]
    ACCENT, ACCENT_HI, ACCENT_DIM, ACCENT_TEXT = p["accent"], p["accent_hi"], p["accent_dim"], p["accent_text"]
    SELECT, SELECT_BORDER, TAB_BORDER = p["select"], p["select_border"], p["tab_border"]
    BUTTON, BUTTON_HOVER, BUTTON_PRESSED = p["button"], p["button_hover"], p["button_pressed"]
    BUTTON_BORDER, BUTTON_BORDER_HOVER, DANGER = p["button_border"], p["button_border_hover"], p["danger_text"]
    LIST_CARD, LIST_CARD_HI = grey(CARD), grey(CARD_HI)
    LIST_BORDER, LIST_BORDER_HI = grey(CARD_BORDER), grey(CARD_BORDER_HI)
    ar, ag, ab = _rgb(ACCENT)
    fr, fg, fb = _rgb(p["failed"])
    SPIN_HOVER = mix(INPUT_HI, TEXT, 0.08)
    SCROLL_HOVER = mix(BORDER_HI, TEXT, 0.15)
    SCROLL_TRACK = mix(BG, BORDER, 0.55)
    PRIMARY_DISABLED_TEXT = mix(ACCENT_DIM, ACCENT_TEXT, 0.6)
    G = go_colors(p)
    SECTION_STATES = section_state_qss()
    LOAD_FG, (lr, lg, lb) = PILLS["running"]           # a tab whose page is being built: process yellow
    up, down, check = _arrow_images(MUTED, ACCENT_TEXT)
    return f"""
* {{ outline: 0; }}
QWidget {{ background: {BG}; color: {TEXT}; font-size: 10pt; }}
QMainWindow, QDialog {{ background: {BG}; }}
QToolTip {{ background: {CARD_HI}; color: {TEXT}; border: 1px solid {BORDER_HI}; padding: 5px 8px; border-radius: {RADIUS}px; }}

QFrame#Panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: {RADIUS_PANEL}px; }}
QFrame#Card, QWidget#Card {{ background: {CARD}; border: 1px solid {CARD_BORDER}; border-radius: {RADIUS_CARD}px; }}
QFrame#SubCard {{ background: {PANEL_HI}; border: 1px solid {BORDER}; border-radius: {RADIUS_CARD}px; }}
QFrame#TopBar {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: {RADIUS_PANEL}px; }}
QFrame#PanelHeader {{ background: transparent; border: none; border-bottom: 1px solid {BORDER}; border-radius: 0; }}
QLabel {{ background: transparent; }}
QWidget#Hinted {{ background: transparent; }}
QLabel#H1 {{ font-size: 15pt; font-weight: 600; }}
QLabel#H2 {{ font-size: 11pt; font-weight: 600; color: {TEXT}; }}
QLabel#CardTitle {{ font-size: 12pt; font-weight: 600; color: {TEXT}; }}
QLabel#Section {{ font-size: 8pt; font-weight: 700; color: {MUTED}; letter-spacing: 1px; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#Faint {{ color: {FAINT}; }}
QLabel#CardFile {{ color: {mix(FAINT, LIST_CARD, CARD_FILE_FADE)}; }}
QLabel#Brand {{ font-size: 12pt; font-weight: 700; color: {ACCENT_HI}; letter-spacing: 0.5px; }}
QLabel#Badge {{ background: {INPUT_HI}; color: {MUTED}; border-radius: 9px; padding: 1px 8px; font-size: 8.5pt; font-weight: 600; }}

QPushButton {{ background: {BUTTON}; border: 1px solid {BUTTON_BORDER}; border-radius: {RADIUS}px;
              padding: 6px 14px; color: {TEXT}; }}
QPushButton:hover {{ background: {BUTTON_HOVER}; border-color: {BUTTON_BORDER_HOVER}; }}
QPushButton:pressed {{ background: {BUTTON_PRESSED}; }}
QPushButton:disabled {{ color: {FAINT}; border-color: {BORDER}; background: {PANEL_HI}; }}
QPushButton#Primary {{ background: {ACCENT}; color: {ACCENT_TEXT}; border: 1px solid {ACCENT}; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {ACCENT_HI}; border-color: {ACCENT_HI}; }}
QPushButton#Primary:disabled {{ background: {ACCENT_DIM}; color: {PRIMARY_DISABLED_TEXT}; border-color: {ACCENT_DIM}; }}
QPushButton#Go {{ background: {G["fill"]}; color: {G["text"]}; border: 1px solid {G["fill"]}; font-weight: 600; }}
QPushButton#Go:hover {{ background: {G["fill_hover"]}; border-color: {G["fill_hover"]}; }}
QPushButton#Go:pressed {{ background: {G["fill_pressed"]}; }}
QPushButton#Go:disabled {{ background: {G["dim"]}; color: {G["dim_text"]}; border-color: {G["dim"]}; }}
QPushButton#GoSoft {{ background: {G["soft"]}; color: {G["soft_text"]}; border: 1px solid {G["soft_border"]}; font-weight: 600; }}
QPushButton#GoSoft:hover {{ background: {G["soft_hover"]}; border-color: {G["fill"]}; }}
QPushButton#GoSoft:pressed {{ background: {G["soft_pressed"]}; }}
QPushButton#GoSoft:disabled {{ background: {G["soft_dim"]}; color: {G["soft_dim_text"]}; border-color: {G["soft_dim_border"]}; }}
QPushButton#DeleteSel {{ color: {DANGER}; background: rgba({fr},{fg},{fb},0.14); border: 1px solid rgba({fr},{fg},{fb},0.55);
                        padding: 4px 12px; font-weight: 600; }}
QPushButton#DeleteSel:hover {{ background: rgba({fr},{fg},{fb},0.26); border-color: rgba({fr},{fg},{fb},0.85); }}
QPushButton#DeleteSel:pressed {{ background: rgba({fr},{fg},{fb},0.34); }}
QPushButton#Danger {{ color: {DANGER}; }}
QPushButton#Pause[paused="true"] {{ color: {LOAD_FG}; border: 2px solid rgba({lr},{lg},{lb},0.9);
                                   background: rgba({lr},{lg},{lb},0.12); padding: 5px 13px; }}
QPushButton#Pause[paused="true"]:hover {{ background: rgba({lr},{lg},{lb},0.2); }}
QPushButton#Danger:disabled {{ color: {FAINT}; }}
QPushButton#Nav {{ background: transparent; border: 1px solid transparent; color: {MUTED};
                   padding: 6px 16px; font-weight: 600; border-radius: {RADIUS}px; }}
QPushButton#Nav:hover {{ color: {TEXT}; background: {INPUT}; }}
QPushButton#Nav:checked {{ color: {TEXT}; background: {CARD}; border-color: {TAB_BORDER}; }}
QPushButton#Nav[loading="true"], QPushButton#Nav[loading="true"]:hover, QPushButton#Nav[loading="true"]:checked {{
                   color: {LOAD_FG}; background: rgba({lr},{lg},{lb},0.14); border-color: rgba({lr},{lg},{lb},0.75); }}
QPushButton#AddCard {{ background: transparent; border: 2px dashed {BORDER_HI}; border-radius: {RADIUS_CARD}px;
                       color: {MUTED}; font-weight: 600; text-align: center; }}
QPushButton#AddCard:hover {{ border-color: {ACCENT}; color: {ACCENT_HI}; background: rgba({ar},{ag},{ab},0.06); }}
QPushButton#AddCard:disabled {{ color: {FAINT}; border-color: {BORDER}; }}
QPushButton#Remove {{ background: transparent; border: 1px solid transparent; color: {FAINT};
                      padding: 0; min-width: 22px; max-width: 22px; min-height: 22px; max-height: 22px;
                      border-radius: 11px; font-size: 12pt; }}
QPushButton#Remove:hover {{ color: {DANGER}; background: rgba({fr},{fg},{fb},0.15); }}
QPushButton#CardIcon {{ background: transparent; border: none; padding: 0; }}
QPushButton#IconBtn {{ background: transparent; border: 1px solid transparent; padding: 0;
                       min-width: 24px; max-width: 24px; min-height: 22px; max-height: 22px; border-radius: {RADIUS}px; }}
QPushButton#IconBtn:hover {{ background: rgba({ar},{ag},{ab},0.16); border-color: rgba({ar},{ag},{ab},0.5); }}
QFrame#Editor {{ background: {CARD_HI}; border: 1px solid {SELECT_BORDER}; border-radius: {RADIUS_CARD}px; }}
QPushButton#Flat {{ background: transparent; border: 1px solid transparent; color: {MUTED}; padding: 4px 10px; }}
QPushButton#Flat:hover {{ color: {TEXT}; background: {INPUT}; border-color: {BORDER_HI}; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {INPUT}; border: 1px solid {BORDER_HI}; border-radius: {RADIUS}px;
    padding: 5px 8px; selection-background-color: {ACCENT}; selection-color: {ACCENT_TEXT}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {FAINT}; border-color: {BORDER}; background: {PANEL_HI}; }}
QComboBox {{ padding-left: 10px; }}
QAbstractSpinBox {{ padding-top: 3px; padding-bottom: 3px; }}
QPlainTextEdit#Log {{ background: {PANEL_HI}; border: 1px solid {BORDER}; border-radius: {RADIUS_CARD}px; padding: 6px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    background: {INPUT_HI}; border: none; width: 18px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: {RADIUS}px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: {RADIUS}px; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover,
QDoubleSpinBox::down-button:hover {{ background: {SPIN_HOVER}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url(@ARROW_UP@); width: 8px; height: 5px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QComboBox::down-arrow {{ image: url(@ARROW_DOWN@); width: 8px; height: 5px; }}
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled {{ image: none; }}
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled, QComboBox::down-arrow:disabled {{ image: none; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {BORDER_HI}; border-radius: {RADIUS}px;
    selection-background-color: {SELECT}; selection-color: {TEXT}; padding: 4px; }}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid {BORDER_HI}; border-radius: 4px; background: {INPUT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url(@CHECK@); }}

/* Lists hold cards: every row is its own rounded brown-grey card on the grey panel. */
QListWidget {{ background: transparent; border: none; padding: 0; }}
QListWidget::item {{ background: {LIST_CARD}; border: 1px solid {LIST_BORDER}; border-radius: {RADIUS_CARD}px; margin: 3px 2px; }}
QListWidget::item:hover {{ background: {LIST_CARD_HI}; border-color: {LIST_BORDER_HI}; }}
QListWidget::item:selected {{ background: {SELECT}; border: 1px solid {SELECT_BORDER}; color: {TEXT}; }}
QListWidget#Plain {{ background: {INPUT}; border: 1px solid {BORDER_HI}; border-radius: {RADIUS}px; padding: 4px; }}
QListWidget#Plain::item {{ background: transparent; border: 1px solid transparent; border-radius: {RADIUS - 1}px;
                          padding: 6px 8px; margin: 1px 0; }}
QListWidget#Plain::item:hover {{ background: {INPUT_HI}; }}
QListWidget#Plain::item:selected {{ background: {SELECT}; border-color: {SELECT_BORDER}; color: {TEXT}; }}
/* Card lists: each row widget paints its own whole card (so state colours fill it edge to edge). */
/* An inset, rounded box holding the cards (same look as the preview box), with even padding. */
QListWidget#CardList {{ background: {BG}; border: 1px solid {BORDER}; border-radius: {RADIUS_CARD}px;
                        padding: 8px 3px 8px 3px; }}
QListWidget#CardList QWidget#qt_scrollarea_viewport {{ background: transparent; }}
QListWidget#CardList::item, QListWidget#CardList::item:hover, QListWidget#CardList::item:selected {{
    background: transparent; border: none; margin: 0; padding: 0; }}

QProgressBar {{ background: {TRACK}; border: none; border-radius: 4px; max-height: 8px; min-height: 8px; text-align: center; }}
QProgressBar::chunk {{ background: {p["running"]}; border-radius: 4px; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER_HI}; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {SCROLL_HOVER}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {BORDER_HI}; border-radius: 3px; min-width: 30px; }}
/* Card lists: a rounded track exactly as tall as the visible part of the list (it starts and ends
   where scrolled cards are cut off) and halfway between the cards and the box's edge. */
QListWidget#CardList QScrollBar:vertical {{ width: 14px; margin: 0 5px 0 3px; background: {SCROLL_TRACK};
                                             border-radius: 3px; }}
QListWidget#CardList QScrollBar::handle:vertical {{ border-radius: 3px; min-height: 36px; }}
/* Encode preview: same look; 8 px to the cards on the left and to the panel's edge on the right. */
QScrollArea#PreviewScroll QScrollBar:vertical {{ width: 24px; margin: 8px 8px 8px 10px; background: {SCROLL_TRACK};
                                                border-radius: 3px; }}
QScrollArea#PreviewScroll QScrollBar::handle:vertical {{ border-radius: 3px; min-height: 36px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QTabWidget::pane {{ border: none; background: transparent; }}
/* The Preview/Log area: an inset, bordered "window" with even margins inside its panel. */
QTabWidget#Inner::pane {{ background: {BG}; border: 1px solid {BORDER}; border-radius: {RADIUS_CARD}px; padding: 2px; top: 0px; }}
QTabWidget#Inner QPlainTextEdit#Log {{ border: none; background: transparent; }}
QPlainTextEdit#Log[dim="true"], QLabel#ServerFolder {{ color: {MUTED}; }}
QTabWidget#Cards::pane {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: {RADIUS_PANEL}px; padding: 12px; }}
QTabWidget#Cards > QStackedWidget, QTabWidget#Cards > QStackedWidget > QWidget {{ background: {PANEL}; }}
QTabBar {{ qproperty-drawBase: 0; background: transparent; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 6px 16px; margin: 6px 2px 6px 0;
               border: 1px solid transparent; border-radius: {RADIUS}px; }}
QTabBar::tab:selected {{ color: {TEXT}; background: {CARD}; border-color: {TAB_BORDER}; }}
QTabBar::tab:hover:!selected {{ color: {TEXT}; background: {INPUT}; }}
/* Settings: section buttons in two groups (left / right), drawn like the tabs above. */
QPushButton#SectionTab {{ background: transparent; color: {MUTED}; padding: 6px 16px; margin: 6px 2px 6px 0;
                          border: 1px solid {BORDER_HI}; border-radius: {RADIUS}px; font-weight: 400; }}
QPushButton#SectionTab:hover:!checked {{ color: {TEXT}; background: {INPUT}; }}
QPushButton#SectionTab:checked {{ color: {TEXT}; background: {CARD}; border-color: {TAB_BORDER}; }}
{SECTION_STATES}QGroupBox {{ border: 1px solid {CARD_BORDER}; border-radius: {RADIUS_CARD}px; margin-top: 16px; padding-top: 8px; background: {CARD}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {MUTED}; }}
QSplitter::handle {{ background: transparent; }}
QMessageBox, QInputDialog, QProgressDialog {{ background: {PANEL}; }}
QMenu {{ background: {CARD}; border: 1px solid {BORDER_HI}; padding: 4px; border-radius: {RADIUS}px; }}
QMenu::item {{ padding: 5px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {SELECT}; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER_HI}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {ACCENT_HI}; width: 14px; margin: -6px 0; border-radius: 7px; }}
""".replace("@ARROW_UP@", up).replace("@ARROW_DOWN@", down).replace("@CHECK@", check)


def _arrow_images(muted: str | None = None, accent_text: str | None = None) -> tuple[str, str, str]:
    """Render the small caret images used by combo boxes and spin boxes (QSS can't draw them)."""
    folder = Path(tempfile.gettempdir()) / "v4c_movie_master_theme"
    folder.mkdir(exist_ok=True)
    paths = []
    muted, accent_text = muted or MUTED, accent_text or ACCENT_TEXT
    for name, pts, size, col in (("up", [(1, 9), (8, 2), (15, 9)], (16, 10), muted),
                                 ("down", [(1, 1), (8, 8), (15, 1)], (16, 10), muted),
                                 ("check", [(5, 14), (11, 20), (23, 7)], (28, 28), accent_text)):
        img = QImage(size[0], size[1], QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(col), 2.2 if name != "check" else 3.4, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in pts]))
        p.end()
        path = folder / f"{name}_{QColor(col).name().lstrip('#')}.png"
        img.save(str(path))
        paths.append(path.as_posix())
    return paths[0], paths[1], paths[2]


_POLISHER_EVENTS = frozenset((QEvent.Type.Show, QEvent.Type.Resize, QEvent.Type.Polish))
ATTENTION_HOOK = None      # set by the main window: called when a dialog pops up (taskbar flash)


class _SmoothWheel(QObject):
    """Mouse-wheel scrolling glides instead of jumping, in every scrolling area of the app (card lists,
    the preview, Settings, dialogs). Each notch adds to a target position the bar eases toward at
    ~60 fps, so fast spinning keeps accelerating smoothly. Touchpads (already smooth), Ctrl/Shift
    wheel, line-based text views and areas that can't scroll any further are left to Qt (an area at
    its end passes the wheel on to the one around it)."""
    DURATION = 0.36            # seconds each notch glides for (ease-out); more notches extend it
    MIN_STEP = 48              # px per notch at least

    def eventFilter(self, obj, ev):
        if ev.type() != QEvent.Type.Wheel:        # fast exit: this filter sees every event in the app
            return False
        try:
            return self._wheel(obj, ev)
        except RuntimeError:                       # widget deleted under us
            return False

    def _wheel(self, obj, ev) -> bool:
        from PySide6.QtWidgets import QAbstractItemView, QAbstractScrollArea, QPlainTextEdit, QScrollBar
        if ev.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
                             | Qt.KeyboardModifier.AltModifier):
            return False
        if not ev.pixelDelta().isNull() or ev.phase() != Qt.ScrollPhase.NoScrollPhase:
            return False                           # touchpad: already pixel-smooth
        dy = ev.angleDelta().y()
        if not dy or abs(ev.angleDelta().x()) > abs(dy):
            return False
        if isinstance(obj, QScrollBar):
            if obj.orientation() != Qt.Orientation.Vertical:
                return False
            bar, area = obj, obj.parentWidget() and obj.parentWidget().parentWidget()
        else:
            area = obj.parentWidget() if isinstance(obj, QWidget) else None
            if not isinstance(area, QAbstractScrollArea) or area.viewport() is not obj:
                return False                       # not a viewport: Qt passes it up to one
            bar = area.verticalScrollBar()
        if isinstance(area, QPlainTextEdit):
            return False                           # scrolls by whole lines
        if isinstance(area, QAbstractItemView) and \
                area.verticalScrollMode() != QAbstractItemView.ScrollMode.ScrollPerPixel:
            return False
        if bar is None or bar.maximum() <= bar.minimum():
            return False
        st = getattr(bar, "_smooth", None)
        if st is None:
            timer = QTimer(bar)
            timer.setInterval(16)
            st = bar._smooth = {"timer": timer, "pos": float(bar.value()), "target": float(bar.value()),
                                "last": bar.value()}
            timer.timeout.connect(lambda b=bar: self._tick(b))
        moving = st["timer"].isActive() and bar.value() == st["last"]
        if not moving:
            st["pos"] = st["target"] = float(bar.value())
        st["start"], st["t0"] = st["pos"], time.monotonic()        # glide on from where it is
        step = max(self.MIN_STEP, bar.singleStep() * QApplication.wheelScrollLines())
        target = min(float(bar.maximum()), max(float(bar.minimum()), st["target"] - dy / 120 * step))
        if target == st["target"] and not moving:
            return False                           # at the end: let the area around it scroll
        st["target"], st["last"] = target, bar.value()
        if not st["timer"].isActive():
            st["timer"].start()
        ev.accept()
        return True

    def _tick(self, bar):
        st = bar._smooth
        if bar.value() != st["last"]:              # the bar was dragged or moved meanwhile: give way
            st["timer"].stop()
            return
        target = min(float(bar.maximum()), max(float(bar.minimum()), st["target"]))
        t = min(1.0, (time.monotonic() - st["t0"]) / self.DURATION)
        ease = 1.0 - (1.0 - t) ** 3                                  # ease-out cubic: gentle stop
        pos = st["start"] + (target - st["start"]) * ease
        if t >= 1.0:
            pos = target
            st["timer"].stop()
        st["pos"] = pos
        bar.setValue(round(pos))
        st["last"] = bar.value()


class _InputPolisher(QObject):
    """Spin boxes keep their text in an internal line edit that stylesheets can't pad, so their numbers
    sat ~9px further left than text in other fields. Give that inner edit the same left margin and the
    same height as a normal text field, for every spin box in the app."""

    def __init__(self, app):
        super().__init__(app)
        self.height = 0

    def eventFilter(self, obj, ev):
        et = ev.type()
        if et not in _POLISHER_EVENTS:            # fast exit: this filter sees every event in the app
            return False
        if et == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow() \
                and (obj.isModal() or obj.inherits("QDialog")):
            if ReorderList.active_drag is not None:
                ReorderList.cancel_active_drag()   # a popup mid-drag: don't leave the mouse stuck
            if ATTENTION_HOOK is not None:         # a question / warning: flash the taskbar button
                try:
                    ATTENTION_HOOK()
                except Exception:
                    pass
        if et in (QEvent.Type.Show, QEvent.Type.Resize) and isinstance(obj, QWidget) and obj.isWindow() \
                and obj.windowType() in (Qt.WindowType.Popup, Qt.WindowType.ToolTip):
            # Menus, drop-downs, pill editors and tooltips are separate windows: their rounded QSS
            # border was drawn on a square window, so its dark corners showed outside the curve.
            # Clip the window itself to the rounded shape. (A see-through window would be smoother,
            # but on Windows it can leave the popup with no background at all.)
            r = RADIUS_CARD if obj.objectName() == "Editor" else RADIUS
            path = QPainterPath()
            path.addRoundedRect(QRectF(obj.rect()), r, r)
            obj.setMask(QRegion(path.toFillPolygon().toPolygon()))
        if et == QEvent.Type.Polish and isinstance(obj, QAbstractSpinBox):
            inner = obj.findChild(QLineEdit)
            if inner is not None:
                inner.setTextMargins(9, 0, 0, 0)
            if not self.height:
                self.height = QLineEdit().sizeHint().height()
            obj.setMinimumHeight(self.height)
        return False


def apply(app: QApplication, pal: dict | None = None) -> None:
    """Style the app with ``pal`` (default: the current palette). Can be called again to switch
    themes; widgets that bake colours in when they're built pick it up when they're rebuilt."""
    if pal is not None:
        set_palette(pal)
    app.setStyle("Fusion")
    pal = QPalette()
    for role, col in ((QPalette.ColorRole.Window, BG), (QPalette.ColorRole.Base, PANEL),
                      (QPalette.ColorRole.AlternateBase, CARD), (QPalette.ColorRole.Text, TEXT),
                      (QPalette.ColorRole.WindowText, TEXT), (QPalette.ColorRole.Button, CARD_HI),
                      (QPalette.ColorRole.ButtonText, TEXT), (QPalette.ColorRole.Highlight, ACCENT),
                      (QPalette.ColorRole.HighlightedText, ACCENT_TEXT), (QPalette.ColorRole.Link, ACCENT_HI),
                      (QPalette.ColorRole.ToolTipBase, CARD_HI), (QPalette.ColorRole.ToolTipText, TEXT),
                      (QPalette.ColorRole.PlaceholderText, FAINT)):
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    from .desktop import ui_font_families
    f = QFont()
    f.setFamilies(ui_font_families())      # Segoe UI on Windows; common sans fonts on Linux
    f.setPointSizeF(9.5)
    app.setFont(f)
    if getattr(app, "_input_polisher", None) is None:
        app._input_polisher = _InputPolisher(app)
        app.installEventFilter(app._input_polisher)
    if getattr(app, "_smooth_wheel", None) is None:
        app._smooth_wheel = _SmoothWheel(app)
        app.installEventFilter(app._smooth_wheel)
    app.setStyleSheet(build_qss())


class Pill(QLabel):
    """Small rounded tag. ``kind`` is a key of PILLS.

    ``clickable`` pills show a hover state and emit ``clicked``; ``edited`` pills (a setting
    changed just for this stream) get a thicker, brighter outline. A right-click on a clickable pill
    emits ``right_clicked`` (cards use it to put the setting back to its default).
    """
    clicked = Signal()
    right_clicked = Signal()

    def __init__(self, text: str, kind: str = "neutral", tooltip: str = "", small: bool = False,
                 clickable: bool = False, edited: bool = False, shield: bool = False):
        super().__init__(text)
        self._shield = shield
        fg, (r, g, b) = PILLS.get(kind, PILLS["neutral"])
        h = 18 if small else 22
        self.setFixedHeight(h)
        # An edited setting (changed for this stream only) gets a thicker, brighter outline.
        bw = 3 if edited else 2
        # The fill and outline are painted in paintEvent as one smooth antialiased shape. (A QSS
        # border with a translucent colour and a radius is drawn side by side and corner by corner;
        # the overlaps doubled the alpha and showed as dots around the edge.) QSS only lays out the
        # text: a transparent border of the same width keeps the padding identical.
        self._bw, self._rgb, self._edited = bw, (r, g, b), edited
        self._hover = False
        self.setStyleSheet(f"QLabel {{ color: {fg}; background: transparent; border: {bw}px solid transparent;"
                           f" padding: 0 {(round(2 * SHIELD_GAP + shield_size(h)[0]) if shield else (7 if small else 9))}px 0 {7 if small else 9}px; font-size: {8 if small else 9}pt; font-weight: 600; }}")
        if clickable:
            self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._clickable = clickable
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        if shield:       # exact width: no slack after the text, so text->shield = shield->edge
            import math
            self._pad_l = 7 if small else 9
            self.ensurePolished()
            # QLabel indents framed text by half an "x" on its own; make that explicit (same look) so
            # the shield can be placed from where the text really starts
            from PySide6.QtGui import QFontMetrics
            self._indent = QFontMetrics(self.font()).horizontalAdvance("x") // 2
            self.setIndent(self._indent)
            self._text_w = self._indent + text_ink_end(self.font(), text)   # where the ink ends
            sw, _sh = shield_size(h)
            width = math.ceil(bw + self._pad_l + self._text_w + SHIELD_GAP + sw + SHIELD_GAP + bw)
            # no right padding: the (left-aligned) text may use the whole width, so its last letter is
            # never clipped when it renders a touch wider than measured (e.g. at 125-150 % scaling);
            # the width above already leaves exactly the room for the gaps and the shield
            old = round(2 * SHIELD_GAP + sw)
            self.setStyleSheet(self.styleSheet().replace(f"padding: 0 {old}px", "padding: 0 0px", 1))
            self.setFixedWidth(width)
        tip = tooltip
        if clickable:
            tip = (tip + "\n" if tip else "") + ("Edited for this stream. Click to change or reset."
                                                  if edited else "Click to change for this stream only")
        if tip:
            self.setToolTip(tip)

    def set_cloud(self, on: bool = True):
        """A little cloud after the text (e.g. the subs pill: some tracks came from OpenSubtitles)."""
        import re as _re
        if on == bool(getattr(self, "_cloud", False)):
            return
        self._cloud = on
        m = _re.search(r"padding: 0 (\d+)px", self.styleSheet())
        if m:
            right = int(m.group(1))
            n = self._cloud_size()
            right = right + n + 3 if on else max(7, right - n - 3)
            self.setStyleSheet(self.styleSheet().replace(m.group(0), f"padding: 0 {right}px", 1))
        self.update()

    def set_paper(self, on: bool = True):
        """A little sheet of paper after the text (a server card's "No JSON!": click to write one)."""
        import re as _re
        if on == bool(getattr(self, "_paper", False)):
            return
        self._paper = on
        m = _re.search(r"padding: 0 (\d+)px", self.styleSheet())
        if m:
            right = int(m.group(1))
            n = self._paper_size()[0]
            right = right + n + 4 if on else max(7, right - n - 4)
            self.setStyleSheet(self.styleSheet().replace(m.group(0), f"padding: 0 {right}px", 1))
        self.update()

    def _paper_size(self) -> tuple[float, float]:
        h = max(9, round(self.fontMetrics().height() * 0.82))
        return round(h * 0.78), h

    def _paint_paper(self):
        w, h = self._paper_size()
        x = self.width() - self._bw - 7 - w
        y = (self.height() - h) / 2
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg = QColor(self.palette().color(self.foregroundRole()))
        m = __import__("re").search(r"color: (#[0-9a-fA-F]{6})", self.styleSheet())
        if m:
            fg = QColor(m.group(1))
        fold = w * 0.38
        pen = QPen(fg, max(1.1, h / 9))
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        sheet = QPainterPath()                    # the page, its top-right corner folded down
        sheet.moveTo(x, y)
        sheet.lineTo(x + w - fold, y)
        sheet.lineTo(x + w, y + fold)
        sheet.lineTo(x + w, y + h)
        sheet.lineTo(x, y + h)
        sheet.closeSubpath()
        p.drawPath(sheet)
        corner = QPainterPath()
        corner.moveTo(x + w - fold, y)
        corner.lineTo(x + w - fold, y + fold)
        corner.lineTo(x + w, y + fold)
        p.drawPath(corner)
        pen.setWidthF(max(1.0, h / 11))
        p.setPen(pen)
        for i, f in enumerate((0.52, 0.72)):      # two lines of "text"
            p.drawLine(QPointF(x + w * 0.24, y + h * f), QPointF(x + w * (0.76 if i == 0 else 0.6), y + h * f))
        p.end()

    def _cloud_size(self) -> int:
        return max(9, round(self.fontMetrics().height() * 0.8))

    def _paint_cloud(self):
        n = self._cloud_size()
        w, h = n, n * 0.62
        x = self.width() - self._bw - 7 - w
        y = (self.height() - h) / 2
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg = QColor(self.palette().color(self.foregroundRole()))
        m = __import__("re").search(r"color: (#[0-9a-fA-F]{6})", self.styleSheet())
        if m:
            fg = QColor(m.group(1))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fg)
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)                                       # overlaps stay solid
        path.addRoundedRect(QRectF(x, y + h * 0.45, w, h * 0.55), h * 0.27, h * 0.27)   # the flat base
        path.addEllipse(QPointF(x + w * 0.33, y + h * 0.55), w * 0.2, w * 0.2)          # two puffs on top
        path.addEllipse(QPointF(x + w * 0.62, y + h * 0.42), w * 0.27, w * 0.27)
        p.drawPath(path)
        p.end()

    def set_kind(self, kind: str):
        """Recolour the pill (e.g. neutral -> encode when a value is set)."""
        import re as _re
        fg, rgb = PILLS.get(kind, PILLS["neutral"])
        if rgb == self._rgb:
            return
        self._rgb = rgb
        self.setStyleSheet(_re.sub(r"color: [^;]+;", f"color: {fg};", self.styleSheet(), count=1))
        self.update()

    def set_edited(self, edited: bool):
        """Thick outline (a value changed from its default) on or off."""
        import re as _re
        if edited == self._edited:
            return
        self._edited, self._bw = edited, 3 if edited else 2
        self.setStyleSheet(_re.sub(r"border: \d+px solid transparent", f"border: {self._bw}px solid transparent",
                                   self.styleSheet(), count=1))
        self.update()

    def pulse(self, times: int = 3, ms: int = 520):
        """Brighten a few times (in the pill's own colour) to hint that it can be clicked."""
        import math
        from PySide6.QtCore import QVariantAnimation
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(float(times))
        anim.setDuration(ms * times)

        def step(v):
            self._pulse_a = abs(math.sin(math.pi * float(v)))
            self.update()

        def done():
            self._pulse_a = 0.0
            self.update()
        anim.valueChanged.connect(step)
        anim.finished.connect(done)
        self._pulse_anim = anim
        anim.start()

    def enterEvent(self, e):
        if self._clickable:
            self._hover = True
            self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self._hover:
            self._hover = False
            self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        r, g, b = self._rgb
        fill_a = 0.30 if self._hover else (0.22 if self._edited else 0.15)
        line_a = 0.95 if (self._hover or self._edited) else 0.42
        pa = getattr(self, "_pulse_a", 0.0)          # attention pulse: brighter fill and outline
        if pa:
            fill_a = fill_a + (0.45 - fill_a) * pa
            line_a = line_a + (1.0 - line_a) * pa
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        half = self._bw / 2
        rect = QRectF(self.rect()).adjusted(half, half, -half, -half)
        rad = rect.height() / 2
        p.setPen(QPen(QColor(r, g, b, round(line_a * 255)), self._bw))
        p.setBrush(QColor(r, g, b, round(fill_a * 255)))
        p.drawRoundedRect(rect, rad, rad)
        if self._shield:                     # SHIELD_GAP after the text, SHIELD_GAP before the edge
            sw, sh = shield_size(self.height())
            x = self._bw + self._pad_l + self._text_w + SHIELD_GAP
            paint_shield(p, QRectF(x, (self.height() - sh) / 2, sw, sh), PILLS["copy"][0])
        p.end()
        super().paintEvent(e)
        if getattr(self, "_cloud", False):
            self._paint_cloud()
        if getattr(self, "_paper", False):
            self._paint_paper()

    # Open editors on *release*: opening a popup during the press left Windows' implicit mouse grab
    # on this pill, and once the preview rebuilt, the window stopped receiving clicks.
    _BUTTONS = (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton)

    def mousePressEvent(self, e):
        if self._clickable and e.button() in self._BUTTONS:
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if self._clickable and e.button() in self._BUTTONS:
            e.accept()
            if self.rect().contains(e.position().toPoint()):
                sig = self.clicked if e.button() == Qt.MouseButton.LeftButton else self.right_clicked
                QTimer.singleShot(0, sig.emit)              # after the click has fully finished
            return
        super().mouseReleaseEvent(e)


class FlowLayout(QLayout):
    """Lays out widgets left to right, wrapping onto new lines (for pills)."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.widget().sizeHint() if it.widget() else it.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def clear(self):
        while self._items:
            it = self._items.pop()
            w = it.widget()
            if w:
                w.hide()            # hidden now, deleted shortly (never re-parented to a top-level window)
                w.deleteLater()

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = r.x(), r.y(), 0
        for it in self._items:
            # QWidgetItem reports 0x0 for a widget that hasn't been shown yet; ask the widget.
            hint = it.widget().sizeHint() if it.widget() else it.sizeHint()
            nx = x + hint.width() + self._spacing
            if nx - self._spacing > r.right() + 1 and line_h > 0:
                x, y = r.x(), y + line_h + self._spacing
                nx, line_h = x + hint.width() + self._spacing, 0
            if not test_only:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x, line_h = nx, max(line_h, hint.height())
        return y + line_h - rect.y() + m.bottom()



class MetaPill(Pill):
    """The metadata pill on a queue card, with a small icon after the text:

    * "missing":  "No Metadata Match" (orange) with a refresh arrow; click to search OMDb again
    * "searching": "Searching…" while it looks
    * "flash":    "Metadata Found!" (bright green) with a checkmark for a second, then it fades to
    * "found":    "Metadata" (a fainter green) with a checkmark (a refresh arrow while hovered);
                  click to check again
    ``faded`` (0..1) goes from the bright to the faint look."""
    TEXT = {"missing": "No Metadata Match", "searching": "Searching…", "flash": "Metadata Found!",
            "found": "Metadata"}
    ICON = {"missing": "refresh", "searching": None, "flash": "check", "found": "check"}   # green: a
    # checkmark, which turns into the refresh arrow while hovered (click = search again)
    finished = Signal()                     # the found flash has faded

    def __init__(self, state: str, tooltip: str = ""):
        kind = "warn" if state == "missing" else "neutral" if state == "searching" else "copy"
        super().__init__(self.TEXT[state], kind, tooltip, small=True, clickable=state != "searching")
        self.setToolTip(tooltip)
        self.state = state
        self._icon = self.ICON[state]
        self._fade = 1.0 if state == "found" else 0.0
        n = self._icon_size()
        if self._icon:                       # room for the icon after the text
            self.setStyleSheet(self.styleSheet().replace("padding: 0 7px 0 7px", f"padding: 0 {7 + n + 4}px 0 7px", 1))
        self._apply_fade()
        if state == "flash":
            QTimer.singleShot(1000, self._start_fade)

    def _icon_size(self) -> int:
        return max(8, round(self.fontMetrics().height() * 0.72))

    def _start_fade(self):
        try:
            self.setText(self.TEXT["found"])
        except RuntimeError:
            return                           # the card rebuilt its pills meanwhile
        a = QVariantAnimation(self)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.setDuration(700)
        a.setEasingCurve(QEasingCurve.Type.InOutQuad)
        a.valueChanged.connect(lambda v: (setattr(self, "_fade", float(v)), self._apply_fade()))
        a.finished.connect(self.finished.emit)
        a.start()
        self._anim = a

    def _apply_fade(self):
        """Bright green -> a fainter green: the fill, outline and text all ease towards the card."""
        if self.state not in ("flash", "found"):
            self._fg = QColor(PILLS["warn" if self.state == "missing" else "neutral"][0])
            return
        f = self._fade
        r, g, b = PILLS["copy"][1]
        cr, cg, cb = _rgb(CARD)
        k = READY_SOFT * f                               # how far towards the card colour
        self._rgb = (round(r + (cr - r) * k), round(g + (cg - g) * k), round(b + (cb - b) * k))
        fg = QColor(PILLS["copy"][0])
        card = QColor(CARD)
        fg = QColor(round(fg.red() + (card.red() - fg.red()) * READY_SOFT * f),
                    round(fg.green() + (card.green() - fg.green()) * READY_SOFT * f),
                    round(fg.blue() + (card.blue() - fg.blue()) * READY_SOFT * f))
        self._fg = fg
        import re as _re
        self.setStyleSheet(_re.sub(r"color: [^;]+;", f"color: {fg.name()};", self.styleSheet(), count=1))
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self._icon:
            return
        n = self._icon_size()
        x = self.width() - self._bw - 7 - n
        y = (self.height() - n) / 2
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(self._fg, max(1.4, n / 7))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        r = QRectF(x, y, n, n).adjusted(1, 1, -1, -1)
        icon = self._icon
        if icon == "check" and self._hover and self._clickable:
            icon = "refresh"                             # hovered: click to search again
        if icon == "check":
            p.drawPolyline(QPolygonF([QPointF(r.left() + r.width() * 0.08, r.top() + r.height() * 0.55),
                                      QPointF(r.left() + r.width() * 0.40, r.bottom() - r.height() * 0.10),
                                      QPointF(r.right() - r.width() * 0.04, r.top() + r.height() * 0.14)]))
        else:                                            # refresh: an open circle with an arrowhead
            p.drawArc(r, 60 * 16, 290 * 16)
            import math
            cx, cy, rad = r.center().x(), r.center().y(), r.width() / 2
            ang = math.radians(60)                       # where the arc starts (Qt: counter-clockwise)
            tip = QPointF(cx + rad * math.cos(ang), cy - rad * math.sin(ang))
            a = r.width() * 0.36
            p.drawPolyline(QPolygonF([QPointF(tip.x() - a, tip.y() - a * 0.15), tip,
                                      QPointF(tip.x() - a * 0.15, tip.y() + a * 0.95)]))
        p.end()


class LoadingPill(Pill):
    """A stand-in for a pill that isn't known yet (the movie is still being analysed): blank but for
    three dots in the middle, fading softly in and out. The fade is painted here (an opacity
    animation on a plain value): no QGraphicsEffect, which inside list cards that are grabbed,
    re-laid out and deleted while they animate is a known source of hard crashes."""
    LOW, HIGH, MS = 0.35, 0.8, 1100
    DOT, GAP = 2.4, 4.6          # dot diameter and the space between dots (px)

    def __init__(self, width: int):
        super().__init__("", "neutral", small=True)
        self.setFixedWidth(width)
        self.setToolTip("Analysing…")
        self._op = self.LOW
        a = QVariantAnimation(self)
        a.setDuration(self.MS)
        a.setKeyValueAt(0.0, self.LOW)
        a.setKeyValueAt(0.5, self.HIGH)
        a.setKeyValueAt(1.0, self.LOW)
        a.setEasingCurve(QEasingCurve.Type.InOutSine)
        a.setLoopCount(-1)
        a.valueChanged.connect(self._fade)
        a.start()
        self._anim = a

    def _fade(self, v):
        self._op = float(v)
        self.update()

    def text(self) -> str:       # what the pill stands for, to code that reads pills
        return "..."

    def paintEvent(self, e):
        r, g, b = self._rgb
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self._op)
        half = self._bw / 2
        rect = QRectF(self.rect()).adjusted(half, half, -half, -half)
        rad = rect.height() / 2
        p.setPen(QPen(QColor(r, g, b, round(0.42 * 255)), self._bw))
        p.setBrush(QColor(r, g, b, round(0.15 * 255)))
        p.drawRoundedRect(rect, rad, rad)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(PILLS["neutral"][0]))
        step = self.DOT + self.GAP
        x0, cy = self.width() / 2 - step, self.height() / 2
        for k in range(3):
            p.drawEllipse(QPointF(x0 + k * step, cy), self.DOT / 2, self.DOT / 2)
        p.end()


class RoundPill(Pill):
    """A small round pill with a gear (a card's advanced encode settings). Thick outline
    while its panel is open."""

    def __init__(self, kind: str = "encode", tooltip: str = "", small: bool = True):
        super().__init__("", kind, tooltip, small=small, clickable=True)
        self.setFixedWidth(self.height())

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg = QColor(PILLS["neutral"][0])
        m = __import__("re").search(r"color: (#[0-9a-fA-F]{6})", self.styleSheet())
        if m:
            fg = QColor(m.group(1))
        import math
        s = self.height()
        c = QPointF(s / 2, s / 2)
        outer, inner, hole = s * 0.29, s * 0.21, s * 0.085
        gear = QPainterPath()
        teeth = 8
        pts = []
        for i in range(teeth * 4):                 # each tooth: up the flank, across the top, down again
            a = 2 * math.pi * i / (teeth * 4) - math.pi / 2
            r = outer if i % 4 in (1, 2) else inner
            pts.append(QPointF(c.x() + r * math.cos(a), c.y() + r * math.sin(a)))
        gear.addPolygon(QPolygonF(pts))
        gear.closeSubpath()
        gear.addEllipse(c, hole, hole)             # the hole in the middle (odd-even fill)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fg)
        p.drawPath(gear)
        p.end()


class RfSlider(QWidget):
    """Constant Quality's RF on a slider, with its value and what it means (in a menu or a panel).
    ``changed(rf)`` fires when it's let go (or moved with the keys / wheel), ``moved`` while dragging."""
    changed = Signal(int)
    moved = Signal(int)

    def __init__(self, rf: int, lo: int, hi: int, default: int, parent: QWidget | None = None, width: int = 220):
        super().__init__(parent)
        from PySide6.QtWidgets import QSlider
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(2)
        top = QHBoxLayout()
        self.value = QLabel()
        self.value.setStyleSheet(f"color: {PILLS['encode'][0]}; font-weight: 700;")
        top.addWidget(self.value)
        top.addStretch(1)
        self.note = QLabel()
        self.note.setStyleSheet(f"color: {MUTED}; font-size: 8pt;")
        top.addWidget(self.note)
        lay.addLayout(top)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(lo, hi)
        self.slider.setValue(rf)
        self.slider.setPageStep(2)
        self.slider.setMinimumWidth(width)
        self.slider.setInvertedAppearance(True)       # better quality (lower RF) to the right, as in HandBrake
        self.slider.setToolTip("Constant Quality: lower RF looks better and makes a bigger file")
        lay.addWidget(self.slider)
        ends = QHBoxLayout()
        for t, al in (("Smaller file", Qt.AlignmentFlag.AlignLeft), ("Better quality", Qt.AlignmentFlag.AlignRight)):
            lb = QLabel(t)
            lb.setStyleSheet(f"color: {FAINT}; font-size: 7pt;")
            lb.setAlignment(al)
            ends.addWidget(lb, 1)
        lay.addLayout(ends)
        self._default = default
        self.slider.valueChanged.connect(self._show)
        self.slider.valueChanged.connect(lambda v: self.moved.emit(v))
        self.slider.valueChanged.connect(lambda v: None if self.slider.isSliderDown() else self.changed.emit(v))
        self.slider.sliderReleased.connect(lambda: self.changed.emit(self.slider.value()))
        self._show(rf)

    def _show(self, v: int):
        self.value.setText(f"RF {v}" + ("  (default)" if v == self._default else ""))
        self.note.setText("very high quality" if v <= 18 else "high quality" if v <= 21 else
                          "good quality" if v <= 24 else "smaller, softer" if v <= 27 else "small, soft")


class PillRow(QWidget):
    """A wrapping row of pills that keeps its own height in sync with its width.

    Qt doesn't reliably propagate height-for-width through scroll areas, so the row
    sets a fixed height for its current width whenever it's resized.
    """

    def __init__(self, pills: list[tuple[str, str]] = (), small: bool = False):
        super().__init__()
        self.setStyleSheet("background: transparent;")
        self.flow = FlowLayout(self, 5 if small else 6)
        for kind, text in pills:
            self.flow.addWidget(Pill(text, kind, small=small))
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._sync(400)

    def _sync(self, width: int):
        h = max(1, self.flow.heightForWidth(max(width, 50)))
        if self.height() != h or self.minimumHeight() != h:
            self.setFixedHeight(h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._sync(e.size().width())

    def addPill(self, text: str, kind: str = "neutral", tooltip: str = ""):
        self.flow.addWidget(Pill(text, kind, tooltip))
        self._sync(self.width())

    def clear(self):
        self.flow.clear()


def pill_row(pills: list[tuple[str, str]], small: bool = False) -> QWidget:
    return PillRow(pills, small)


# ============================================================================ progress widgets
class SegmentedProgress(QWidget):
    """A thick progress bar, drawn as one piece, that knows its tasks (e.g. 1080p | 720p | subs | upload).

    ``set_segments([(label, weight), …])`` defines the tasks; ``set_progress(p)`` takes the overall
    0..1 progress. It fills in caramel with a pulsing gradient sweeping across it and turns green when
    done; hovering shows the task it's on, and ``segment_progress()`` how far into it.
    """

    GAP = 6

    def __init__(self, height: int = 10, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._segs: list[tuple[str, float, float]] = [("", 0.0, 1.0)]
        self._split: float | None = None          # encode | upload: drawn as two pieces
        self._p = 0.0
        self._failed = False
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self.setMouseTracking(True)

    def set_segments(self, segments: list[tuple[str, float]]):
        total = sum(max(w, 0.0) for _, w in segments) or 1.0
        out, acc = [], 0.0
        for label, w in segments:
            start = acc / total
            acc += max(w, 0.0)
            out.append((label, start, acc / total))
        if out:                                   # float sums can land a hair above/below 1.0
            out[-1] = (out[-1][0], out[-1][1], 1.0)
        self._segs = out or [("", 0.0, 1.0)]
        self.update()

    def set_split(self, at: float | None):
        """Draw the bar as two pieces, split at ``at`` (the encode's share; the upload's after it), or
        as one (None)."""
        at = at if at is not None and 0.0 < at < 1.0 else None
        if at != self._split:
            self._split = at
            self.update()

    def set_progress(self, p: float, failed: bool = False):
        p = max(0.0, min(1.0, p))
        if p != self._p or failed != self._failed:
            self._p, self._failed = p, failed
            self.update()
            label = self.current_label()
            if label:
                self.setToolTip(f"{label} · {p * 100:.0f}% overall")
        self._update_timer()

    pause_key = None          # this queue paused: no highlight sweep

    def _active(self) -> bool:
        return 0.0 < self._p < 1.0 and not self._failed and self.isVisible() and not queue_paused(self.pause_key)

    def _pause_changed(self):
        self._update_timer()
        self.update()

    def _update_timer(self):
        if self._active():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, e):
        super().showEvent(e)
        self._update_timer()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _tick(self):
        self._phase = (self._phase + 0.022) % 1.0
        self.update()

    def current_label(self) -> str:
        return self.segment_progress()[0]

    def segment_progress(self) -> tuple[str, float]:
        """(label, 0..1 progress within the current segment)."""
        for label, a, b in self._segs:
            if self._p < b or b >= 1.0:
                return label, max(0.0, min(1.0, (self._p - a) / max(b - a, 1e-9)))
        return "", 1.0

    def paintEvent(self, _e):
        import math
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        # Drawn as one bar, or two (encode | upload) with set_split: the segments only name the steps
        # (the tooltip, a card's "720p · 62%").
        if self._split is None:
            segs, gap = [("", 0.0, 1.0)], 0
        else:
            segs, gap = [("", 0.0, self._split), ("", self._split, 1.0)], self.GAP
        r = h / 2
        usable = max(1.0, w - gap * (len(segs) - 1))
        # Every segment gets at least a short pill (tiny steps like "Analyze" would otherwise be dots);
        # the space for that comes proportionally out of the bigger segments.
        min_w = min(h * 4.0, usable / max(1, len(segs)))
        raw = [usable * (b - a) for _l, a, b in segs]
        small = sum(min_w for x_ in raw if x_ < min_w)
        big = sum(x_ for x_ in raw if x_ >= min_w) or 1.0
        scale = max(0.0, (usable - small) / big)
        widths = [min_w if x_ < min_w else x_ * scale for x_ in raw]
        x = 0.0
        p.setPen(Qt.PenStyle.NoPen)
        for (_label, a, b), sw in zip(segs, widths):
            p.setBrush(QColor(TRACK))
            p.drawRoundedRect(QRectF(x, 0, sw, h), r, r)
            if self._p > a:
                frac = 1.0 if (self._p >= b or self._p >= 0.9999) else (self._p - a) / max(b - a, 1e-9)
                fw = min(sw, max(h, sw * frac))                 # keep the rounded cap visible
                rect = QRectF(x, 0, fw, h)
                if self._failed:
                    p.setBrush(QColor(PILLS["error"][0]))
                elif frac >= 1.0:
                    p.setBrush(QColor(GREEN))                   # finished task
                elif queue_paused(self.pause_key):
                    p.setBrush(QColor(RUNNING))                 # paused: still, no sweep
                else:
                    # active task: caramel with a soft highlight sweeping across, gently pulsing
                    pulse = 0.5 + 0.5 * math.sin(self._phase * 2 * math.pi * 2)
                    grad = QLinearGradient(rect.left(), 0, rect.left() + max(fw, 1), 0)
                    base = QColor(RUNNING)
                    hi = QColor(RUNNING_HI).lighter(int(110 + 18 * pulse))
                    c = self._phase
                    grad.setColorAt(0.0, base)
                    grad.setColorAt(max(0.0, c - 0.18), base)
                    grad.setColorAt(c, hi)
                    grad.setColorAt(min(1.0, c + 0.18), base)
                    grad.setColorAt(1.0, base)
                    p.setBrush(grad)
                p.drawRoundedRect(rect, r, r)
            x += sw + gap
        p.end()


QUEUE_PAUSED = {"encode": False, "upload": False}   # set by the queues' Pause buttons


def queue_paused(key) -> bool:
    return bool(key) and QUEUE_PAUSED.get(key, False)


def set_queue_paused(key: str, on: bool):
    """A queue was paused / resumed: everything showing its work (throbbers, the queue line, the tab
    badge, progress bars; each tagged with ``pause_key``) redraws paused / running."""
    if QUEUE_PAUSED.get(key) == bool(on):
        return
    QUEUE_PAUSED[key] = bool(on)
    app = QApplication.instance()
    for w in (app.allWidgets() if app else []):
        if getattr(w, "pause_key", None) == key:
            hook = getattr(w, "_pause_changed", None)
            hook() if hook else w.update()


def paint_pause_bars(p: QPainter, rect: QRectF, color: str):
    """Two upright bars filling ``rect`` (a paused throbber)."""
    w, h = rect.width(), rect.height()
    bw = w * 0.3
    rr = bw * 0.3
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(rect.left() + w * 0.12, rect.top() + h * 0.1, bw, h * 0.8), rr, rr)
    p.drawRoundedRect(QRectF(rect.right() - w * 0.12 - bw, rect.top() + h * 0.1, bw, h * 0.8), rr, rr)


class Spinner(QWidget):
    """Small rotating arc ("throbber") for work without a measurable progress. With ``pause_key`` set
    and that queue paused, it stands still as a pause icon."""
    pause_key = None

    def __init__(self, size: int = 16, parent: QWidget | None = None, color: str | None = None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._angle = 0
        self._fixed = color                  # None = the theme's in-progress colour
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def start(self):
        self.show()
        if not self._timer.isActive():
            self._timer.start()

    def stop(self):
        self._timer.stop()
        self.hide()

    def set_running(self, on: bool):
        self.start() if on else self.stop()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        self._timer.start()

    def _tick(self):
        if queue_paused(self.pause_key):
            return
        self._angle = (self._angle + 8) % 360
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.width()
        if queue_paused(self.pause_key):
            paint_pause_bars(p, QRectF(1, 1, s - 2, s - 2), self._fixed or RUNNING)
            p.end()
            return
        pw = max(2.0, s / 7)
        rect = QRectF(pw / 2 + 0.5, pw / 2 + 0.5, s - pw - 1, s - pw - 1)
        col = QColor(self._fixed or RUNNING)
        track = QColor(col)
        track.setAlpha(55)
        p.setPen(QPen(track, pw, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawEllipse(rect)
        p.setPen(QPen(col, pw, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(rect, -self._angle * 16, 100 * 16)
        p.end()


def sub_panel_qss() -> str:
    """Style sheet for a card's subtitle panel. Set on the panel itself: the card's own sheet makes
    every background inside it transparent, and a closer sheet wins."""
    ar, ag, ab = ACCENT_RGB
    fr, fg, fb = _rgb(FAILED)
    return f"""
QFrame#CardSubs {{ background: transparent; border: none; }}
QFrame#SubRule {{ background: rgba(255, 255, 255, 0.05); border: none; }}
QPushButton#SubBtn, QPushButton#SubRemove {{ background: {BUTTON}; border: 1px solid {BUTTON_BORDER};
    border-radius: {RADIUS}px; color: {TEXT}; }}
QPushButton#SubBtn:hover, QPushButton#SubRemove:hover {{ background: {BUTTON_HOVER}; border-color: {BUTTON_BORDER_HOVER}; }}
QPushButton#SubBtn:disabled, QPushButton#SubRemove:disabled {{ color: {FAINT}; border-color: {BORDER}; background: {PANEL_HI}; }}
QPushButton#SubBtn, QPushButton#SubAdd, QPushButton#SubDone {{ padding: 3px 10px; font-weight: 600; border-radius: {RADIUS}px; }}
QPushButton#SubBtn[menu="true"], QPushButton#SubAdd[menu="true"] {{ padding-right: 22px; }}
QPushButton#SubBtn::menu-indicator, QPushButton#SubAdd::menu-indicator {{ subcontrol-position: right center; right: 7px; }}
QPushButton#SubAdd {{ color: {ACCENT_HI}; background: rgba({ar},{ag},{ab},0.14); border: 1px solid rgba({ar},{ag},{ab},0.6); }}
QPushButton#SubAdd:hover {{ background: rgba({ar},{ag},{ab},0.24); border-color: {ACCENT}; }}
QPushButton#SubAdd:disabled {{ color: {FAINT}; background: {PANEL_HI}; border-color: {BORDER}; }}
QPushButton#SubDone {{ background: {ACCENT}; color: {ACCENT_TEXT}; border: 1px solid {ACCENT}; padding: 3px 18px; }}
QPushButton#SubDone:hover {{ background: {ACCENT_HI}; border-color: {ACCENT_HI}; }}
QPushButton#SubRemove {{ padding: 0; min-width: 26px; max-width: 26px; min-height: 24px; max-height: 24px;
    font-size: 12pt; font-weight: 600; color: {MUTED}; }}
QPushButton#SubRemove:hover {{ color: {DANGER_TEXT}; background: rgba({fr},{fg},{fb},0.18); border-color: rgba({fr},{fg},{fb},0.6); }}
QPushButton#SubRemove:disabled {{ color: {FAINT}; }}
QPushButton#SubSeg {{ background: {BUTTON}; border: 1px solid {BUTTON_BORDER}; border-radius: {RADIUS}px;
    color: {MUTED}; padding: 3px 10px; font-weight: 600; }}
QPushButton#SubSeg:hover {{ background: {BUTTON_HOVER}; border-color: {BUTTON_BORDER_HOVER}; color: {TEXT}; }}
QPushButton#SubSeg:checked {{ color: {ACCENT_HI}; background: rgba({ar},{ag},{ab},0.16); border: 1px solid rgba({ar},{ag},{ab},0.7); }}
QPushButton#SubSeg:disabled {{ color: {FAINT}; border-color: {BORDER}; background: {PANEL_HI}; }}
QLabel#SubInfo {{ background: transparent; border: 1px solid {BUTTON_BORDER}; border-radius: {RADIUS}px;
    padding: 0 10px; color: {MUTED}; }}
QLabel#SubMain {{ color: {ACCENT_HI}; background: rgba({ar},{ag},{ab},0.16); border: 1px solid rgba({ar},{ag},{ab},0.7);
    border-radius: {RADIUS}px; font-weight: 600; }}
"""


class GrabCursor(QObject):
    """A card that can be dragged shows the grab hand on its empty space; anything on it you can click
    or type in (buttons, clickable pills, a renamable title, text fields) keeps the normal arrow.
    Watches the card's widgets as they come and go, so rows added later (e.g. the subtitle panel) are
    covered too."""

    @classmethod
    def attach(cls, card: QWidget):
        if getattr(card, "_grab_cursor", None) is None:
            card._grab_cursor = cls(card)

    def __init__(self, card: QWidget):
        super().__init__(card)
        card.setCursor(Qt.CursorShape.OpenHandCursor)
        self._watch(card)

    def _watch(self, w: QWidget):
        w.installEventFilter(self)
        for c in w.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
            self._watch(c)
            self._style(c)

    @staticmethod
    def _style(w: QWidget):
        from PySide6.QtWidgets import QAbstractButton, QComboBox
        if isinstance(w, (QAbstractButton, QLineEdit, QComboBox, QAbstractSpinBox)) or getattr(w, "_clickable", False):
            w.setCursor(Qt.CursorShape.ArrowCursor)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.Type.ChildAdded and isinstance(ev.child(), QWidget):
            ev.child().installEventFilter(self)
        elif t == QEvent.Type.ChildPolished and isinstance(ev.child(), QWidget):
            self._watch(ev.child())                 # built by now: its type and children are known
            self._style(ev.child())
        return False


def lift_luminance(color: str, factor: float) -> str:
    """``color`` with its relative luminance times ``factor`` (same hue: linear RGB scaled evenly)."""
    c = QColor(color)

    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    def srgb(v):
        v = min(1.0, max(0.0, v))
        return round(255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055))
    r, g, b = (srgb(lin(x) * factor) for x in (c.red(), c.green(), c.blue()))
    return f"#{r:02x}{g:02x}{b:02x}"


class CardRow(QWidget):
    """A list row that draws its own rounded card: normal, hover, selected, finished (green) and
    failed (red)."""

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet("background: transparent;")
        self.selected = False
        self.done = False
        self.failed = False
        self.running = False
        self._hover = False

    def set_selected(self, on: bool):
        if on != self.selected:
            self.selected = on
            self.update()

    def set_done(self, on: bool):
        if on != self.done:
            self.done = on
            self.update()

    def set_running(self, on: bool):
        if on != self.running:
            self.running = on
            self.update()

    def set_failed(self, on: bool):
        if on != self.failed:
            self.failed = on
            self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.failed or self.done or self.running:
            base, _hover, _sel, line = FAILED_CARD if self.failed else DONE_CARD if self.done else RUNNING_CARD
            edge = RED if self.failed else GREEN if self.done else RUNNING
            border, bw = (edge, 2) if self.selected else (line, 1)
        elif self.selected:                       # neutral, whatever the theme's accent
            base, border, bw = LIST_CARD, LIST_BORDER_SEL, 2
        else:
            base = LIST_CARD
            border, bw = (LIST_BORDER_HI, 1) if self._hover else (LIST_BORDER, 1)
        # the fill: one solid colour; hovered or selected only a little (CARD_HI_LUM) more luminance than at rest
        bg = lift_luminance(base, CARD_HI_LUM) if (self.selected or self._hover) else base
        rect = QRectF(self.rect()).adjusted(bw / 2, bw / 2, -bw / 2, -bw / 2)
        if self.selected:                        # the outline: darker at the top, lighter below
            edge_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            edge_grad.setColorAt(0.0, QColor(mix(border, "#000000", CARD_EDGE_SHADE)))
            edge_grad.setColorAt(1.0, QColor(mix(border, TEXT, CARD_EDGE_SHADE)))
            p.setPen(QPen(edge_grad, bw))
        else:
            p.setPen(QPen(QColor(border), bw))
        p.setBrush(QColor(bg))
        p.drawRoundedRect(rect, RADIUS_CARD, RADIUS_CARD)
        p.end()


class DropUpCombo(QComboBox):
    """A combo box whose list opens upwards, above the box (for controls at the bottom of a window)."""

    def showPopup(self):
        super().showPopup()
        popup = self.view().window()
        top = self.mapToGlobal(QPoint(0, 0))
        popup.move(popup.x(), top.y() - popup.height() - 2)


class ElideDropUpCombo(DropUpCombo):
    """A drop-up combo that shortens a long current choice with "…" instead of clipping it."""

    def paintEvent(self, _e):
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox, QStylePainter
        p = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        p.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, opt)
        r = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, opt,
                                        QStyle.SubControl.SC_ComboBoxEditField, self)
        opt.currentText = self.fontMetrics().elidedText(self.currentText(), Qt.TextElideMode.ElideRight,
                                                         max(10, r.width() - 4))
        p.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, opt)


class ColumnsDelegate(QStyledItemDelegate):
    """Combo list items as two columns: "Slow (Kino Quality)" -> "Slow" | "(Kino Quality)", the bracketed
    parts lined up after the longest first word."""

    GAP = 8

    def _split(self, text: str) -> tuple[str, str]:
        head, sep, tail = text.partition(" (")
        return (head, "(" + tail) if sep else (text, "")

    def _col(self, opt, index) -> int:
        fm = opt.fontMetrics
        model = index.model()
        return max(fm.horizontalAdvance(self._split(str(model.index(r, 0).data() or ""))[0])
                   for r in range(model.rowCount()))

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        head, tail = self._split(opt.text)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        text_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        painter.save()
        painter.setPen(opt.palette.color(QPalette.ColorRole.HighlightedText if opt.state & QStyle.StateFlag.State_Selected
                                         else QPalette.ColorRole.Text))
        flags = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        painter.drawText(text_rect, flags, head)
        if tail:
            painter.drawText(text_rect.adjusted(self._col(opt, index) + self.GAP, 0, 0, 0), flags, tail)
        painter.restore()

    def sizeHint(self, option, index):
        s = super().sizeHint(option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        fm = opt.fontMetrics
        tail_w = max(fm.horizontalAdvance(self._split(str(index.model().index(r, 0).data() or ""))[1])
                     for r in range(index.model().rowCount()))
        extra = self._col(opt, index) + self.GAP + tail_w - fm.horizontalAdvance(opt.text)
        return QSize(s.width() + max(0, extra) + 6, s.height())


def install_card_list(lst, spacing: int = 10):
    """Make a QListWidget show its row widgets as separate cards and keep their selection state."""
    lst.setObjectName("CardList")
    lst.setSpacing(spacing // 2)

    def sync():
        for i in range(lst.count()):
            w = lst.itemWidget(lst.item(i))
            if isinstance(w, CardRow):
                w.set_selected(lst.item(i).isSelected())
    lst.itemSelectionChanged.connect(sync)
    lst._sync_cards = sync          # call after adding rows that start selected
    # like the preview's fade, but short and subtle, at both ends (only where there's more to scroll to)
    lst._fade = BottomFade(lst, height=12, strength=0.6)
    lst._fade_top = BottomFade(lst, height=12, strength=0.6, top=True)

    # Qt leaves the item spacing above the first card and below the last. When the list scrolls,
    # trim that from both ends of the scroll range, so scrolled all the way up (or down) the first
    # (last) card sits exactly on the cut-off line, which is also where the scroll track ends.
    bar = lst.verticalScrollBar()

    def trim(lo: int, hi: int):
        gap = lst.spacing()
        if lo == 0 and gap > 0:                    # Qt's own range (ours never starts at 0)
            # a list too short to scroll is still shifted by the gap, so it starts flush too
            bar.setRange(gap, max(gap, hi - gap))
    bar.rangeChanged.connect(trim)
    trim(bar.minimum(), bar.maximum())             # Qt only reports changes: start trimmed


class CopyMark(QWidget):
    """A person with an outlined "shadow" person just behind them, to the right: this movie is a copy
    made at the duplicate question ("Title Year (2)"). Drawn in the card file name's faint colour."""

    SIZE = 14

    def __init__(self, tip: str = "A copy: saved next to an existing movie of the same name"):
        super().__init__()
        self.setFixedSize(self.SIZE + 4, self.SIZE)
        self.setToolTip(tip)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    @staticmethod
    def _person(x: float, k: float) -> QPainterPath:
        """A head and rounded shoulders, 10 units wide, with its left edge at ``x``."""
        path = QPainterPath()
        path.addEllipse(QPointF(x + 5 * k, 4.2 * k), 2.7 * k, 2.7 * k)
        body = QPainterPath()
        body.moveTo(x + 0.6 * k, 13.4 * k)
        body.lineTo(x + 0.6 * k, 11.8 * k)
        body.cubicTo(QPointF(x + 0.6 * k, 8.6 * k), QPointF(x + 3 * k, 7.9 * k), QPointF(x + 5 * k, 7.9 * k))
        body.cubicTo(QPointF(x + 7 * k, 7.9 * k), QPointF(x + 9.4 * k, 8.6 * k), QPointF(x + 9.4 * k, 11.8 * k))
        body.lineTo(x + 9.4 * k, 13.4 * k)
        body.closeSubpath()
        return path.united(body)

    def paintEvent(self, _e):
        from PySide6.QtGui import QPixmap
        k = self.SIZE / 14
        dpr = self.devicePixelRatioF()
        px = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        px.setDevicePixelRatio(dpr)
        px.fill(Qt.GlobalColor.transparent)
        c = QColor(mix(FAINT, LIST_CARD, CARD_FILE_FADE))
        p = QPainter(px)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        front, shadow = self._person(0.5 * k, k), self._person(5.2 * k, k)
        p.setPen(QPen(c, 1.1 * k))                       # the shadow: outline only, behind
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(shadow)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        p.setPen(QPen(Qt.GlobalColor.black, 2.4 * k))    # a little gap around the front person
        p.setBrush(Qt.GlobalColor.black)
        p.drawPath(front)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPath(front)
        p.end()
        q = QPainter(self)
        q.drawPixmap(0, 0, px)
        q.end()


class ElideLabel(QLabel):
    """Single-line label that ends in "…" when it doesn't fit, instead of being cut mid-character."""

    def __init__(self, text: str = "", name: str = ""):
        super().__init__()
        if name:
            self.setObjectName(name)
        self._full = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str):
        self._full = text
        self._apply()

    def text(self) -> str:
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply()

    def _apply(self):
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(10, self.width()))
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")


class _HoverBox(QWidget):
    """The title's hover box: a rounded field outline that fades in and out. Its fade is painted (no
    QGraphicsEffect), so grabbing the card for a drag preview mid-fade is safe."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.opacity = 0.0

    def set_opacity(self, v: float):
        self.opacity = v
        self.update()

    def paintEvent(self, _e):
        if self.opacity <= 0.01:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self.opacity)
        p.setPen(QPen(QColor(BORDER_HI), 1))
        p.setBrush(QColor(INPUT))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
        p.end()


class EditableTitle(ElideLabel):
    """A card's title that can be renamed in place. When ``editable``, hovering it fades in an edit
    box around it and one click starts editing (the card is selected too); Enter or clicking away
    saves, Esc cancels. ``renamed`` carries the new text (only when it changed). Clicks on a title
    that can't be edited go to the card as usual."""
    renamed = Signal(str)
    PAD = (6, 3)                       # the box / editor reach this far outside the label

    def __init__(self, text: str = "", name: str = ""):
        self.editable = False
        self.edit_text = ""            # what the editor starts with (e.g. the title without its year)
        self.why_not = ""              # tooltip when it can't be renamed right now
        self._ed = None
        self._box = None               # the hover box (a sibling under the label), made on first hover
        super().__init__(text, name)

    MIN_CHARS = 12                     # the box / editor are at least this many characters wide

    def _box_rect(self, text: str | None = None) -> QRect:
        """The hover box / editor: from just left of the title, out to the right past the pencil (or the
        text being typed), at least MIN_CHARS wide and never past the end of the title's row."""
        px, py = self.PAD
        fm = self.fontMetrics()
        if text is None:
            want = fm.horizontalAdvance(QLabel.text(self)) + max(7, self._pen_size() // 2) + self._pen_size() + 6
        else:
            want = fm.horizontalAdvance(text) + 2 * px + 12     # the editor's padding and the caret
        want = max(want, fm.averageCharWidth() * self.MIN_CHARS)
        g = self.geometry()
        return QRect(g.left() - px, g.top() - py, min(want, g.width()) + 2 * px, g.height() + 2 * py)

    def _fade_box(self, show: bool):
        if self._box is None:
            if not show or self.parentWidget() is None:
                return
            box = _HoverBox(self.parentWidget())
            anim = QVariantAnimation(box)
            anim.setDuration(140)
            anim.valueChanged.connect(lambda v: box.set_opacity(float(v)))
            anim.finished.connect(lambda: box.setVisible(box.opacity > 0.01))
            self._box_anim = anim
            self._box = box
        self._box.setGeometry(self._box_rect())
        self._box.stackUnder(self)
        if show:
            self._box.show()
        a = self._box_anim
        a.stop()
        a.setStartValue(self._box.opacity)
        a.setEndValue(1.0 if show else 0.0)
        a.start()

    def enterEvent(self, e):
        if self.editable and self._ed is None:
            self._fade_box(True)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._fade_box(False)
        super().leaveEvent(e)

    def moveEvent(self, e):
        super().moveEvent(e)
        if self._box is not None:
            self._box.setGeometry(self._box_rect())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._box is not None:
            self._box.setGeometry(self._box_rect())

    def _pen_size(self) -> int:
        return max(10, round(self.fontMetrics().height() * 0.62))

    def _pen_rect(self) -> QRect:
        """The pencil, right after the shown text (an empty rect when it can't be renamed)."""
        if not self.editable or self._ed is not None:
            return QRect()
        n = self._pen_size()
        fm = self.fontMetrics()
        x = self.contentsRect().left() + fm.horizontalAdvance(QLabel.text(self)) + max(7, n // 2) + 3
        # centred on the letters themselves (between the middle of the capitals and of the lower-case
        # ones), not on the line box, whose room for descenders and accents left it riding high
        cr = self.contentsRect()
        mf = QFontMetricsF(self.font())
        baseline = cr.top() + (cr.height() - mf.height()) / 2 + mf.ascent()
        mid = baseline - (mf.capHeight() + mf.xHeight()) / 4
        return QRect(x, round(mid - n / 2), n, n)

    def paintEvent(self, e):
        if self._ed is not None:           # while editing the editor sits on top: don't show through
            return
        super().paintEvent(e)
        r = self._pen_rect()
        if r.isEmpty():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = QColor(MUTED)
        pen = QPen(col, max(1.3, r.width() / 9))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        f = QRectF(r).adjusted(1, 1, -1, -1)
        w = f.width()
        body = QPainterPath()                  # a pencil at 45 degrees, point at the bottom-left
        body.moveTo(f.left() + w * 0.72, f.top())
        body.lineTo(f.right(), f.top() + w * 0.28)
        body.lineTo(f.left() + w * 0.30, f.bottom() - w * 0.02)
        body.lineTo(f.left(), f.bottom())
        body.lineTo(f.left() + w * 0.02, f.bottom() - w * 0.30)
        body.closeSubpath()
        p.drawPath(body)
        p.drawLine(QPointF(f.left() + w * 0.58, f.top() + w * 0.14), QPointF(f.right() - w * 0.14, f.top() + w * 0.42))
        p.end()

    def mousePressEvent(self, e):
        if not self.editable or e.button() != Qt.MouseButton.LeftButton:
            e.ignore()                     # the card / list handles it (select, drag...)
            return
        e.accept()
        self._select_card(e.globalPosition().toPoint())
        self.start_edit()

    def _select_card(self, gpos):
        """One click edits, and still selects the card it's on (the list doesn't see the click)."""
        w = self.parentWidget()
        while w is not None and not isinstance(w, QListWidget):
            w = w.parentWidget()
        if w is not None:
            item = w.itemAt(w.viewport().mapFromGlobal(gpos))
            if item is not None:
                w.setCurrentItem(item)

    def set_editable(self, on: bool, edit_text: str = "", why_not: str = ""):
        self.editable, self.edit_text, self.why_not = bool(on), edit_text, why_not
        if self.editable:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.unsetCursor()
        self._apply()
        if not self.editable:
            self._fade_box(False)

    def _apply(self):
        if not self.editable:
            return self._apply_tip(super()._apply)

        def elide_with_room():                 # leave room for the pencil after the text
            room = max(10, self.width() - self._pen_size() * 2)
            shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, room)
            QLabel.setText(self, shown)
            self.setToolTip(self._full if shown != self._full else "")
        self._apply_tip(elide_with_room)

    def _apply_tip(self, apply):
        apply()
        hint = "Click to rename" if self.editable else self.why_not
        full = self.toolTip()
        self.setToolTip("\n".join(t for t in (full, hint) if t))

    def mouseDoubleClickEvent(self, e):
        if not self.editable:
            e.ignore()                 # the card / list handles it (open folder, open manifest...)
            return
        e.accept()
        self.start_edit()

    def start_edit(self):
        if self._ed is not None or self.parentWidget() is None:
            return
        if self._box is not None:          # the editor takes the hover box's place
            self._box_anim.stop()
            self._box.set_opacity(0.0)
            self._box.hide()
        ed = QLineEdit(self.parentWidget())
        ed.setObjectName("TitleEdit")
        ed.setFont(self.font())
        ed.setText(self.edit_text or self.text())
        start = self._box_rect()               # where the hover box was: the editor never gets narrower
        fit = lambda t: (lambda g: g if g.width() >= start.width() else start)(self._box_rect(t))
        ed.selectAll()
        ed.installEventFilter(self)
        ed.textChanged.connect(lambda t: ed.setGeometry(fit(t)))   # grows as you type
        ed.setGeometry(fit(ed.text()))
        ed.returnPressed.connect(lambda: self._finish(True))
        ed.editingFinished.connect(lambda: self._finish(True))
        self._ed = ed
        self.update()
        ed.show()
        ed.raise_()
        ed.setFocus()

    def eventFilter(self, obj, ev):
        if obj is self._ed and ev.type() == QEvent.Type.KeyPress and ev.key() == Qt.Key.Key_Escape:
            self._finish(False)
            return True
        return False

    def _finish(self, commit: bool):
        ed, self._ed = self._ed, None
        if ed is None:
            return
        text = " ".join(ed.text().split())
        ed.removeEventFilter(self)
        ed.hide()
        ed.deleteLater()
        self.update()
        if commit and text and text != (self.edit_text or self.text()):
            self.renamed.emit(text)


class ProgressBubble(QWidget):
    """SegmentedProgress plus a small bubble on its right with the overall percentage."""

    def __init__(self, height: int = 10, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.bar = SegmentedProgress(height)
        lay.addWidget(self.bar, 1)
        self.bubble = QLabel("0%")
        bh = height + 8                      # in proportion to the bar
        self.bubble.setFixedHeight(bh)
        self.bubble.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bubble.setMinimumWidth(self.bubble.fontMetrics().horizontalAdvance("100%") + 14)
        self._bubble_h = bh
        self._style(False, False)
        lay.addWidget(self.bubble)
        self.setFixedHeight(bh)

    def _style(self, done: bool, failed: bool):
        if failed:
            fg, (r, g, b) = PILLS["error"]
        elif done:
            fg, (r, g, b) = GREEN, GREEN_TINT
        else:
            fg, (r, g, b) = PILLS["running"]
        self.bubble.setStyleSheet(
            f"QLabel {{ color: {fg}; background: rgba({r},{g},{b},0.16); border: 1px solid rgba({r},{g},{b},0.45);"
            f" border-radius: {self._bubble_h // 2}px; padding: 0 6px; font-size: 8pt; font-weight: 700; }}")

    # SegmentedProgress API ------------------------------------------------------
    def set_segments(self, segments):
        self.bar.set_segments(segments)

    def set_split(self, at):
        self.bar.set_split(at)

    def set_progress(self, p: float, failed: bool = False):
        self.bar.set_progress(p, failed)
        self.bubble.setText(f"{max(0.0, min(1.0, p)) * 100:.0f}%")
        self._style(p >= 0.9999 and not failed, failed)
        self.setToolTip(self.bar.toolTip())

    def current_label(self) -> str:
        return self.bar.current_label()

    def segment_progress(self):
        return self.bar.segment_progress()


class _PulsePainter(QObject):
    """Paints a pulse's glow onto its card, between the card's own background and its contents:
    the card isn't restyled, so its layout and text don't move or re-render while it pulses."""

    def __init__(self, widget: QWidget, rgb):
        super().__init__(widget)
        self.w, self.rgb, self.a = widget, rgb, 0.0
        widget.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if obj is self.w and ev.type() == QEvent.Type.Paint and self.a > 0.0:
            type(obj).paintEvent(obj, ev)                   # the card as usual
            r, g, b = self.rgb
            p = QPainter(obj)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(obj.rect()).adjusted(1, 1, -1, -1)
            p.setPen(QPen(QColor(r, g, b, round(255 * (0.25 + 0.75 * self.a))), 2))
            p.setBrush(QColor(r, g, b, round(255 * 0.13 * self.a)))
            p.drawRoundedRect(rect, RADIUS_CARD, RADIUS_CARD)
            p.end()
            return True                                     # children paint on top afterwards
        return False

    def done(self):
        self.a = 0.0
        try:
            self.w.removeEventFilter(self)
            self.w.update()
            if getattr(self.w, "_pulse_painter", None) is self:
                self.w._pulse_painter = None      # finished: a later pulse starts afresh
        except RuntimeError:
            pass
        try:
            self.deleteLater()
        except RuntimeError:                      # already gone
            pass


NEUTRAL_PULSE = (226, 226, 220)      # an attention pulse that isn't a warning: neutral off-white


def pulse(widget: QWidget, rgb=(240, 140, 60), times: int = 3, ms: int = 520):
    """Draw attention to a card: its outline and background glow ``times`` times, then go back to
    normal. The glow is painted over the card's background (see _PulsePainter), never restyled."""
    from PySide6.QtCore import QVariantAnimation, QEasingCurve
    import math
    old = getattr(widget, "_pulse_anim", None)
    if old is not None:
        try:
            old.stop()
        except RuntimeError:
            pass
        old_painter = getattr(widget, "_pulse_painter", None)
        if old_painter is not None:
            try:
                old_painter.done()
            except RuntimeError:
                pass
    painter = _PulsePainter(widget, rgb)
    anim = QVariantAnimation(widget)
    anim.setStartValue(0.0)
    anim.setEndValue(float(times))
    anim.setDuration(ms * times)
    anim.setEasingCurve(QEasingCurve.Type.Linear)

    def step(v):
        painter.a = abs(math.sin(math.pi * float(v)))      # 0 -> 1 -> 0 for each pulse
        widget.update()

    anim.valueChanged.connect(step)
    anim.finished.connect(painter.done)
    widget._pulse_anim, widget._pulse_painter = anim, painter
    anim.start()


def _circle(p: QPainter, color: str, size: float):
    p.setPen(QPen(QColor(color), size / 15, Qt.PenStyle.SolidLine))
    p.setBrush(Qt.BrushStyle.NoBrush)
    m = size / 15 / 2 + 0.5
    p.drawEllipse(QRectF(m, m, size - 2 * m, size - 2 * m))


SHIELD_GAP = 7          # px between a label's text and its shield, and between the shield and the edge


def _shield_path(w: float, h: float) -> QPainterPath:
    path = QPainterPath()
    path.moveTo(w * 0.5, h * 0.02)
    path.lineTo(w * 0.96, h * 0.19)
    path.cubicTo(w * 0.96, h * 0.62, w * 0.76, h * 0.86, w * 0.5, h * 0.99)
    path.cubicTo(w * 0.24, h * 0.86, w * 0.04, h * 0.62, w * 0.04, h * 0.19)
    path.closeSubpath()
    return path


def shield_image(w: float, h: float, color: str, dpr: float = 1.0) -> QImage:
    """A solid shield with the checkmark cut out of it (the background shows through the tick):
    full (admin) API access is connected. ``w`` x ``h`` in logical pixels."""
    img = QImage(max(1, round(w * dpr)), max(1, round(h * dpr)), QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(dpr, dpr)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPath(_shield_path(w, h))
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)     # punch the tick out
    p.setPen(QPen(Qt.GlobalColor.black, max(1.4, w * 0.15), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolyline(QPolygonF([QPointF(w * 0.29, h * 0.50), QPointF(w * 0.45, h * 0.65),
                              QPointF(w * 0.72, h * 0.35)]))
    p.end()
    img.setDevicePixelRatio(dpr)
    return img


def paint_shield(p: QPainter, rect: QRectF, color: str):
    """Draw the shield (see shield_image) into ``rect``."""
    dpr = p.device().devicePixelRatioF() if p.device() is not None else 1.0
    p.drawImage(rect.topLeft(), shield_image(rect.width(), rect.height(), color, dpr))


_INK_CACHE: dict = {}


def text_ink_end(font: QFont, text: str) -> float:
    """Where ``text``'s last painted pixel ends, in logical px from the text origin. Font metrics
    (tightBoundingRect) can be a few px off, so the text is drawn once at the screen's pixel density
    (so the glyphs are hinted the way the widget draws them) and measured; cached."""
    from PySide6.QtGui import QGuiApplication
    scr = QGuiApplication.primaryScreen()
    ss = scr.devicePixelRatio() if scr is not None else 1.0   # render like the screen does (hinting)
    key = (font.toString(), text, ss)
    if key in _INK_CACHE:
        return _INK_CACHE[key]
    fm = QFontMetricsF(font)
    w = int((fm.horizontalAdvance(text) + fm.height()) * ss) + 8
    h = int(fm.height() * ss) + 8
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(ss)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.setFont(font)
    p.setPen(QColor("#ffffff"))
    p.drawText(QPointF(0, fm.ascent()), text)
    p.end()
    last = 0
    for x in range(w - 1, -1, -1):                      # rightmost column with any ink
        if any(img.pixelColor(x, y).alpha() > 40 for y in range(0, h, 2)):
            last = x + 1
            break
    end = last / ss if last else fm.horizontalAdvance(text)
    _INK_CACHE[key] = end
    return end


def shield_size(height: float) -> tuple[float, float]:
    """(width, height) of the shield drawn on a label ``height`` px tall."""
    sh = height * 0.58
    return sh * 0.86, sh


def shield_icon(color: str | None = None, size: int = 30):
    from PySide6.QtGui import QIcon, QPixmap
    img = shield_image(size * 0.8, size * 0.88, color or GREEN, 2.0)
    px = QPixmap(size * 2, size * 2)
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(2.0)
    p = QPainter(px)
    p.drawImage(QPointF(size * 0.1, size * 0.06), img)
    p.end()
    return QIcon(px)


def cancel_icon(color: str | None = None, size: int = 36):
    """An X inside a circle (cancel the running encode / upload); matches the trash and redo icons."""
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(size, size)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = color or MUTED
    _circle(p, c, size)
    s = size / 36
    p.setPen(QPen(QColor(c), 2.4 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawLine(QPointF(13.5 * s, 13.5 * s), QPointF(22.5 * s, 22.5 * s))
    p.drawLine(QPointF(22.5 * s, 13.5 * s), QPointF(13.5 * s, 22.5 * s))
    p.end()
    return QIcon(px)


def trash_icon(color: str | None = None, size: int = 36):
    """A small trash can inside a circle (the same size as the redo icon)."""
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(size, size)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = color or MUTED
    _circle(p, c, size)
    s = size / 36
    p.setPen(QPen(QColor(c), 2.2 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawLine(QPointF(11 * s, 12.5 * s), QPointF(25 * s, 12.5 * s))                     # lid
    p.drawPolyline(QPolygonF([QPointF(15.5 * s, 12.5 * s), QPointF(16 * s, 10 * s), QPointF(20 * s, 10 * s),
                              QPointF(20.5 * s, 12.5 * s)]))
    p.drawPolyline(QPolygonF([QPointF(13 * s, 15 * s), QPointF(14 * s, 26 * s), QPointF(22 * s, 26 * s),
                              QPointF(23 * s, 15 * s)]))
    for x in (16.7, 19.3):                                                               # ribs
        p.drawLine(QPointF(x * s, 17.5 * s), QPointF(x * s, 23.5 * s))
    p.end()
    return QIcon(px)


def redo_icon(color: str | None = None, size: int = 36):
    """Two circling arrows (do it again), drawn in a circle the size of the trash icon."""
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(size, size)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = QColor(color or MUTED)
    _circle(p, c.name(), size)
    s = size / 36
    r = QRectF(10.5 * s, 10.5 * s, 15 * s, 15 * s)
    p.setPen(QPen(c, 2.2 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    import math
    for start in (20, 200):                       # two arcs, each ending in an arrowhead
        p.drawArc(r, start * 16, 130 * 16)
        end = math.radians(start + 130)
        cx, cy, rr = r.center().x(), r.center().y(), r.width() / 2
        tip = QPointF(cx + rr * math.cos(end), cy - rr * math.sin(end))
        # arrowhead pointing along the arc direction (counter-clockwise)
        tang = (-math.sin(end), -math.cos(end))
        norm = (math.cos(end), -math.sin(end))
        a = 3.4 * s
        p.setBrush(c)
        p.drawPolygon(QPolygonF([
            QPointF(tip.x() + tang[0] * a, tip.y() + tang[1] * a),
            QPointF(tip.x() - norm[0] * a * 0.8, tip.y() - norm[1] * a * 0.8),
            QPointF(tip.x() + norm[0] * a * 0.8, tip.y() + norm[1] * a * 0.8)]))
        p.setBrush(Qt.BrushStyle.NoBrush)
    p.end()
    return QIcon(px)


def download_icon(color: str | None = None, size: int = 36):
    """A down arrow in a circle (download), the size of the trash icon."""
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(size, size)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = color or MUTED
    _circle(p, c, size)
    s = size / 36
    p.setPen(QPen(QColor(c), 2.4 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawLine(QPointF(18 * s, 10.5 * s), QPointF(18 * s, 24.5 * s))                     # shaft
    p.drawPolyline(QPolygonF([QPointF(12.5 * s, 19 * s), QPointF(18 * s, 24.5 * s),       # head
                              QPointF(23.5 * s, 19 * s)]))
    p.end()
    return QIcon(px)


def up_icon(color: str | None = None, size: int = 20):
    """An up arrow (go to the parent folder)."""
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(size * 2, size * 2)
    px.setDevicePixelRatio(2)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 20
    p.setPen(QPen(QColor(color or MUTED), 2.0 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.drawLine(QPointF(10 * s, 16 * s), QPointF(10 * s, 4.5 * s))                        # shaft
    p.drawPolyline(QPolygonF([QPointF(5 * s, 9.5 * s), QPointF(10 * s, 4.5 * s),         # head
                              QPointF(15 * s, 9.5 * s)]))
    p.end()
    return QIcon(px)


def _speed_pixmap(size: int):
    from PySide6.QtGui import QPixmap
    px = QPixmap(size * 2, size * 2)
    px.setDevicePixelRatio(2)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 20, size / 20)                # drawn on a 20 x 20 grid
    p.setPen(Qt.PenStyle.NoPen)
    return px, p


def turtle_icon(color: str | None = None, size: int = 18):
    """A turtle (Slow): a domed shell, head, legs and a little tail."""
    from PySide6.QtGui import QIcon
    px, p = _speed_pixmap(size)
    p.setBrush(QColor(color or MUTED))
    shell = QPainterPath()
    shell.moveTo(2.5, 13.2)
    shell.cubicTo(3.0, 4.5, 14.0, 4.5, 14.5, 13.2)
    shell.closeSubpath()
    p.drawPath(shell)
    neck = QPainterPath()
    neck.moveTo(13.2, 10.6)
    neck.quadTo(15.0, 9.8, 16.4, 10.2)
    neck.lineTo(16.4, 12.6)
    neck.lineTo(13.8, 12.9)
    neck.closeSubpath()
    p.drawPath(neck)
    p.drawEllipse(QPointF(17.2, 11.0), 2.3, 2.0)                       # head
    p.drawRoundedRect(QRectF(4.0, 12.6, 2.4, 3.6), 1.0, 1.0)            # legs
    p.drawRoundedRect(QRectF(10.6, 12.6, 2.4, 3.6), 1.0, 1.0)
    p.drawPolygon(QPolygonF([QPointF(2.8, 12.0), QPointF(0.6, 13.6), QPointF(3.2, 13.6)]))   # tail
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)   # three cut-out scutes
    for cx, cy in ((6.0, 10.4), (11.0, 10.4), (8.5, 7.6)):
        p.drawEllipse(QPointF(cx, cy), 1.05, 1.05)
    p.end()
    return QIcon(px)


def rabbit_icon(color: str | None = None, size: int = 18):
    """A rabbit (Fast): long ears, mid-hop."""
    from PySide6.QtGui import QIcon
    px, p = _speed_pixmap(size)
    p.setBrush(QColor(color or MUTED))
    p.drawEllipse(QPointF(9.0, 13.0), 6.4, 4.0)                        # body
    p.drawEllipse(QPointF(15.0, 9.6), 3.0, 2.6)                        # head
    for dx, ang in ((0.0, -8.0), (2.4, 12.0)):                         # ears
        p.save()
        p.translate(14.2 + dx, 7.6)
        p.rotate(ang)
        p.drawEllipse(QPointF(0.0, -3.6), 1.1, 3.6)
        p.restore()
    p.drawEllipse(QPointF(2.6, 11.4), 1.6, 1.6)                        # tail
    p.drawEllipse(QPointF(5.2, 16.2), 2.6, 1.3)                        # hind foot
    p.drawEllipse(QPointF(13.2, 16.4), 1.4, 1.2)                       # front foot
    p.end()
    return QIcon(px)


def rocket_icon(color: str | None = None, size: int = 18):
    """A rocket (Turbo), flying up and to the right, with a flame."""
    from PySide6.QtGui import QIcon
    px, p = _speed_pixmap(size)
    c = QColor(color or MUTED)
    p.translate(10, 10)
    p.rotate(45)
    p.setBrush(c)
    body = QPainterPath()
    body.moveTo(0.0, -9.0)
    body.cubicTo(3.6, -6.0, 3.4, 1.0, 2.6, 4.0)
    body.lineTo(-2.6, 4.0)
    body.cubicTo(-3.4, 1.0, -3.6, -6.0, 0.0, -9.0)
    p.drawPath(body)
    for sgn in (-1, 1):                                                # fins
        p.drawPolygon(QPolygonF([QPointF(sgn * 2.4, -0.6), QPointF(sgn * 5.4, 3.4),
                                 QPointF(sgn * 5.4, 5.2), QPointF(sgn * 2.4, 3.6)]))
    flame = QColor(c)
    flame.setAlphaF(0.65)
    p.setBrush(flame)
    fl = QPainterPath()
    fl.moveTo(-1.8, 5.0)
    fl.quadTo(0.0, 11.0, 1.8, 5.0)
    fl.closeSubpath()
    p.drawPath(fl)
    p.setBrush(QColor(PANEL if PANEL else "#202020"))                  # window
    p.drawEllipse(QPointF(0.0, -3.4), 1.3, 1.3)
    p.end()
    return QIcon(px)


SPEED_ICONS = {"slow": turtle_icon, "fast": rabbit_icon, "turbo": rocket_icon}


def folder_path(r: QRectF) -> QPainterPath:
    """A folder silhouette filling ``r``: a tab at the top left over a rounded body."""
    w, h = r.width(), r.height()
    rad = min(w, h) * 0.08
    tab_h, tab_w = h * 0.16, w * 0.42
    path = QPainterPath()
    path.addRoundedRect(QRectF(r.left(), r.top() + tab_h, w, h - tab_h), rad, rad)
    tab = QPainterPath()
    tab.moveTo(r.left(), r.top() + tab_h + rad)
    tab.lineTo(r.left(), r.top() + rad)
    tab.quadTo(r.left(), r.top(), r.left() + rad, r.top())
    tab.lineTo(r.left() + tab_w - tab_h * 0.6, r.top())
    tab.lineTo(r.left() + tab_w + tab_h * 0.4, r.top() + tab_h + 1)
    tab.lineTo(r.left(), r.top() + tab_h + 1)
    tab.closeSubpath()
    return path.united(tab)


class CardIconButton(QPushButton):
    """A small round icon button on a movie card (trash, redo): muted, coloured on hover."""
    SIZE = 18

    def __init__(self, kind: str, tooltip: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.kind = kind
        self.setObjectName("CardIcon")
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setIconSize(QSize(self.SIZE, self.SIZE))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip(tooltip)
        self._build(kind)

    OFF_FADE = 0.55                # how far a disabled icon fades from FAINT into the card

    _MAKERS = {"trash": "trash_icon", "redo": "redo_icon", "cancel": "cancel_icon", "download": "download_icon"}

    _CACHE: dict = {}                # (icon, colour) -> QIcon: every card shares the same few icons

    @classmethod
    def _icon(cls, kind: str, color: str):
        key = (kind, color)
        icon = cls._CACHE.get(key)
        if icon is None:
            if len(cls._CACHE) > 64:               # theme switches leave old colours behind
                cls._CACHE.clear()
            icon = cls._CACHE[key] = globals()[cls._MAKERS[kind]](color)
        return icon

    def _build(self, kind: str):
        self._normal = self._icon(kind, MUTED)
        self._hot = self._icon(kind, ACCENT_HI if kind in ("redo", "download") else DANGER_TEXT)
        self._off = self._icon(kind, mix(FAINT, full_palette(CURRENT)["card"], self.OFF_FADE))   # unusable: very faint
        self.setIcon(self._normal if self.isEnabled() else self._off)

    def set_kind(self, kind: str, tooltip: str | None = None):
        """Switch the icon in place (e.g. trash <-> cancel while a job runs)."""
        if kind != self.kind:
            self.kind = kind
            self._build(kind)
        if tooltip is not None:
            self.setToolTip(tooltip)

    def enterEvent(self, e):
        if self.isEnabled():
            self.setIcon(self._hot)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.setIcon(self._normal if self.isEnabled() else self._off)
        super().leaveEvent(e)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.EnabledChange:
            self.setIcon(self._normal if self.isEnabled() else self._off)


def TrashButton(tooltip: str, parent: QWidget | None = None) -> CardIconButton:
    return CardIconButton("trash", tooltip, parent)


def DownloadButton(tooltip: str, parent: QWidget | None = None) -> CardIconButton:
    return CardIconButton("download", tooltip, parent)


def RedoButton(tooltip: str, parent: QWidget | None = None) -> CardIconButton:
    return CardIconButton("redo", tooltip, parent)


def copy_icon(color: str = MUTED, scale: int = 2):
    """Two overlapping rounded sheets: the usual "copy" symbol (drawn, so no icon files are needed).
    Drawn at ``scale``x so it stays sharp when shown large or on high-DPI screens."""
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(30 * scale, 30 * scale)
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(scale)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 2.6)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(4, 9, 14, 16), 3, 3)
    p.setBrush(QColor(CARD))
    p.drawRoundedRect(QRectF(11, 4, 14, 16), 3, 3)
    p.end()
    return QIcon(px)



def menu_icon(color: str = MUTED, scale: int = 2, expanded: bool | None = None):
    """Three rounded bars (a "hamburger"): show / hide a side panel. With ``expanded`` set, a small
    separate chevron sits to the upper left of the bars (within their height): pointing right while the panel is open
    (click to tuck it away to the right), left while it's hidden."""
    from PySide6.QtGui import QIcon, QPixmap
    w = 30 if expanded is not None else 20
    px = QPixmap(w * scale, 20 * scale)
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(scale)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(color), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    x0 = w - 17
    for y in (5, 10, 15):
        p.drawLine(QPointF(x0 + 0.5, y), QPointF(x0 + 13.5, y))
    if expanded is not None:              # the chevron: its own little mark, well apart from the bars
        p.setPen(QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if expanded:
            pts = [QPointF(5.0, 4.8), QPointF(7.6, 7.4), QPointF(5.0, 10.0)]    # >
        else:
            pts = [QPointF(7.6, 4.8), QPointF(5.0, 7.4), QPointF(7.6, 10.0)]    # <
        p.drawPolyline(QPolygonF(pts))
    p.end()
    return QIcon(px)


def plug_pixmap(color: str, size: int = 16, scale: int = 2):
    """A small power plug (two prongs up, the cord trailing down): "linked" — this card and one in the
    other list are the same movie."""
    from PySide6.QtGui import QPixmap
    px = QPixmap(size * scale, size * scale)
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(scale)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    k = size / 16
    c = QColor(color)
    pen = QPen(c, 1.6 * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.drawLine(QPointF(6 * k, 1.5 * k), QPointF(6 * k, 4.5 * k))          # prongs
    p.drawLine(QPointF(10 * k, 1.5 * k), QPointF(10 * k, 4.5 * k))
    p.setBrush(c)
    p.setPen(Qt.PenStyle.NoPen)
    body = QPainterPath()
    body.moveTo(3.5 * k, 4.5 * k)                                          # the head, tapering to the cord
    body.lineTo(12.5 * k, 4.5 * k)
    body.lineTo(12.5 * k, 7.5 * k)
    body.quadTo(12.5 * k, 10.5 * k, 9.5 * k, 10.8 * k)
    body.lineTo(6.5 * k, 10.8 * k)
    body.quadTo(3.5 * k, 10.5 * k, 3.5 * k, 7.5 * k)
    body.closeSubpath()
    p.drawPath(body)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(pen)
    cord = QPainterPath(QPointF(8 * k, 10.8 * k))
    cord.cubicTo(QPointF(8 * k, 13.5 * k), QPointF(11 * k, 12.5 * k), QPointF(11.5 * k, 14.8 * k))
    p.drawPath(cord)
    p.end()
    return px


def key_icon(color: str = TEXT, scale: int = 2):
    """A key: ring on the left, shaft with two teeth to the right."""
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(22 * scale, 22 * scale)
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(scale)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(color), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawEllipse(QPointF(7, 11), 4.2, 4.2)
    p.drawLine(QPointF(11.2, 11), QPointF(19.5, 11))
    p.drawLine(QPointF(16.5, 11), QPointF(16.5, 14.5))
    p.drawLine(QPointF(19.5, 11), QPointF(19.5, 14))
    p.end()
    return QIcon(px)


def package_icon(color: str = TEXT, scale: int = 2):
    """A box with a down arrow: install / download."""
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(22 * scale, 22 * scale)
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(scale)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(color), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawPolyline(QPolygonF([QPointF(4, 12), QPointF(4, 18.5), QPointF(18, 18.5), QPointF(18, 12)]))
    p.drawLine(QPointF(11, 3.5), QPointF(11, 13))
    p.drawPolyline(QPolygonF([QPointF(7, 9.5), QPointF(11, 13.5), QPointF(15, 9.5)]))
    p.end()
    return QIcon(px)


QT_ICON_TEXT_GAP = 4      # QPushButton puts this many px between its icon and its text


def balance_icon(btn: QPushButton, pad: int = 10):
    """Even out a text button's icon: trim the transparent space around the icon's drawing, then
    leave the same room on each side of it, ``pad`` px from the button's left edge and to the
    text (the icons are drawn with room around them, which put them far from the edge and right
    against the text)."""
    import math
    from PySide6.QtGui import QIcon, QPixmap
    icon, size = btn.icon(), btn.iconSize()
    if icon.isNull() or not btn.text():
        return
    dpr = max(2.0, btn.devicePixelRatioF() or 1.0)       # sharp on high-DPI screens too
    pm = icon.pixmap(size, dpr)
    img = pm.toImage()
    cols = [x for x in range(img.width()) if any(img.pixelColor(x, y).alpha() > 24 for y in range(img.height()))]
    if not cols:
        return
    left, right = cols[0], cols[-1]
    ink = pm.copy(left, 0, right - left + 1, img.height())
    extra = max(0, pad - QT_ICON_TEXT_GAP)               # Qt adds its own gap before the text
    w = math.ceil(ink.width() / dpr + extra)
    out = QPixmap(math.ceil(w * dpr), img.height())
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    ink.setDevicePixelRatio(dpr)
    p = QPainter(out)
    p.drawPixmap(QPointF(0, 0), ink)
    p.end()
    btn.setIcon(QIcon(out))
    btn.setIconSize(QSize(w, size.height()))
    border = 1
    btn.setStyleSheet(btn.styleSheet() + f" QPushButton {{ padding-left: {max(0, pad - border)}px; }}")


def gear_icon(color: str = TEXT, scale: int = 2):
    """A gear: a ring with eight teeth and a hole in the middle (Settings)."""
    import math
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(22 * scale, 22 * scale)
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(scale)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = QPointF(11, 11)
    p.setPen(QPen(QColor(color), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
    for i in range(8):
        a = i * math.pi / 4
        p.drawLine(QPointF(11 + 5.6 * math.cos(a), 11 + 5.6 * math.sin(a)),
                   QPointF(11 + 8.6 * math.cos(a), 11 + 8.6 * math.sin(a)))
    p.setPen(QPen(QColor(color), 2.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(c, 5.6, 5.6)
    p.drawEllipse(c, 2.1, 2.1)
    p.end()
    return QIcon(px)


def stop_icon(color: str | None = None, scale: int = 2):
    """A stop sign: an octagon with a bar across it."""
    color = color or DANGER_TEXT
    import math
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(22 * scale, 22 * scale)
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(scale)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = 8.6
    pts = [QPointF(11 + r * math.cos(math.radians(22.5 + 45 * i)), 11 + r * math.sin(math.radians(22.5 + 45 * i)))
           for i in range(8)]
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPolygon(QPolygonF(pts))
    p.setBrush(QColor(BG))                       # the white bar of a stop sign, here cut out
    p.drawRoundedRect(QRectF(6.2, 9.9, 9.6, 2.2), 1.0, 1.0)
    p.end()
    return QIcon(px)


def pause_icon(color: str = TEXT, scale: int = 2):
    """Two upright bars."""
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(22 * scale, 22 * scale)
    px.fill(Qt.GlobalColor.transparent)
    px.setDevicePixelRatio(scale)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(5.5, 4.5, 4.0, 13.0), 1.0, 1.0)
    p.drawRoundedRect(QRectF(12.5, 4.5, 4.0, 13.0), 1.0, 1.0)
    p.end()
    return QIcon(px)


class PauseButton(QPushButton):
    """Pause / resume a queue. While paused it's process yellow with a thicker outline and reads
    "Paused" (click again to resume). ``toggled_pause(bool)`` fires with the new state."""
    toggled_pause = Signal(bool)

    def __init__(self, what: str = "the queue", parent: QWidget | None = None, key: str | None = None):
        super().__init__("Pause", parent)
        self.setObjectName("Pause")
        self._what = what
        self.key = key or {"encoding": "encode", "uploading": "upload"}.get(what)   # see set_queue_paused
        self._hover = False
        self.paused = False
        self.setMinimumHeight(34)
        self.setIconSize(QSize(15, 15))
        self.clicked.connect(lambda: self.set_paused(not self.paused, emit=True))
        self._restyle()

    def set_paused(self, on: bool, emit: bool = False):
        on = bool(on)
        changed = on != self.paused
        self.paused = on
        self._restyle()
        if self.key:
            set_queue_paused(self.key, on)
        if changed and emit:
            self.toggled_pause.emit(on)

    def _restyle(self):
        fg = PILLS["running"][0] if self.paused else TEXT
        self.setText("Paused" if self.paused else "Pause")
        # paused + hovered: a play sign (clicking resumes)
        self.setIcon(play_icon(fg, 44) if self.paused and self._hover else pause_icon(fg))
        self.setToolTip(f"Paused: click to resume {self._what}" if self.paused else
                        f"Pause {self._what} (click again to resume)")
        if self.property("paused") != self.paused:
            self.setProperty("paused", self.paused)
            self.style().unpolish(self)
            self.style().polish(self)

    def enterEvent(self, e):
        self._hover = True
        if self.paused:
            self._restyle()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        if self.paused:
            self._restyle()
        super().leaveEvent(e)


class StatusDot(QWidget):
    """The app's overall status, top right: a glowing dot. green = everything is set up, yellow =
    something optional is missing (an account or a package), red = Bunny.net can't connect (it pulses
    harder). ``clicked``: the window toggles its help bubble."""
    clicked = Signal()
    COLORS = {"green": "#5fd17a", "yellow": "#f2c14e", "red": "#f0565a", "unknown": "#8a93a0"}

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedSize(30, 30)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)       # it's clickable
        self.state = "unknown"
        self._phase = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._tick)
        self.set_state("unknown")

    def set_state(self, state: str, tip: str = ""):
        self.state = state if state in self.COLORS else "unknown"
        self.setToolTip(tip)
        speed = {"red": 1100, "yellow": 2600}.get(self.state)
        self._anim.stop()
        if speed:
            self._anim.setDuration(speed)
            self._anim.start()
        else:
            self._phase = 0.0
        self.update()

    def _tick(self, v):
        self._phase = float(v)
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _e):
        import math
        from PySide6.QtGui import QRadialGradient
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        col = QColor(self.COLORS[self.state])
        wave = (1 - math.cos(self._phase * 2 * math.pi)) / 2          # 0 → 1 → 0
        strength = {"red": 0.55 + 0.45 * wave, "yellow": 0.45 + 0.25 * wave}.get(self.state, 0.4)
        glow_r = 6.5 + {"red": 7.5, "yellow": 5.0}.get(self.state, 4.0) * (wave if self.state != "green" else 0.6)
        g = QRadialGradient(c, glow_r + 4)
        halo = QColor(col)
        halo.setAlphaF(0.55 * strength)
        g.setColorAt(0.0, halo)
        g.setColorAt(0.45, QColor(halo.red(), halo.green(), halo.blue(), int(110 * strength)))
        g.setColorAt(1.0, QColor(halo.red(), halo.green(), halo.blue(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawEllipse(c, glow_r + 4, glow_r + 4)
        core = QRadialGradient(QPointF(c.x() - 1.2, c.y() - 1.4), 6)
        core.setColorAt(0.0, col.lighter(150))
        core.setColorAt(1.0, col)
        p.setBrush(core)
        p.drawEllipse(c, 5, 5)


class SpeechBubble(QWidget):
    """A small horizontal bubble pointing right (at the status dot): a message and a square action
    button with an icon. It fades in gently; ``show_at(anchor_widget, ...)`` places it to the anchor's
    left, its top just below ``top_widget``'s (the top bar), with a soft shadow below it. A Settings
    button (``action("settings")``) sits right of the action button. ``action``
    fires when the button is pressed."""
    action = Signal(str)
    SHADOW = 9                      # room under the bubble for its drop shadow
    DROP = 3                        # px below the top bar's top edge
    TEXT_W = 270                    # the text wraps at this width (narrower when it's shorter)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        from PySide6.QtWidgets import QGraphicsOpacityEffect, QToolButton
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._kind = ""
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 7, 20, 7 + self.SHADOW)     # right: the arrow; bottom: the shadow
        lay.setSpacing(8)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.TextFormat.RichText)
        self.text.setFixedWidth(self.TEXT_W)
        self.text.setStyleSheet(f"color: {TEXT}; background: transparent; font-size: 10pt;")
        lay.addWidget(self.text)
        self.button = QToolButton()
        self.button.setObjectName("BubbleAction")
        self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.button.setIconSize(QSize(18, 18))
        self.button.setFixedSize(84, 48)
        self.button.setStyleSheet(
            f"QToolButton#BubbleAction {{ background: {ACCENT_DIM}; color: {TEXT}; border: 1px solid {ACCENT};"
            f" border-radius: {RADIUS}px; font-weight: 600; font-size: 8.5pt; padding: 3px; }}"
            f"QToolButton#BubbleAction:hover {{ background: {ACCENT}; color: {BG}; }}")
        self.button.clicked.connect(lambda: self.action.emit(self._kind))
        lay.addWidget(self.button)
        self.settings_btn = QToolButton()            # always there: Settings → Credentials
        self.settings_btn.setObjectName("BubbleSettings")
        self.settings_btn.setText("Settings")
        self.settings_btn.setIcon(gear_icon(TEXT))
        self.settings_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.settings_btn.setIconSize(QSize(18, 18))
        self.settings_btn.setFixedSize(72, 48)
        self.settings_btn.setStyleSheet(
            f"QToolButton#BubbleSettings {{ background: {INPUT}; color: {TEXT}; border: 1px solid {BORDER_HI};"
            f" border-radius: {RADIUS}px; font-weight: 600; font-size: 8.5pt; padding: 3px; }}"
            f"QToolButton#BubbleSettings:hover {{ background: {INPUT_HI}; }}")
        self.settings_btn.clicked.connect(lambda: self.action.emit("settings"))
        lay.addWidget(self.settings_btn)
        self._fx = QGraphicsOpacityEffect(self)
        self._fx.setOpacity(0.0)
        self.setGraphicsEffect(self._fx)
        self._fade = QVariantAnimation(self)
        self._fade.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._fade.valueChanged.connect(lambda v: self._fx.setOpacity(float(v)))
        self._fade.finished.connect(lambda: self.hide() if self._fx.opacity() < 0.05 else None)
        self._anchor = None
        self.top_widget = None          # its top lines up with this widget's top (set by the window)
        self._leaving = False
        self.hide()

    def showing(self) -> bool:
        """Shown (or fading in), not on its way out."""
        return self.isVisible() and not self._leaving

    TONES = {"warn": "#f2c14e", "ok": "#5fd17a"}     # the bubble's tint: something to do / all good
    TINT_SAT = {"warn": 0.30, "ok": 0.30}

    @classmethod
    def _toned(cls, base: str, tone: str) -> QColor:
        """``base`` (a surface colour) leaning towards the tone's hue, at the same lightness."""
        b = QColor(base)
        h = QColor(cls.TONES.get(tone, cls.TONES["warn"]))
        sat = max(b.hslSaturationF(), cls.TINT_SAT.get(tone, 0.3))
        return QColor.fromHslF(h.hslHueF(), sat, b.lightnessF())

    def show_at(self, anchor: QWidget, html: str, kind: str, label: str, icon, tone: str = "warn",
                settings: bool = True):
        """``tone``: "warn" (yellowish, something to do) or "ok" (greenish, all set). ``settings``:
        show the Settings button."""
        self._anchor, self._kind = anchor, kind
        self._tone = tone
        self.settings_btn.setVisible(settings)
        self.text.setText(html)
        from PySide6.QtGui import QTextDocument
        import math
        doc = QTextDocument()                       # as wide as the text needs, up to TEXT_W
        doc.setDefaultFont(self.text.font())
        doc.setHtml(html)
        self.text.setFixedWidth(min(self.TEXT_W, math.ceil(doc.idealWidth()) + 4))
        self.button.setText(label)
        self.button.setIcon(icon)
        self.button.setVisible(bool(label))      # a plain note (e.g. "Key imported") has no button
        self.adjustSize()
        self.reposition()
        self.raise_()
        if not self.isVisible() or self._fx.opacity() < 0.99:
            self._leaving = False
            self.show()
            self._fade.stop()
            self._fade.setDuration(650)
            self._fade.setStartValue(self._fx.opacity())
            self._fade.setEndValue(1.0)
            self._fade.start()

    def reposition(self):
        a = self._anchor
        if a is None or self.parentWidget() is None:
            return
        tip = a.mapTo(self.parentWidget(), QPoint(0, a.height() // 2))
        x = max(8, tip.x() - self.width() + 4)
        t = self.top_widget
        if t is not None:                                    # just below the top bar's top edge
            y = t.mapTo(self.parentWidget(), QPoint(0, 0)).y() + self.DROP
        else:
            y = max(4, tip.y() - self.height() // 2 + 18)    # hangs a little below the dot's centre
        self.move(x, y)
        self._arrow_y = tip.y() - y                          # the arrow points level with the dot
        self.update()

    def fade_out(self):
        if not self.isVisible():
            return
        self._leaving = True
        self._fade.stop()
        self._fade.setDuration(350)
        self._fade.setStartValue(self._fx.opacity())
        self._fade.setEndValue(0.0)
        self._fade.start()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 0, -12, -1 - self.SHADOW)
        rad = RADIUS + 1                             # fairly square, like the boxes around it
        # a soft shadow falling below it: stacked, fading, slightly lower and wider copies
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(self.SHADOW, 0, -1):
            sh = r.adjusted(-i * 0.25, i * 0.35, i * 0.25, i * 0.9)
            p.setBrush(QColor(0, 0, 0, round(30 * (1 - i / (self.SHADOW + 1)) ** 2)))
            p.drawRoundedRect(sh, rad + i * 0.5, rad + i * 0.5)
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        # the arrow, pointing right at the dot (level with it)
        ay = min(r.bottom() - 14, max(r.top() + 14, getattr(self, "_arrow_y", self.height() / 2 - 18)))
        arrow = QPainterPath()
        arrow.moveTo(r.right() - 1, ay - 8)
        arrow.lineTo(r.right() + 10, ay)
        arrow.lineTo(r.right() - 1, ay + 8)
        arrow.closeSubpath()
        path = path.united(arrow)
        tone = getattr(self, "_tone", "warn")
        p.setPen(QPen(self._toned(BORDER_HI, tone), 1.2))
        p.setBrush(self._toned(PANEL_HI, tone))
        p.drawPath(path)


class TabBadge(QWidget):
    """Notification circle next to a top-bar tab.

    busy  : a throbber spins around a small circle that fills like a pie with the queue's overall
            progress, with the number of files still to process in the middle.
    done  : the circle grows to fill the throbber's space and turns green with a checkmark.
    error : the same size, red with an exclamation mark (``kind="error"`` badges only show this).
    update: an accent-coloured circle with an up arrow cut out of it (``set_update()``): a new
            version is waiting (Settings → Updates).
    """

    def __init__(self, size: int = 24, kind: str = "status", parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.kind = kind
        self.state = "idle"
        self.remaining = 0
        self.progress = 0.0
        self._angle = 0
        self._grow = 0.0            # 0 = busy-size circle, 1 = full size (done / error)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.hide()

    # -- state ---------------------------------------------------------------------------------
    def set_busy(self, remaining: int, progress: float):
        self.remaining, self.progress = max(0, remaining), max(0.0, min(1.0, progress))
        if self.state != "busy":
            self.state, self._grow = "busy", 0.0
            self.setToolTip("")
        self._run()
        self.update()

    def set_done(self, tip: str = ""):
        self.state = "error" if self.kind == "error" else "done"
        self.progress = 1.0
        self._grow = 0.0
        self.setToolTip(tip)
        self._run()

    def set_update(self, tip: str = ""):
        self.state = "update"
        self._timer.stop()
        self.setToolTip(tip)
        self.show()
        self.update()

    def clear(self):
        self.state = "idle"
        self._timer.stop()
        self.hide()

    def finished(self) -> bool:
        return self.state in ("done", "error")

    def _run(self):
        self.show()
        if not self._timer.isActive():
            self._timer.start()

    pause_key = None          # its queue paused: the throbber stops and shows a pause sign

    def _tick(self):
        if self.state == "busy":
            if queue_paused(self.pause_key):
                return
            self._angle = (self._angle + 7) % 360
        elif self._grow < 1.0:
            self._grow = min(1.0, self._grow + 0.07)
        else:
            self._timer.stop()
        self.update()

    # -- painting ------------------------------------------------------------------------------
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = float(self.width())
        c = QPointF(s / 2, s / 2)
        outer = s / 2 - 0.5
        ring = max(1.5, s / 13)
        inner = outer - ring - 1.0           # the busy circle, inside the throbber
        if self.state == "busy":
            # throbber around the circle
            track = QColor(RUNNING)
            track.setAlpha(45)
            rr = outer - ring / 2
            rect = QRectF(c.x() - rr, c.y() - rr, rr * 2, rr * 2)
            p.setPen(QPen(track, ring))
            p.drawEllipse(rect)
            paused = queue_paused(self.pause_key)
            if not paused:
                p.setPen(QPen(QColor(RUNNING_HI), ring, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(rect, int((90 - self._angle) * 16), int(-100 * 16))
            # the circle, filling clockwise from 12 o'clock with the overall progress
            ir = QRectF(c.x() - inner, c.y() - inner, inner * 2, inner * 2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(BADGE_TODO))      # still to do: muted accent, light enough for the cut-out number
            p.drawEllipse(ir)
            if self.progress > 0:
                p.setBrush(QColor(RUNNING_HI))
                p.drawPie(ir, 90 * 16, int(-self.progress * 360 * 16))
            if paused:                           # paused: a pause sign where the number was
                k = inner * 0.62
                paint_pause_bars(p, QRectF(c.x() - k, c.y() - k, 2 * k, 2 * k), PANEL)
                return
            # the number of files left (none drawn for a plain "working…" throbber, remaining = 0)
            if self.remaining <= 0:
                return
            f = QFont(self.font())
            f.setWeight(QFont.Weight.Black)
            f.setPixelSize(max(9, round(inner * (1.55 if self.remaining < 10 else 1.1))))
            p.setFont(f)
            # Centre the digits by their drawn shape, not the font's line box (which puts them low,
            # by a different amount in every font).
            txt = str(self.remaining)
            tight = QFontMetricsF(f).tightBoundingRect(txt)
            x = c.x() - tight.width() / 2 - tight.left()
            y = c.y() - tight.height() / 2 - tight.top()
            p.setPen(QColor(PANEL))              # "negative space": the number in the bar's dark colour
            p.drawText(QPointF(x, y), txt)
            return
        if self.state == "update":
            r = outer - 0.5
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ACCENT))
            p.drawEllipse(c, r, r)
            w = max(1.8, s / 9)
            p.setPen(QPen(QColor(BG), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            top, bot, arm = c.y() - s * 0.24, c.y() + s * 0.24, s * 0.2
            p.drawLine(QPointF(c.x(), top + w * 0.3), QPointF(c.x(), bot))
            p.drawPolyline(QPolygonF([QPointF(c.x() - arm, top + arm), QPointF(c.x(), top),
                                      QPointF(c.x() + arm, top + arm)]))
            return
        if self.state not in ("done", "error"):
            return
        t = 1 - (1 - self._grow) ** 3        # ease out
        err = self.state == "error"
        r = (inner + (outer - inner) * t) if not err else outer * (0.35 + 0.65 * t)
        col = QColor(RED if err else GREEN)
        if not err:                          # caramel -> green while growing
            a, b = QColor(RUNNING), QColor(GREEN)
            col = QColor(int(a.red() + (b.red() - a.red()) * t), int(a.green() + (b.green() - a.green()) * t),
                         int(a.blue() + (b.blue() - a.blue()) * t))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawEllipse(c, r, r)
        ink = QColor(BG)
        ink.setAlphaF(min(1.0, t * 1.4))
        w = max(1.8, s / 10)
        p.setPen(QPen(ink, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        k = r / outer
        if err:
            p.drawLine(QPointF(c.x(), c.y() - s * 0.22 * k), QPointF(c.x(), c.y() + s * 0.05 * k))
            p.setBrush(ink)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(c.x(), c.y() + s * 0.2 * k), w * 0.6, w * 0.6)
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(QPolygonF([QPointF(c.x() - s * 0.2 * k, c.y() + s * 0.01 * k),
                                      QPointF(c.x() - s * 0.06 * k, c.y() + s * 0.15 * k),
                                      QPointF(c.x() + s * 0.21 * k, c.y() - s * 0.14 * k)]))


class NavButton(QPushButton):
    """A top-bar tab button that can hold TabBadges inside it, at its right edge."""

    GAP = 4

    def __init__(self, text: str, object_name: str = "Nav", pad: int = 16):
        super().__init__(text)
        self.setObjectName(object_name)
        self.setCheckable(True)
        self._badges: list[TabBadge] = []
        self._base_pad = self._pad = pad

    def add_badge(self, badge: "TabBadge"):
        badge.setParent(self)
        badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   # clicks go to the tab
        badge.installEventFilter(self)
        self._badges.append(badge)
        self._relayout()

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            QTimer.singleShot(0, self._relayout)
        return False

    def _relayout(self):
        shown = [b for b in self._badges if not b.isHidden()]
        need = (sum(b.width() for b in shown) + self.GAP * (len(shown) - 1) + 8) if shown else 0
        pad = self._base_pad + max(0, need - 4)
        if pad != self._pad:
            self._pad = pad
            self.setStyleSheet(f"QPushButton#{self.objectName()} {{ padding-right: {pad}px; }}")
            self.updateGeometry()
        self._place()

    def _place(self):
        x = self.width() - 9
        for b in reversed([b for b in self._badges if not b.isHidden()]):
            x -= b.width()
            b.move(x, (self.height() - b.height()) // 2)
            x -= self.GAP

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place()


class TitleLabel(QWidget):
    """The app's name in the top bar: Limelight (SIL Open Font License, bundled in assets/fonts) in
    frosted bronze leaning silver, the same in every colour scheme, over a subtle drop shadow."""

    FAMILY = None                  # the bundled font's family, once loaded ("" = not available)
    FONT_FILE = "Limelight-Regular.ttf"
    POINT_SIZE = 16.0
    TRACKING = 0.4                 # extra letter spacing in points
    # frosted bronze, top -> bottom: pale highlight, a darker band, a bright "horizon" reflection just
    # below the middle, deep bronze, and a little reflected light at the bottom edge
    GOLD = ((0.00, "#c3a880"), (0.20, "#b69a7b"), (0.40, "#a7896f"), (0.48, "#a48468"), (0.53, "#c1a47a"),
            (0.62, "#ad9479"), (0.83, "#a38168"), (1.00, "#a58e7a"))
    SHADOW = ((1.4, 120), (2.4, 45))    # (offset in px, alpha): a crisp near shadow and a soft far one

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._text = text
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(text)

    @classmethod
    def family(cls) -> str:
        if cls.FAMILY is None:
            cls.FAMILY = ""
            try:
                from PySide6.QtGui import QFontDatabase
                from .icon import assets_dir
                fid = QFontDatabase.addApplicationFont(str(assets_dir() / "fonts" / cls.FONT_FILE))
                fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
                cls.FAMILY = fams[0] if fams else ""
            except Exception:
                cls.FAMILY = ""
        return cls.FAMILY

    def _font(self) -> QFont:
        fam = self.family()
        f = QFont(fam) if fam else QFont(self.font())
        if not fam:                            # the font couldn't be loaded: the UI font, bold
            f.setWeight(QFont.Weight.Bold)
        f.setPointSizeF(self.POINT_SIZE)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, self.TRACKING * self.logicalDpiY() / 72.0)
        return f

    def _path(self) -> QPainterPath:
        path = QPainterPath()
        path.addText(QPointF(0, 0), self._font(), self._text)
        return path

    def sizeHint(self) -> QSize:
        r = self._path().boundingRect()
        pad = max(o for o, _a in self.SHADOW) + 2
        return QSize(int(r.width() + pad * 2) + 1, int(QFontMetricsF(self._font()).height() + pad * 2))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, _e):
        path = self._path()
        r = path.boundingRect()
        path.translate(1 - r.left(), (self.height() - r.height()) / 2 - r.top() - 1)
        r = path.boundingRect()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        for off, alpha in reversed(self.SHADOW):         # soft far shadow first, then the near one
            p.setBrush(QColor(0, 0, 0, alpha))
            p.drawPath(path.translated(off * 0.35, off))
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        for at, c in self.GOLD:
            g.setColorAt(at, QColor(c))
        p.setBrush(g)
        p.drawPath(path)
        # frost: a faint pale sheen over the upper half
        sheen = QLinearGradient(0, r.top(), 0, r.top() + r.height() * 0.55)
        sheen.setColorAt(0.0, QColor(255, 255, 255, 46))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(sheen)
        p.drawPath(path)


class BottomFade(QWidget):
    """A soft gradient over the bottom edge of a scroll area, so content fades out instead of being
    cut off; hidden when scrolled to the bottom (or when nothing scrolls). ``strength`` (0..1) is how
    opaque it gets at the very edge; ``suppress(ms)`` hides it for a while (e.g. while a card that was
    just scrolled into view is highlighted)."""

    def __init__(self, scroll, color: str = BG, height: int = 30, strength: float = 1.0, top: bool = False):
        vp = scroll.viewport()
        super().__init__(vp)
        self._scroll, self._color, self._strength, self._top = scroll, QColor(color), strength, top
        self._suppressed = False
        self._suppress_timer = QTimer(self)
        self._suppress_timer.setSingleShot(True)
        self._suppress_timer.timeout.connect(self._unsuppress)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedHeight(height)
        vp.installEventFilter(self)
        sb = scroll.verticalScrollBar()
        sb.valueChanged.connect(self._sync)
        sb.rangeChanged.connect(self._sync)
        self._sync()

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._sync()
        return False

    def _sync(self, *_):
        vp = self._scroll.viewport()
        self.setGeometry(0, 0 if self._top else vp.height() - self.height(), vp.width(), self.height())
        sb = self._scroll.verticalScrollBar()
        more = sb.value() > sb.minimum() if self._top else sb.value() < sb.maximum()   # content beyond this edge
        self.setVisible(not self._suppressed and sb.maximum() > sb.minimum() and more)
        self.raise_()

    def suppress(self, ms: int):
        self._suppressed = True
        self._suppress_timer.start(ms)
        self._sync()

    def _unsuppress(self):
        self._suppressed = False
        self._sync()

    def paintEvent(self, _e):
        p = QPainter(self)
        g = QLinearGradient(0, 0, 0, self.height())
        clear = QColor(self._color)
        clear.setAlpha(0)
        edge = QColor(self._color)
        edge.setAlphaF(self._strength)
        g.setColorAt(0.0, edge if self._top else clear)
        g.setColorAt(1.0, clear if self._top else edge)
        p.fillRect(self.rect(), g)


# ---------------------------------------------------------------- "idle" dimming
# How far an out-of-focus area fades: 0 = unchanged, 1 = fully grey / fully transparent.
DIM_DESATURATE = 0.35
DIM_FADE = 0.45          # 0.45 = drawn at 55% opacity, which also darkens it into the background


class DimEffect(QGraphicsEffect):
    """Renders a widget desaturated and faded as a whole, by ``amount`` (0..1) of the DIM_ values.
    No colours anywhere need changing: remove the effect and everything looks exactly as before."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.amount = 0.0

    def set_amount(self, a: float):
        self.amount = max(0.0, min(1.0, a))
        self.update()

    def draw(self, painter):
        if self.amount <= 0.001:
            self.drawSource(painter)
            return
        logical = Qt.CoordinateSystem.LogicalCoordinates
        pm = self.sourcePixmap(logical)
        if pm.isNull():
            return
        off = self.sourceBoundingRect(logical).topLeft()
        img = pm.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        grey = img.convertToFormat(QImage.Format.Format_Grayscale8)
        p = QPainter(img)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)   # keep transparency
        p.setOpacity(DIM_DESATURATE * self.amount)
        p.drawImage(0, 0, grey)
        p.end()
        painter.save()
        painter.setOpacity(painter.opacity() * (1 - DIM_FADE * self.amount))
        painter.drawImage(off, img)
        painter.restore()


class FocusDim(QObject):
    """Dims ``area`` (desaturated + faded) while it's out of focus: the mouse isn't over it, no
    field in it has the keyboard, and no popup opened from it is showing. Normal again on focus.

    Applying it is one line (``FocusDim(widget)``); ``remove()`` takes it off again."""

    def __init__(self, area: QWidget, ms: int = 220, painted: QWidget | None = None):
        """``painted`` is what gets dimmed (default: ``area``), e.g. a scroll area's viewport, so
        its scroll bar stays crisp while hovering anywhere on ``area`` counts as focus."""
        super().__init__(area)
        self.area = area
        self.painted = painted or area
        self.effect = DimEffect(self.painted)
        self.painted.setGraphicsEffect(self.effect)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(ms)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda v: self.effect.set_amount(float(v)))
        self._poll = QTimer(self)                 # only runs while a popup from the area is open
        self._poll.setInterval(150)
        self._poll.timeout.connect(self.check)
        area.installEventFilter(self)
        self._removed = False
        QApplication.instance().focusChanged.connect(self._focus_changed)
        self._target = None
        self._hold_until = 0.0
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self.check)
        QTimer.singleShot(0, self.check)

    def hold(self, ms: int = 3000):
        """Show the area in focus for ``ms`` (e.g. while drawing attention to something in it), then
        fade back out unless it's in focus by then for another reason."""
        import time
        self._hold_until = max(self._hold_until, time.monotonic() + ms / 1000)
        self._hold_timer.start(ms + 20)
        self.check()

    def remove(self):
        self._removed = True
        self._anim.stop()
        self._poll.stop()
        self._hold_timer.stop()
        try:
            QApplication.instance().focusChanged.disconnect(self._focus_changed)
        except (RuntimeError, TypeError):
            pass
        self.area.removeEventFilter(self)
        self.painted.setGraphicsEffect(None)      # deletes the effect

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            QTimer.singleShot(0, self.check)
        return False

    def in_focus(self) -> bool:
        import time
        a = self.area
        if time.monotonic() < self._hold_until:
            return True
        if a.underMouse():
            return True
        fw = QApplication.focusWidget()
        if fw is not None and a.isAncestorOf(fw) and fw.focusPolicy() & Qt.FocusPolicy.TabFocus:
            return True
        if QApplication.activePopupWidget() is not None:
            # A pill editor or menu is open (they belong to the main window, so where they came from
            # can't be told): keep the current state until it closes. One opened by clicking in the
            # area therefore keeps the area bright while the mouse is over the popup.
            self._poll.start()
            return self._target == 0.0
        self._poll.stop()
        return False

    def _focus_changed(self, *_):
        QTimer.singleShot(0, self.check)

    def check(self):
        if self._removed:
            return
        target = 0.0 if self.in_focus() else 1.0
        if target == self._target:
            return
        self._target = target
        self._anim.stop()
        self._anim.setStartValue(self.effect.amount)
        self._anim.setEndValue(target)
        self._anim.start()


# ---------------------------------------------------------------- secret fields
class _SecretGuard(QObject):
    """Blocks copy / cut / drag out of a password field (belt and braces: Qt already disables
    copy in password mode, but shortcuts and drags are refused here too)."""

    def eventFilter(self, obj, ev):
        from PySide6.QtGui import QKeySequence
        if ev.type() in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
            if ev.matches(QKeySequence.StandardKey.Copy) or ev.matches(QKeySequence.StandardKey.Cut):
                ev.accept()
                return True
        if ev.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop) and \
                getattr(ev, "source", lambda: None)() is obj:
            return True
        return False


def secure_field(edit: QLineEdit) -> QLineEdit:
    """A field for a password or API key: always shown as dots (never revealed while editing), no
    copy, cut or drag out of it, and no right-click menu. Typing and pasting *in* still work."""
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    edit.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
    edit.setDragEnabled(False)
    edit.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)   # no IME candidate window
    guard = _SecretGuard(edit)
    edit.installEventFilter(guard)
    edit._secret_guard = guard
    return edit


# ---------------------------------------------------------------- queue: icons, line, reorderable list
def play_icon(color: str | None = None, size: int = 30):
    """A play triangle."""
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(size, size)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(color or TEXT), size / 14, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.setBrush(QColor(color or TEXT))
    s = size / 30
    p.drawPolygon(QPolygonF([QPointF(9 * s, 6 * s), QPointF(24 * s, 15 * s), QPointF(9 * s, 24 * s)]))
    p.end()
    return QIcon(px)


def paint_queue_glyph(p: QPainter, rect: QRectF, color: str, mark: str = "play"):
    """Three menu lines with a small mark in the top-left corner: a play arrow ("play") or a
    checkmark ("check")."""
    c = QColor(color)
    w, h = rect.width(), rect.height()
    x0, y0 = rect.left(), rect.top()
    pen = QPen(c, max(1.4, w / 12), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for i, (lx, y) in enumerate(((0.52, 0.22), (0.12, 0.52), (0.12, 0.80))):
        p.drawLine(QPointF(x0 + w * lx, y0 + h * y), QPointF(x0 + w * 0.92, y0 + h * y))
    if mark == "none":
        return
    if mark == "check":
        p.drawPolyline(QPolygonF([QPointF(x0 + w * 0.06, y0 + h * 0.22), QPointF(x0 + w * 0.18, y0 + h * 0.34),
                                  QPointF(x0 + w * 0.40, y0 + h * 0.08)]))
    else:
        p.setBrush(c)
        p.drawPolygon(QPolygonF([QPointF(x0 + w * 0.10, y0 + h * 0.06), QPointF(x0 + w * 0.36, y0 + h * 0.22),
                                 QPointF(x0 + w * 0.10, y0 + h * 0.38)]))


def queue_icon(color: str | None = None, mark: str = "play", size: int = 30):
    from PySide6.QtGui import QIcon, QPixmap
    px = QPixmap(size, size)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint_queue_glyph(p, QRectF(size * 0.12, size * 0.16, size * 0.76, size * 0.68), color or TEXT, mark)
    p.end()
    return QIcon(px)


def go_icons(btn, make, soft: bool, size: int = 30):
    """Give an Encode / Upload button its icon in the button's green, with a dimmed disabled copy."""
    from PySide6.QtGui import QIcon
    on, off = (GO["soft_text"], GO["soft_dim_text"]) if soft else (GO["text"], GO["dim_text"])
    icon = QIcon()
    icon.addPixmap(make(on, size=size).pixmap(size, size), QIcon.Mode.Normal)
    icon.addPixmap(make(off, size=size).pixmap(size, size), QIcon.Mode.Disabled)
    btn.setIcon(icon)


class QueueLine(QWidget):
    """The queue line in a card list: the queue runs down to it and stops. A horizontal rule with the
    queue icon in a gap in the middle. ``state``: "idle" (grey), "running" (in-progress colour, a
    small throbber spins in the icon's corner) or "done" (green, with a checkmark: the queue
    reached the line)."""
    HEIGHT = 34

    def __init__(self, what: str = "encode"):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedHeight(self.HEIGHT)
        self.what = what
        self.state = "idle"
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._tick)
        self.setCursor(Qt.CursorShape.OpenHandCursor)    # it can be dragged
        self._grow = 0.0                         # 0..1: hover growth (drawn up to GROW larger)
        from PySide6.QtCore import QVariantAnimation, QEasingCurve
        self._grow_anim = QVariantAnimation(self)
        self._grow_anim.setDuration(150)
        self._grow_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._grow_anim.valueChanged.connect(self._set_grow)
        self._tip()

    GROW = 0.10        # hovering draws the line and its icon 10 % bigger (within the same row height)

    def _set_grow(self, v):
        self._grow = float(v)
        self.update()

    def _animate_grow(self, to: float):
        self._grow_anim.stop()
        self._grow_anim.setStartValue(self._grow)
        self._grow_anim.setEndValue(to)
        self._grow_anim.start()

    def enterEvent(self, e):
        self._animate_grow(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._animate_grow(0.0)
        super().leaveEvent(e)

    def _tip(self):
        verb = {"encode": "encoded", "upload": "uploaded"}.get(self.what, "encoded and uploaded")
        self.setToolTip({"done": f"Queue finished here. Movies below the line weren't {verb}.",
                         "running": f"The queue stops here: movies above it are {verb} in order, the "
                                    f"ones below wait. Drag it, or the cards, to change that."}.get(
            self.state, f"Queue line: movies above it are {verb} when the queue starts. Drag to move it."))

    def set_state(self, state: str):
        if state != self.state:
            self.state = state
            self._tip()
            self.update()
        if state == "running" and self.isVisible():
            self._timer.start()
        elif state != "running":
            self._timer.stop()

    def showEvent(self, e):
        super().showEvent(e)
        if self.state == "running":
            self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    @property
    def pause_key(self):
        return self.what

    def _tick(self):
        if queue_paused(self.what):
            return
        self._angle = (self._angle + 9) % 360
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = {"running": RUNNING, "done": GREEN}.get(self.state, BORDER_HI)
        k = 1.0 + self.GROW * self._grow         # hover: everything drawn up to 10 % bigger
        cy = self.height() / 2
        gap = 16 * k                             # half-width of the negative space round the icon
        cx = self.width() / 2
        end = max(2.0, 10 - (cx - 10) * (k - 1))  # the line reaches a little further out too
        p.setPen(QPen(QColor(col), 2 * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(end, cy), QPointF(cx - gap, cy))
        p.drawLine(QPointF(cx + gap, cy), QPointF(self.width() - end, cy))
        size = 16 * k
        rect = QRectF(cx - size / 2, cy - size / 2 + 1, size, size * 0.86)
        mark = {"done": "check", "running": "none"}.get(self.state, "play")
        paint_queue_glyph(p, rect, col, mark)
        if self.state == "running" and queue_paused(self.what):   # paused: a pause sign in the corner
            d = size * 0.42
            r = QRectF(rect.left() - 1, rect.top() - 2, d, d)
            paint_pause_bars(p, r, col)
        elif self.state == "running":            # a little throbber in the icon's corner
            d = size * 0.42
            r = QRectF(rect.left() - 1, rect.top() - 2, d, d)
            track = QColor(col)
            track.setAlpha(70)
            p.setPen(QPen(track, 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r)
            p.setPen(QPen(QColor(col), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(r, int((90 - self._angle) * 16), int(-110 * 16))
        p.end()


LINE_KEY = "__queue_line__"


DROP_LINE = "#ececea"         # the drag-and-drop placement line: neutral off-white in every theme


class _DropLine(QWidget):
    """The drop line, on a transparent layer over the list's cards (cards are child widgets drawn
    above the list's own painting, so a line painted by the list hid under a card flush at the top)."""

    def __init__(self, lst):
        super().__init__(lst.viewport())
        self.lst = lst
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.hide()

    def paintEvent(self, _e):
        y = self.lst._drop_y()
        if y is None:
            return
        w = self.width()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = QColor(DROP_LINE)
        glow = QColor(col)
        glow.setAlphaF(0.22)
        p.setPen(QPen(glow, 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(10, y), QPointF(w - 10, y))
        p.setPen(QPen(col, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(10, y), QPointF(w - 10, y))
        p.end()


class ReorderList(QListWidget):
    """A card list whose rows (cards and the queue line) can be dragged into a new order. Rows are
    moved through the model, so each row keeps its card widget. ``reordered`` fires after a move.

    While dragging, a see-through copy of the card follows the mouse and a bright line marks where
    it will land (in the gap between two cards)."""
    reordered = Signal()
    PREVIEW_OPACITY = 0.45
    active_drag = None        # the list a card is being dragged in right now (see cancel_active_drag)
    SCROLL_ZONE = 56          # px from the top / bottom edge where dragging starts to scroll
    SCROLL_MAX = 22           # px per frame right at the edge (eases in further away)

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QAbstractItemView
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDragEnabled(True)
        self.setDropIndicatorShown(False)          # drawn by us, see paintEvent
        self.setAcceptDrops(True)
        self.setAutoScroll(False)                  # Qt's own steps in jumps: ours glides (see _scroll_tick)
        self._drop_dest = None                     # row the dragged card would land before
        self.last_moved = None                     # the row moved by the last drag
        self._drop_overlay = _DropLine(self)       # draws the line above the card widgets
        self._drag_pos = None                      # last drag position (viewport coordinates)
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(16)         # ~60 fps
        self._scroll_timer.timeout.connect(self._scroll_tick)

    # ---------------------------------------------------------------- drag preview
    def startDrag(self, actions):
        from PySide6.QtGui import QCursor, QDrag, QPixmap
        rows = sorted({self.row(i) for i in self.selectedItems()})
        if len(rows) != 1:
            return
        item = self.item(rows[0])
        idx = self.indexFromItem(item)
        mime = self.model().mimeData([idx])
        if mime is None:
            return
        rect = self.visualRect(idx)
        widget = self.itemWidget(item)
        src = widget.grab() if widget is not None else self.viewport().grab(rect)
        ghost = QPixmap(src.size())
        ghost.setDevicePixelRatio(src.devicePixelRatio())
        ghost.fill(Qt.GlobalColor.transparent)
        p = QPainter(ghost)
        p.setOpacity(self.PREVIEW_OPACITY)
        p.drawPixmap(0, 0, src)
        p.end()
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(ghost)
        hot = self.viewport().mapFromGlobal(QCursor.pos()) - rect.topLeft()
        hot.setX(max(0, min(hot.x(), rect.width() - 1)))
        hot.setY(max(0, min(hot.y(), rect.height() - 1)))
        drag.setHotSpot(hot)
        self._drag_src = rows[0]
        ReorderList.active_drag = self
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            ReorderList.active_drag = None
            self._drag_src = None
            self._stop_scroll()
            self._set_drop(None)

    @classmethod
    def cancel_active_drag(cls) -> bool:
        """A dialog is opening while a card is being dragged: drop the drag (preview, line, mouse
        grab) so the dialog gets a normal mouse. Returns True if there was one."""
        lst = cls.active_drag
        if lst is None:
            return False
        from PySide6.QtGui import QDrag
        try:
            QDrag.cancel()
        except Exception:
            pass
        try:
            lst._stop_scroll()
            lst._set_drop(None)
        except RuntimeError:
            pass
        grabber = QWidget.mouseGrabber()
        if grabber is not None:
            grabber.releaseMouse()
        cls.active_drag = None
        return True

    # ---------------------------------------------------------------- auto-scroll
    def _scroll_speed(self, y: float) -> float:
        """Pixels per frame for a drag at height ``y``: 0 outside the edge zones, easing up to
        SCROLL_MAX at the very edge (negative = up)."""
        h = self.viewport().height()
        zone = min(self.SCROLL_ZONE, h / 3)
        if y < zone:
            return -self.SCROLL_MAX * ((zone - max(0.0, y)) / zone) ** 2
        if y > h - zone:
            return self.SCROLL_MAX * ((y - (h - zone)) / zone) ** 2 if y < h else self.SCROLL_MAX
        return 0.0

    def _scroll_tick(self):
        if self._drag_pos is None:
            self._stop_scroll()
            return
        speed = self._scroll_speed(self._drag_pos.y())
        bar = self.verticalScrollBar()
        if not speed or (speed < 0 and bar.value() <= bar.minimum()) or (speed > 0 and bar.value() >= bar.maximum()):
            self._scroll_timer.stop()
            return
        self._scroll_frac = getattr(self, "_scroll_frac", 0.0) + speed
        step = int(self._scroll_frac)
        self._scroll_frac -= step
        if step:
            bar.setValue(bar.value() + step)
            self._update_drop(self._drag_pos)      # the cards moved under the mouse
            self._drop_overlay.update()

    def _stop_scroll(self):
        self._scroll_timer.stop()
        self._drag_pos = None
        self._scroll_frac = 0.0

    # ---------------------------------------------------------------- drop line
    DROP_STICK = 10       # px the pointer must pass a card's middle by before the drop gap changes

    def _dest_at(self, pos) -> int:
        """The gap (row index to insert before) nearest the pointer: everything above a card's
        middle drops before it, everything below after it, so the gaps between cards (and the empty
        space below the last one) all count. While a gap is already marked it's a little sticky, so
        the line doesn't flicker when the pointer hovers near a boundary."""
        y = pos.y()
        n = self.count()
        centres = [self.visualRect(self.model().index(r, 0)).center().y() for r in range(n)]
        dest = next((r for r, c in enumerate(centres) if y < c), n)
        cur = self._drop_dest
        if cur is not None and cur != dest and 0 <= cur <= n:
            # keep the current gap unless the pointer has clearly crossed into the next one
            lo = centres[cur - 1] - self.DROP_STICK if cur > 0 else float("-inf")
            hi = centres[cur] + self.DROP_STICK if cur < n else float("inf")
            if lo <= y <= hi:
                return cur
        return dest

    def _set_drop(self, dest):
        if dest != self._drop_dest:
            self._drop_dest = dest
            ov = self._drop_overlay
            if dest is None:
                ov.hide()
            else:
                ov.setGeometry(self.viewport().rect())
                ov.show()
                ov.raise_()                      # above the cards (they're child widgets on top)
                ov.update()

    def dragMoveEvent(self, e):
        super().dragMoveEvent(e)
        if e.source() is not self:
            self._set_drop(None)
            return
        pos = e.position().toPoint()
        self._drag_pos = pos
        self._update_drop(pos)
        if self._scroll_speed(pos.y()) and not self._scroll_timer.isActive():
            self._scroll_timer.start()
        e.setDropAction(Qt.DropAction.MoveAction)
        e.accept()

    def _update_drop(self, pos):
        dest = self._dest_at(pos)
        rows = sorted({self.row(i) for i in self.selectedItems()})
        noop = len(rows) == 1 and dest in (rows[0], rows[0] + 1)
        self._set_drop(None if noop else dest)

    def dragLeaveEvent(self, e):
        self._stop_scroll()
        self._set_drop(None)
        super().dragLeaveEvent(e)

    def _drop_y(self):
        """Where the drop line goes for the current gap (viewport y), or None."""
        dest = self._drop_dest
        if dest is None or not self.count():
            return None
        if dest < self.count():
            below = self.visualRect(self.model().index(dest, 0))
            if dest > 0:
                above = self.visualRect(self.model().index(dest - 1, 0))
                y = (above.bottom() + below.top() + 1) / 2
            else:
                y = below.top() - max(2, self.spacing() / 2)
        else:
            above = self.visualRect(self.model().index(self.count() - 1, 0))
            y = above.bottom() + 1 + max(2, self.spacing() / 2)
        return max(2.0, min(y, self.viewport().height() - 2.0))   # cards can sit flush with the edges

    def dropEvent(self, e):
        self._stop_scroll()
        dest = self._dest_at(e.position().toPoint())   # (sticky) the gap the line is showing
        self._set_drop(None)
        if e.source() is not self:
            e.ignore()
            return
        rows = sorted({self.row(i) for i in self.selectedItems()})
        if not rows:
            e.ignore()
            return
        from PySide6.QtCore import QModelIndex
        src = rows[0]
        if len(rows) == 1 and dest not in (src, src + 1):
            self.last_moved = self.item(src)          # which row was dragged (e.g. the queue line)
            self.model().moveRows(QModelIndex(), src, 1, QModelIndex(), dest)
            self.reordered.emit()
        e.setDropAction(Qt.DropAction.IgnoreAction)   # the move is done: don't let Qt remove the row
        e.accept()

    def setItemWidget(self, item, widget):
        if isinstance(widget, CardRow):
            GrabCursor.attach(widget)
        super().setItemWidget(item, widget)

    def move_row(self, src: int, dest: int):
        """Move a row programmatically (dest counts rows before the move, like moveRows)."""
        from PySide6.QtCore import QModelIndex
        if 0 <= src < self.count() and dest not in (src, src + 1):
            self.model().moveRows(QModelIndex(), src, 1, QModelIndex(), max(0, min(dest, self.count())))


class RobertBackground(QWidget):
    """The optional "Robert" backdrop (Settings → Theme): a newsprint-halftone picture of the app icon
    (assets/robert_bg.png; "Evil mode" uses the negative, robert_bg_evil.png; both made by
    tools/make_robert_background.py), drawn over the whole window
    at 5 % opacity with the Screen blend mode, tinted with the theme's accent. Screen only ever
    lightens, and black does nothing, so the dots show on every panel and card in the theme's own
    colour while every control stays readable. Mouse clicks pass straight through.

    It's 85 % of the window's height, a little right of the right-hand rule-of-thirds line, and
    sits low (its bottom edge runs just off the bottom of the window)."""
    OPACITY = 0.05
    SCALE = 0.85              # of the window's height
    X_ANCHOR = 0.72           # where its centre sits, as a share of the window's width
    Y_TOP = 0.20              # where its top sits, as a share of the window's height

    def __init__(self, host: QWidget, evil: bool = False):
        super().__init__(host)
        self.evil = evil
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._src = None              # the greyscale halftone (QImage)
        self._scaled = None           # (height, tint) -> tinted QPixmap at window height
        self._key = None
        host.installEventFilter(self)
        self.setGeometry(host.rect())
        self.raise_()

    @staticmethod
    def image_path(evil: bool = False):
        from .icon import assets_dir
        return assets_dir() / ("robert_bg_evil.png" if evil else "robert_bg.png")

    def set_evil(self, on: bool):
        if bool(on) != self.evil:
            self.evil = bool(on)
            self._src, self._key = None, None
            self.update()

    def _source(self):
        if self._src is None:
            from PySide6.QtGui import QImage
            img = QImage(str(self.image_path(self.evil)))
            self._src = img.convertToFormat(QImage.Format.Format_RGB32) if not img.isNull() else img
        return self._src

    def tint(self) -> str:
        return mix(ACCENT_HI, TEXT, 0.25)

    def _pixmap(self):
        from PySide6.QtGui import QImage, QPixmap
        src = self._source()
        h = round(self.height() * self.SCALE)
        if src.isNull() or h <= 0:
            return None
        key = (h, self.tint(), self.devicePixelRatioF())
        if key != self._key:
            dpr = key[2]
            img = src.scaledToHeight(max(1, round(h * dpr)), Qt.TransformationMode.SmoothTransformation)
            tinted = QImage(img.size(), QImage.Format.Format_RGB32)
            tinted.fill(QColor(key[1]))
            p = QPainter(tinted)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)   # tint × dots
            p.drawImage(0, 0, img)
            p.end()
            pm = QPixmap.fromImage(tinted)
            pm.setDevicePixelRatio(dpr)
            self._scaled, self._key = pm, key
        return self._scaled

    def restyle(self):
        """The theme changed: re-tint."""
        self._key = None
        self.update()

    def eventFilter(self, obj, ev):
        et = ev.type()
        if et == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        elif et == QEvent.Type.ChildAdded and ev.child() is not self:
            QTimer.singleShot(0, self._to_top)      # stay above anything added later
        return False

    def _to_top(self):
        try:
            self.raise_()
        except RuntimeError:
            pass

    def paintEvent(self, e):
        pm = self._pixmap()
        if pm is None:
            return
        w = pm.width() / pm.devicePixelRatio()
        x = round(self.width() * self.X_ANCHOR - w / 2)
        y = round(self.height() * self.Y_TOP)
        p = QPainter(self)
        p.setClipRegion(e.region())
        p.setOpacity(self.OPACITY)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
        p.drawPixmap(x, y, pm)
        p.end()
