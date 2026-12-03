"""Dialogs: what to do with a duplicate name, and confirming removals from the server."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from . import theme

CANCEL, OVERWRITE, COPY = "cancel", "overwrite", "copy"
ASK = "ask"
DUP_CHOICES = {ASK: "Ask each time", CANCEL: "Skip it (Cancel)", OVERWRITE: "Overwrite", COPY: "Make a copy"}


class DuplicateDialog(QDialog):
    """"<name> already exists": Cancel (skip this movie), Overwrite, or Make a copy.

    ``choice`` is CANCEL / OVERWRITE / COPY; ``for_all`` is True when the answer should be reused
    for the other duplicates in the same batch; ``always`` is the action ticked "Always" under its
    button (at most one), to do automatically from now on, or None."""

    AUTO_SECONDS = 30            # with an automatic rule set: how long you have to choose yourself

    def __init__(self, parent, heading: str, text: str, copy_name: str, others: int = 0,
                 auto: str | None = None):
        super().__init__(parent)
        self.setWindowTitle("Already exists")
        self.choice, self.for_all, self.always = CANCEL, False, None
        self.timed_out = False
        self._auto, self._left = auto, self.AUTO_SECONDS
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
        # an "Always" box under each button: do that from now on without asking (at most one ticked;
        # also in Settings -> General)
        self._always = {}

        def column(b, c):
            col = QVBoxLayout()
            col.setSpacing(4)
            col.addWidget(b)
            box = QCheckBox("Always")
            box.setToolTip(f"From now on, {DUP_CHOICES[c].lower()} without asking "
                           "(change it in Settings -> General)")
            box.toggled.connect(lambda on, c=c: self._always_toggled(c, on))
            self._always[c] = box
            col.addWidget(box, 0, Qt.AlignmentFlag.AlignHCenter)
            return col

        for b, c in ((cancel, CANCEL), (over, OVERWRITE), (copy, COPY)):
            b.clicked.connect(lambda _=False, c=c: self._pick(c))
        btns.addLayout(column(cancel, CANCEL))
        btns.addStretch(1)
        btns.addLayout(column(over, OVERWRITE))
        btns.addLayout(column(copy, COPY))
        lay.addLayout(btns)
        if auto in (CANCEL, OVERWRITE, COPY):
            # Settings -> General has a rule for this: you still get the question, but if you don't
            # answer it within AUTO_SECONDS the rule is applied (to the rest of this batch too)
            self._count = QLabel()
            self._count.setObjectName("Muted")
            self._count.setWordWrap(True)
            lay.insertWidget(lay.count() - 1, self._count)
            from PySide6.QtCore import QTimer
            self._timer = QTimer(self)
            self._timer.setInterval(1000)
            self._timer.timeout.connect(self._tick)
            self._timer.start()
            self._show_count()
            for box in list(self._always.values()) + [self.all]:   # touching an option pauses it
                box.toggled.connect(lambda _on: self._pause())
        self.setMinimumWidth(480)

    _AUTO_VERB = {CANCEL: "Skipping it", OVERWRITE: "Overwriting", COPY: "Making a copy"}

    def _show_count(self):
        self._count.setText(f"{self._AUTO_VERB[self._auto]} automatically in {self._left} s "
                            f"(Settings → General). Choose an action to decide yourself.")

    def _tick(self):
        self._left -= 1
        if self._left <= 0:
            self._timer.stop()
            self.choice, self.for_all, self.timed_out = self._auto, True, True   # rule: the whole batch
            self.accept()
            return
        self._show_count()

    def _pause(self):
        t = getattr(self, "_timer", None)
        if t is not None and t.isActive():
            t.stop()
            self._count.setText("Paused: choose an action.")

    def _always_toggled(self, c: str, on: bool):
        if on:                        # only one "Always" at a time (none is fine too)
            for k, box in self._always.items():
                if k != c and box.isChecked():
                    box.setChecked(False)
        self.always = next((k for k, box in self._always.items() if box.isChecked()), None)

    def _pick(self, c: str):
        self.choice, self.for_all = c, self.all.isChecked()
        self.accept()

    def reject(self):                 # Esc / window close = Cancel
        self.choice, self.for_all = CANCEL, self.all.isChecked()
        super().reject()


def ask_duplicate(parent, heading: str, text: str, copy_name: str, others: int = 0,
                  auto: str | None = None) -> tuple[str, bool, str | None]:
    """Ask about one duplicate: (choice, reuse for the rest of this batch, action ticked "Always").
    With ``auto`` (the rule from Settings -> General) the question counts down and then applies it
    (for the rest of the batch too) unless you answer first."""
    d = DuplicateDialog(parent, heading, text, copy_name, others, auto)
    d.exec()
    return d.choice, d.for_all, d.always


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

    def __init__(self, parent, heading: str, lines: list[str], cache: tuple[str, str] | None, footnote: str = "",
                 purge_urls: list[str] | None = None):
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
        if cache:                   # None: nothing that the CDN could have cached (empty folders only)
            state, text = cache
            strip = status_strip(state, text)
            strip.setObjectName(f"cache_{state}")
            lay.addWidget(strip)
            if purge_urls and state in ("rejected", "none"):
                lay.addWidget(self._purge_box(purge_urls))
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
        self.setMinimumWidth(560 if purge_urls else 460)
        self.setMaximumWidth(680 if purge_urls else 620)

    def _go(self):
        self.confirmed = True
        self.accept()

    def showEvent(self, e):
        super().showEvent(e)
        # wrapped text needs more height at the width the dialog actually got than Qt's first guess
        need = self.layout().totalHeightForWidth(self.width())
        if need > self.height():
            self.setMinimumHeight(need)
            self.resize(self.width(), need)

    def _purge_box(self, urls: list[str]) -> QWidget:
        """The CDN links of the files being deleted, to purge by hand in Bunny's dashboard."""
        from PySide6.QtGui import QFontDatabase, QGuiApplication
        from PySide6.QtWidgets import QPlainTextEdit
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        how = QLabel("To clear them from the cache yourself: in the Bunny dashboard open <b>CDN</b> → your pull "
                     "zone → <b>Purge cache</b>, and purge these links after deleting:")
        how.setTextFormat(Qt.TextFormat.RichText)
        how.setWordWrap(True)
        how.setObjectName("Muted")
        v.addWidget(how)
        text = "\n".join(urls)
        edit = QPlainTextEdit(text)
        edit.setObjectName("purge_links")
        edit.setReadOnly(True)
        edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        rows = min(max(len(urls), 5), 9)        # roomy even for a few links
        pad = 2 * edit.document().documentMargin() + 2 * edit.frameWidth() + 16     # + the QSS padding
        edit.setFixedHeight(int(edit.fontMetrics().lineSpacing() * rows + pad))
        v.addWidget(edit)
        row = QHBoxLayout()
        row.addStretch(1)
        copy = QPushButton(f"Copy {len(urls)} link{'s' if len(urls) != 1 else ''}")
        copy.setObjectName("purge_copy")

        def do_copy():
            QGuiApplication.clipboard().setText(text)
            copy.setText("Copied ✔")
        copy.clicked.connect(do_copy)
        row.addWidget(copy)
        v.addLayout(row)
        return box


