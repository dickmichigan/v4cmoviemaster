"""A borderless main window with a Windows 10 style title bar drawn in the app's theme colours.

``install(window)`` makes the window frameless (square corners, no outline) and gives it:

* a 32 px title bar: icon and title on the left, then minimize, maximize / restore and close
  (46 x 32 px each, the close button turning red on hover) - in the theme's panel colour, so only
  the bar stands out from the window;
* dragging the bar moves the window through the system (so Windows snapping still works), and
  double-clicking it maximizes / restores;
* invisible grips along every edge and corner that resize the window through the system, with the
  usual resize cursors (hidden while maximized).

On Windows the window also keeps its minimize / maximize styles (so clicking the taskbar button
minimizes it) and asks Windows 11 not to round its corners.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from . import theme

HEIGHT = 32
BUTTON_W = 46
GRIP = 6            # px along each edge that resize the window
CORNER = 14         # corner grips are this big
CLOSE_RED = "#e81123"


class _CaptionButton(QPushButton):
    """Minimize / maximize / restore / close, drawn as thin Windows 10 glyphs."""

    def __init__(self, kind: str, bar: "TitleBar"):
        super().__init__(bar)
        self.kind, self.bar = kind, bar
        self.setObjectName("Caption")
        self.setFixedSize(BUTTON_W, HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setToolTip({"min": "Minimize", "max": "Maximize", "close": "Close"}[kind])

    def paintEvent(self, e):
        p = QPainter(self)
        hover, down = self.underMouse(), self.isDown()
        if self.kind == "close" and (hover or down):
            bg = QColor(CLOSE_RED)
            if down:
                bg = bg.darker(115)
            p.fillRect(self.rect(), bg)
            fg = QColor("#ffffff")
        else:
            if hover or down:
                c = QColor(theme.TEXT)
                c.setAlphaF(0.16 if down else 0.10)
                p.fillRect(self.rect(), c)
            fg = QColor(theme.TEXT if self.window().isActiveWindow() else theme.MUTED)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        pen = QPen(fg, 1)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        cx, cy = self.width() // 2, self.height() // 2
        if self.kind == "min":
            p.drawLine(cx - 5, cy, cx + 5, cy)
        elif self.kind == "max":
            if self.window().isMaximized():                 # restore: two overlapping squares
                p.drawRect(cx - 5, cy - 3, 8, 8)
                p.drawLine(cx - 3, cy - 5, cx + 5, cy - 5)
                p.drawLine(cx + 5, cy - 5, cx + 5, cy + 3)
            else:
                p.drawRect(cx - 5, cy - 5, 10, 10)
        else:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.drawLine(QPointF(cx - 5, cy - 5), QPointF(cx + 5, cy + 5))
            p.drawLine(QPointF(cx + 5, cy - 5), QPointF(cx - 5, cy + 5))
        p.end()


class TitleBar(QWidget):
    def __init__(self, window: QWidget):
        super().__init__(window)
        self.win = window
        self.setFixedHeight(HEIGHT)
        self.setAutoFillBackground(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 0, 0)
        lay.setSpacing(8)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        self.icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(self.icon)
        self.title = QLabel(window.windowTitle())
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(self.title, 1)
        self.btn_min = _CaptionButton("min", self)
        self.btn_max = _CaptionButton("max", self)
        self.btn_close = _CaptionButton("close", self)
        for b in (self.btn_min, self.btn_max, self.btn_close):
            lay.addWidget(b)
        self.btn_min.clicked.connect(window.showMinimized)
        self.btn_max.clicked.connect(self.toggle_max)
        self.btn_close.clicked.connect(window.close)
        window.windowTitleChanged.connect(self.title.setText)
        window.windowIconChanged.connect(lambda _i: self._set_icon())
        self._set_icon()
        self.restyle()

    def _set_icon(self):
        ic = self.win.windowIcon()
        from PySide6.QtGui import QPixmap
        self.icon.setPixmap(ic.pixmap(QSize(16, 16)) if not ic.isNull() else QPixmap())

    def restyle(self):
        active = self.win.isActiveWindow()
        self.title.setStyleSheet(f"QLabel {{ color: {theme.TEXT if active else theme.MUTED}; "
                                 f"background: transparent; font-size: 9pt; }}")
        self.update()
        for b in (self.btn_min, self.btn_max, self.btn_close):
            b.update()

    def toggle_max(self):
        if self.win.isMaximized():
            self.win.showNormal()
        else:
            self.win.showMaximized()

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.PANEL))
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            wh = self.win.windowHandle()
            if wh is not None and wh.startSystemMove():
                e.accept()
                return
            self._drag = e.globalPosition().toPoint() - self.win.frameGeometry().topLeft()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):                       # fallback when the system can't move it
        d = getattr(self, "_drag", None)
        if d is not None and e.buttons() & Qt.MouseButton.LeftButton and not self.win.isMaximized():
            self.win.move(e.globalPosition().toPoint() - d)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.toggle_max()
        super().mouseDoubleClickEvent(e)


class _Grip(QWidget):
    """An invisible strip (or corner) that resizes the window from that side."""
    CURSORS = {
        Qt.Edge.LeftEdge: Qt.CursorShape.SizeHorCursor, Qt.Edge.RightEdge: Qt.CursorShape.SizeHorCursor,
        Qt.Edge.TopEdge: Qt.CursorShape.SizeVerCursor, Qt.Edge.BottomEdge: Qt.CursorShape.SizeVerCursor,
    }

    def __init__(self, window: QWidget, edges):
        super().__init__(window)
        self.win, self.edges = window, edges
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        if edges in self.CURSORS:
            self.setCursor(self.CURSORS[edges])
        elif edges in (Qt.Edge.TopEdge | Qt.Edge.LeftEdge, Qt.Edge.BottomEdge | Qt.Edge.RightEdge):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        else:
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            wh = self.win.windowHandle()
            if wh is not None and wh.startSystemResize(self.edges):
                e.accept()
                return
            self._press = (e.globalPosition().toPoint(), self.win.geometry())
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):                       # fallback when the system can't resize it
        press = getattr(self, "_press", None)
        if press is None or not e.buttons() & Qt.MouseButton.LeftButton:
            return
        start, g = press
        d = e.globalPosition().toPoint() - start
        r = QRectF(g).toRect()
        mw, mh = self.win.minimumWidth(), self.win.minimumHeight()
        if self.edges & Qt.Edge.LeftEdge:
            r.setLeft(min(r.left() + d.x(), r.right() - mw))
        if self.edges & Qt.Edge.RightEdge:
            r.setRight(max(r.right() + d.x(), r.left() + mw))
        if self.edges & Qt.Edge.TopEdge:
            r.setTop(min(r.top() + d.y(), r.bottom() - mh))
        if self.edges & Qt.Edge.BottomEdge:
            r.setBottom(max(r.bottom() + d.y(), r.top() + mh))
        self.win.setGeometry(r)

    def mouseReleaseEvent(self, e):
        self._press = None
        super().mouseReleaseEvent(e)


class _Frame(QWidget):
    """Keeps the title bar and grips in step with the window (resizes, maximize, activation)."""

    def __init__(self, window: QWidget, bar: TitleBar):
        super().__init__(window)
        self.hide()
        self.win, self.bar = window, bar
        E = Qt.Edge
        self.grips = [_Grip(window, e) for e in (
            E.LeftEdge, E.RightEdge, E.TopEdge, E.BottomEdge,
            E.TopEdge | E.LeftEdge, E.TopEdge | E.RightEdge, E.BottomEdge | E.LeftEdge, E.BottomEdge | E.RightEdge)]
        window.installEventFilter(self)
        self._native_done = False
        self.place()

    def place(self):
        w, h = self.win.width(), self.win.height()
        g, c = GRIP, CORNER
        rects = [(0, c, g, h - 2 * c), (w - g, c, g, h - 2 * c), (c, 0, w - 2 * c, g), (c, h - g, w - 2 * c, g),
                 (0, 0, c, g), (w - c, 0, c, g), (0, h - g, c, g), (w - c, h - g, c, g)]
        # corners are L-shaped in effect: a short strip along the top/bottom plus the side strips
        maxed = self.win.isMaximized() or self.win.isFullScreen()
        for grip, (x, y, gw, gh) in zip(self.grips, rects):
            grip.setGeometry(x, y, max(0, gw), max(0, gh))
            grip.setVisible(not maxed)
            grip.raise_()

    def eventFilter(self, obj, ev):
        try:
            self._on_event(ev.type())
        except RuntimeError:                           # the window is being deleted
            pass
        return False

    def _on_event(self, et):
        if et in (QEvent.Type.Resize, QEvent.Type.WindowStateChange, QEvent.Type.ChildAdded):
            self.place()
            self.bar.btn_max.update()
            self.bar.btn_max.setToolTip("Restore" if self.win.isMaximized() else "Maximize")
        elif et in (QEvent.Type.ActivationChange, QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate):
            self.bar.restyle()
        elif et == QEvent.Type.Show and not self._native_done:
            self._native_done = True
            _windows_tweaks(self.win)


def _windows_tweaks(window: QWidget):
    """Windows: keep the minimize / maximize styles on the borderless window (taskbar-click minimize,
    Win+arrow keys) and ask Windows 11 for square corners."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(window.winId())
        user32 = ctypes.windll.user32
        GWL_STYLE, WS_MINIMIZEBOX, WS_MAXIMIZEBOX, WS_SYSMENU = -16, 0x00020000, 0x00010000, 0x00080000
        style = user32.GetWindowLongW(hwnd, GWL_STYLE)
        user32.SetWindowLongW(hwnd, GWL_STYLE, style | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU)
        DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_DONOTROUND = 33, 1
        pref = ctypes.c_int(DWMWCP_DONOTROUND)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
                                                   ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass


def install(window) -> TitleBar:
    """Make ``window`` (a QMainWindow) borderless with the themed title bar. Returns the bar."""
    window.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                          | Qt.WindowType.WindowMinMaxButtonsHint | Qt.WindowType.WindowCloseButtonHint
                          | Qt.WindowType.WindowSystemMenuHint)
    bar = TitleBar(window)
    window.setMenuWidget(bar)
    window._frame = _Frame(window, bar)
    return bar
