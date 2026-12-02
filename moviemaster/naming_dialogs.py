"""Dialogs about output names: what to do with a duplicate, and shortening (truncating) names."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout,
)

from . import library as lib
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


class NameLengthDialog(QDialog):
    """Shorten the file names (folder, videos, subtitles, JSON alike) to a maximum length, with a
    live preview. The titles in the metadata are never shortened. ``value`` is the result
    (0 = full names)."""

    def __init__(self, parent, title: str, year, current: int, copy: int = 0,
                 suffixes: tuple = ("1080p", "720p"), langs: tuple = ("eng",), folder_template: str = "{slug}",
                 file_template: str = "{title} {year}{copy}_{suffix}",
                 sub_template: str = "{title} {year}{copy}_{lang}",
                 json_template: str = "{title} {year}{copy}.json", what: str = "these files"):
        super().__init__(parent)
        self.setWindowTitle("Shorten file names")
        self._args = (title, year, copy, suffixes, langs, folder_template, file_template, sub_template,
                      json_template)
        self.value = current
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        intro = QLabel(f"Limit the \"Title Year\" part of {what} to a number of characters. The folder, "
                       "videos, subtitles and JSON all use the same shortened name. Titles inside "
                       "package.json and the manifest stay complete.")
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        lay.addWidget(intro)
        row = QHBoxLayout()
        row.addWidget(QLabel("Maximum length"))
        self.spin = QSpinBox()
        self.spin.setRange(0, 150)
        self.spin.setSpecialValueText("Off (full names)")
        self.spin.setSuffix(" characters")
        self.spin.setMinimumWidth(200)
        self.spin.setValue(current or 0)
        self.spin.valueChanged.connect(self._update)
        row.addWidget(self.spin)
        row.addStretch(1)
        lay.addLayout(row)
        self.preview = QLabel()
        self.preview.setTextFormat(Qt.TextFormat.RichText)
        self.preview.setStyleSheet(f"background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 5px;"
                                   " padding: 10px 12px; font-family: Consolas, 'Cascadia Mono', monospace;")
        self.preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.preview)
        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Use these names")
        ok.setObjectName("Primary")
        ok.setDefault(True)
        ok.clicked.connect(self._ok)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay.addLayout(btns)
        self.setMinimumWidth(560)
        self._update()

    def _update(self, *_):
        title, year, copy, suffixes, langs, ft, vt, st, jt = self._args
        n = lib.make_names(title, year, self.spin.value(), copy)
        lines = [f"{lib.fmt_names(ft, n)}/"]
        lines += [f"&nbsp;&nbsp;{lib.fmt_names(vt, {**n, 'suffix': s})}.mp4" for s in suffixes]
        lines += [f"&nbsp;&nbsp;{lib.fmt_names(st, {**n, 'lang': lg})}.vtt" for lg in langs]
        lines += [f"&nbsp;&nbsp;{lib.fmt_names(jt, n)}"]
        self.preview.setText("<br>".join(lines))

    def _ok(self):
        self.value = self.spin.value()
        self.accept()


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
        colour = {"ok": theme.GREEN, "rejected": theme.RED, "none": theme.PILLS["warn"][0]}.get(state, theme.MUTED)
        r, g, b = theme._rgb(colour)
        strip = QLabel(text)
        strip.setWordWrap(True)
        strip.setTextFormat(Qt.TextFormat.RichText)
        strip.setStyleSheet(f"QLabel {{ color: {colour}; background: rgba({r},{g},{b},0.12); border: 1px solid "
                            f"rgba({r},{g},{b},0.45); border-radius: {theme.RADIUS_CARD}px; padding: 7px 10px; }}")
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
