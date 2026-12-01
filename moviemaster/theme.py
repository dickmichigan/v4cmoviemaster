"""Dark coffee theme, pill tags and a wrapping flow layout."""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPalette, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QLabel, QLayout, QSizePolicy, QWidget

# ---------------------------------------------------------------- palette
BG = "#17110e"          # espresso
PANEL = "#1e1713"
CARD = "#261d18"
CARD_HI = "#2e231d"
BORDER = "#3a2d25"
BORDER_HI = "#55423a"
TEXT = "#eee3d8"
MUTED = "#a08c7d"
FAINT = "#6f5e52"
ACCENT = "#c8925f"      # caramel
ACCENT_HI = "#dba674"
ACCENT_TEXT = "#1a120d"
SELECT = "#3b2b21"

# pill kind -> (text colour, rgb for tinted background/border)
PILLS = {
    "copy":    ("#a9d89c", (128, 196, 112)),
    "encode":  ("#eabd7a", (226, 168, 84)),
    "info":    ("#a9c4dc", (120, 160, 200)),
    "warn":    ("#f2a865", (240, 140, 60)),
    "error":   ("#f2908a", (230, 96, 90)),
    "sub":     ("#c9b1e6", (170, 130, 220)),
    "audio":   ("#93d4c8", (100, 190, 175)),
    "neutral": ("#d9c8b9", (230, 205, 180)),
    "accent":  ("#e7b88a", (200, 146, 95)),
}

RADIUS = 2  # px, for cards/buttons/inputs

QSS = f"""
* {{ outline: 0; }}
QWidget {{ background: {BG}; color: {TEXT}; font-size: 10pt; }}
QMainWindow, QDialog {{ background: {BG}; }}
QToolTip {{ background: {CARD_HI}; color: {TEXT}; border: 1px solid {BORDER_HI}; padding: 4px 6px; border-radius: {RADIUS}px; }}

QFrame#Card, QWidget#Card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; }}
QFrame#Panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; }}
QFrame#TopBar {{ background: {PANEL}; border: none; border-bottom: 1px solid {BORDER}; }}
QLabel {{ background: transparent; }}
QLabel#H1 {{ font-size: 15pt; font-weight: 600; }}
QLabel#H2 {{ font-size: 11pt; font-weight: 600; color: {TEXT}; }}
QLabel#Section {{ font-size: 8pt; font-weight: 700; color: {MUTED}; letter-spacing: 1px; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#Faint {{ color: {FAINT}; }}
QLabel#Brand {{ font-size: 12pt; font-weight: 700; color: {ACCENT_HI}; letter-spacing: 0.5px; }}

QPushButton {{ background: {CARD_HI}; border: 1px solid {BORDER_HI}; border-radius: {RADIUS}px;
              padding: 6px 14px; color: {TEXT}; }}
QPushButton:hover {{ background: #3a2c24; border-color: #6a5246; }}
QPushButton:pressed {{ background: #30241e; }}
QPushButton:disabled {{ color: {FAINT}; border-color: {BORDER}; background: {CARD}; }}
QPushButton#Primary {{ background: {ACCENT}; color: {ACCENT_TEXT}; border: 1px solid {ACCENT}; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {ACCENT_HI}; border-color: {ACCENT_HI}; }}
QPushButton#Primary:disabled {{ background: #5a4433; color: #2a1f18; border-color: #5a4433; }}
QPushButton#Danger {{ color: #f2908a; }}
QPushButton#Danger:disabled {{ color: {FAINT}; }}
QPushButton#Nav {{ background: transparent; border: 1px solid transparent; color: {MUTED};
                   padding: 5px 14px; font-weight: 600; border-radius: {RADIUS}px; }}
QPushButton#Nav:hover {{ color: {TEXT}; background: {CARD}; }}
QPushButton#Nav:checked {{ color: {ACCENT_HI}; background: {SELECT}; border-color: #5a4232; }}
QPushButton#Flat {{ background: transparent; border: 1px solid transparent; color: {MUTED}; padding: 4px 8px; }}
QPushButton#Flat:hover {{ color: {TEXT}; border-color: {BORDER_HI}; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {PANEL}; border: 1px solid {BORDER_HI}; border-radius: {RADIUS}px;
    padding: 4px 6px; selection-background-color: {ACCENT}; selection-color: {ACCENT_TEXT}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {FAINT}; border-color: {BORDER}; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    background: {CARD_HI}; border: none; width: 16px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: {RADIUS}px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: {RADIUS}px; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover,
QDoubleSpinBox::down-button:hover {{ background: #45352b; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url(@ARROW_UP@); width: 8px; height: 5px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QComboBox::down-arrow {{ image: url(@ARROW_DOWN@); width: 8px; height: 5px; }}
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled {{ image: none; }}
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled, QComboBox::down-arrow:disabled {{ image: none; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {BORDER_HI}; selection-background-color: {SELECT};
    selection-color: {TEXT}; padding: 2px; }}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {BORDER_HI}; border-radius: {RADIUS}px; background: {PANEL}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url(@CHECK@); }}

QListWidget {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; padding: 4px; }}
QListWidget::item {{ border: 1px solid transparent; border-radius: {RADIUS}px; margin: 2px 0; }}
QListWidget::item:hover {{ background: {CARD}; }}
QListWidget::item:selected {{ background: {SELECT}; border: 1px solid #6a4f3d; color: {TEXT}; }}

QProgressBar {{ background: {BORDER}; border: none; border-radius: {RADIUS}px; max-height: 4px; min-height: 4px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: {RADIUS}px; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER_HI}; border-radius: {RADIUS}px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #6a5246; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {BORDER_HI}; border-radius: {RADIUS}px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QTabWidget::pane {{ border: none; border-top: 1px solid {BORDER}; background: {PANEL}; }}
QTabBar {{ qproperty-drawBase: 0; background: transparent; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 7px 14px; border: none;
               border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: {RADIUS}px; margin-top: 14px; padding-top: 6px; background: {CARD}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {MUTED}; }}
QSplitter::handle {{ background: {BG}; }}
QMessageBox, QInputDialog {{ background: {BG}; }}
QMenu {{ background: {CARD}; border: 1px solid {BORDER_HI}; padding: 4px; border-radius: {RADIUS}px; }}
QMenu::item {{ padding: 5px 18px; border-radius: {RADIUS}px; }}
QMenu::item:selected {{ background: {SELECT}; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER_HI}; border-radius: {RADIUS}px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: {RADIUS}px; }}
QSlider::handle:horizontal {{ background: {ACCENT_HI}; width: 14px; margin: -6px 0; border-radius: 7px; }}
"""


