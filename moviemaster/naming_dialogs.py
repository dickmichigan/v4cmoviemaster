"""Dialogs: what to do with a duplicate name, and confirming removals from the server."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from . import theme

CANCEL, OVERWRITE, COPY = "cancel", "overwrite", "copy"


class DuplicateDialog(QDialog):
    """"<name> already exists": Cancel (skip this movie), Overwrite, or Make a copy.

    ``choice`` is CANCEL / OVERWRITE / COPY; ``for_all`` is True when the answer should be reused
    for the other duplicates in the same batch."""

    def __init__(self, parent, heading: str, text: str, copy_name: str, others: int = 0):
        super().__init__(parent)
        self.setWindowTitle("Already exists")
        self.choice, self.for_all = CANCEL, False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        h = QLabel(heading)
        h.setObjectName("H2")
        h.setStyleSheet("font-size: 12pt; font-weight: 600;")
        h.setWordWrap(True)
        lay.addWidget(h)
        body = QLabel(text)
        body.setWordWrap(True)
        body.setObjectName("Muted")
        body.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(body)
        hint = QLabel(f"<b>Make a copy</b> saves it as <b>{copy_name}</b> instead.")
        hint.setWordWrap(True)
        hint.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(hint)
        self.all = QCheckBox(f"Do the same for the other {others} duplicate{'s' if others != 1 else ''}")
        self.all.setVisible(others > 0)
        lay.addWidget(self.all)
        btns = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.setToolTip("Leave this one out")
        over = QPushButton("Overwrite")
        over.setToolTip("Replace what's there")
        copy = QPushButton("Make a copy")
        copy.setObjectName("Primary")
        copy.setDefault(True)
        for b, c in ((cancel, CANCEL), (over, OVERWRITE), (copy, COPY)):
            b.clicked.connect(lambda _=False, c=c: self._pick(c))
        btns.addWidget(cancel)
        btns.addStretch(1)
        btns.addWidget(over)
        btns.addWidget(copy)
        lay.addLayout(btns)
        self.setMinimumWidth(480)

    def _pick(self, c: str):
        self.choice, self.for_all = c, self.all.isChecked()
        self.accept()

    def reject(self):                 # Esc / window close = Cancel
        self.choice, self.for_all = CANCEL, self.all.isChecked()
        super().reject()


def ask_duplicate(parent, heading: str, text: str, copy_name: str, others: int = 0) -> tuple[str, bool]:
    d = DuplicateDialog(parent, heading, text, copy_name, others)
    d.exec()
    return d.choice, d.for_all


def next_copy(taken: set[str], make_folder) -> int:
    """The first copy number (2, 3, …) whose folder name isn't in ``taken``."""
    n = 2
    while make_folder(n) in taken:
        n += 1
    return n


def status_colour(state: str) -> str:
    """ok = green, rejected = red, none = amber, anything else (unknown) = grey."""
    return {"ok": theme.GREEN, "rejected": theme.RED, "none": theme.PILLS["warn"][0]}.get(state, theme.MUTED)


def status_strip(state: str, text: str) -> QLabel:
    """A rounded, tinted message box in the colour of ``state``."""
    colour = status_colour(state)
    r, g, b = theme._rgb(colour)
    strip = QLabel(text)
    strip.setWordWrap(True)
    strip.setTextFormat(Qt.TextFormat.RichText)
    strip.setStyleSheet(f"QLabel {{ color: {colour}; background: rgba({r},{g},{b},0.12); border: 1px solid "
                        f"rgba({r},{g},{b},0.45); border-radius: {theme.RADIUS_CARD}px; padding: 7px 10px; }}")
    return strip


class ConnectionDialog(QDialog):
    """Result of Settings → Bunny.net → Test connection: one colour-coded box per credential.

    ``rows`` are (name, state, text); state as in status_strip. ``shield``: both work, so the
    heading gets the shield shown on the Bunny.net pill and tab."""

    def __init__(self, parent, rows: list[tuple[str, str, str]], shield: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Bunny.net")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(6)
        h = QLabel("Connection test")
        h.setStyleSheet("font-size: 12pt; font-weight: 600;")
        head.addWidget(h)
        if shield:
            icon = QLabel()
            icon.setObjectName("shield")
            icon.setPixmap(theme.shield_icon(theme.PILLS["copy"][0]).pixmap(18, 18))
            icon.setToolTip("Storage and account API key both connected")
            head.addWidget(icon)
        head.addStretch(1)
        lay.addLayout(head)
        self.strips = {}
        for name, state, text in rows:
            label = QLabel(name)
            label.setStyleSheet(f"font-weight: 600; color: {status_colour(state)}; margin-top: 4px;")
            lay.addWidget(label)
            strip = status_strip(state, text)
            strip.setObjectName(f"{name}:{state}")
            self.strips[name] = state
            lay.addWidget(strip)
        btns = QHBoxLayout()
        btns.addStretch(1)
        ok = QPushButton("OK")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        btns.addWidget(ok)
        lay.addLayout(btns)
        self.setMinimumWidth(440)
        self.setMaximumWidth(600)


class DeleteDialog(QDialog):
    """Short, colour-coded confirmation for removing movies from the server.

    ``lines`` are rich-text rows (one per movie); ``cache`` is (state, text) where state is
    "ok" (green), "rejected" (red), "none" (amber) or "unknown" (grey)."""

    def __init__(self, parent, heading: str, lines: list[str], cache: tuple[str, str], footnote: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Remove from server")
        self.confirmed = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        h = QLabel(heading)
        h.setStyleSheet("font-size: 12pt; font-weight: 600;")
        lay.addWidget(h)
        body = QLabel("<br>".join(lines))
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setWordWrap(True)
        lay.addWidget(body)
        state, text = cache
        strip = status_strip(state, text)
        strip.setObjectName(f"cache_{state}")
        lay.addWidget(strip)
        if footnote:
            f = QLabel(footnote)
            f.setObjectName("Faint")
            lay.addWidget(f)
        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setDefault(True)
        cancel.clicked.connect(self.reject)
        go = QPushButton("Delete from server")
        go.setObjectName("Danger")
        go.clicked.connect(self._go)
        btns.addWidget(cancel)
        btns.addWidget(go)
        lay.addLayout(btns)
        self.setMinimumWidth(460)
        self.setMaximumWidth(620)

    def _go(self):
        self.confirmed = True
        self.accept()