class ExportKeyDialog(QDialog):
    """Package logins into one all-in-one key file (.v4ckey): the current Bunny.net / OMDb /
    OpenSubtitles logins (ticked) and any saved logins. The file is encrypted: only V4C Movie Master
    opens it, by Import Key or by dropping it onto the window."""

    def __init__(self, parent, settings: dict):
        super().__init__(parent)
        from . import profiles
        self.setWindowTitle("Export a key file")
        self.settings = settings
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(8)
        h = QLabel("Export a key file")
        h.setStyleSheet("font-size: 12pt; font-weight: 600;")
        lay.addWidget(h)
        intro = QLabel("One encrypted file with the logins you tick: import it on another PC with "
                       "Import Key, or drop it onto the window.")
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        lay.addWidget(intro)
        self.items = []               # (checkbox, kind, name, values)
        for kind in profiles.LOGIN_KINDS:
            label, keys = profiles.KINDS[kind]
            cur = {k: settings.get(k) for k in keys if settings.get(k)}
            if cur:
                hint = cur.get("bunny_storage_zone") or cur.get("opensubtitles_username") or ""
                self._add(f"Current {label} login" + (f"  ({hint})" if hint else ""), kind, f"{label} (current)", cur, True)
            for name in profiles.list_profiles(kind):
                try:
                    vals = profiles.load(kind, name)
                except Exception:
                    continue
                self._add(f"Saved {label} login: {name}", kind, name, vals, False)
        if not self.items:
            none = QLabel("No logins are filled in yet.")
            none.setObjectName("Muted")
            lay.addWidget(none)
        for cb, *_ in self.items:
            lay.addWidget(cb)
        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        go = QPushButton("Export…")
        go.setObjectName("Primary")
        go.setEnabled(bool(self.items))
        go.clicked.connect(self._export)
        btns.addWidget(cancel)
        btns.addWidget(go)
        lay.addSpacing(6)
        lay.addLayout(btns)
        self.setMinimumWidth(440)

    def _add(self, text, kind, name, values, on):
        cb = QCheckBox(text)
        cb.setChecked(on)
        self.items.append((cb, kind, name, values))

    def _export(self):
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        from . import profiles
        chosen = [(k, n, v) for cb, k, n, v in self.items if cb.isChecked()]
        if not chosen:
            QMessageBox.information(self, "Export a key file", "Tick at least one login.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save the key file",
                                              str(Path.home() / f"V4C Movie Master keys{profiles.KEY_EXT}"),
                                              f"V4C key files (*{profiles.KEY_EXT})")
        if not path:
            return
        try:
            out = profiles.export_key_file(path, chosen)
        except profiles.ProfileError as e:
            QMessageBox.warning(self, "Export a key file", str(e))
            return
        self.saved_path = str(out)
        QMessageBox.information(self, "Export a key file",
                                f"Saved {len(chosen)} login(s) to\n{out}\n\nKeep it private: it opens your accounts.")
        self.accept()