def _arrow_images() -> tuple[str, str, str]:
    """Render the small caret images used by combo boxes and spin boxes (QSS can't draw them)."""
    folder = Path(tempfile.gettempdir()) / "v4c_movie_master_theme"
    folder.mkdir(exist_ok=True)
    paths = []
    for name, pts, size, col in (("up", [(1, 9), (8, 2), (15, 9)], (16, 10), MUTED),
                                 ("down", [(1, 1), (8, 8), (15, 1)], (16, 10), MUTED),
                                 ("check", [(5, 14), (11, 20), (23, 7)], (28, 28), ACCENT_TEXT)):
        img = QImage(size[0], size[1], QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(col), 2.2 if name != "check" else 3.4, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in pts]))
        p.end()
        path = folder / f"{name}.png"
        img.save(str(path))
        paths.append(path.as_posix())
    return paths[0], paths[1], paths[2]


def apply(app: QApplication) -> None:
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
    f = QFont("Segoe UI")
    f.setPointSizeF(9.5)
    app.setFont(f)
    up, down, check = _arrow_images()
    app.setStyleSheet(QSS.replace("@ARROW_UP@", up).replace("@ARROW_DOWN@", down).replace("@CHECK@", check))


class Pill(QLabel):
    """Small rounded tag. ``kind`` is a key of PILLS."""

    def __init__(self, text: str, kind: str = "neutral", tooltip: str = "", small: bool = False):
        super().__init__(text)
        fg, (r, g, b) = PILLS.get(kind, PILLS["neutral"])
        h = 18 if small else 22
        self.setFixedHeight(h)
        self.setStyleSheet(
            f"QLabel {{ color: {fg}; background: rgba({r},{g},{b},0.15); border: 1px solid rgba({r},{g},{b},0.38);"
            f" border-radius: {h // 2}px; padding: 0 {7 if small else 9}px; font-size: {8 if small else 9}pt;"
            f" font-weight: 600; }}")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        if tooltip:
            self.setToolTip(tooltip)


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
                w.hide()
                w.setParent(None)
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
