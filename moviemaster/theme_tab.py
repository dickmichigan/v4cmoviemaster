"""Settings → Theme: colour presets, every colour role, UI scale, and a live preview."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QListWidget, QMessageBox, QProgressBar, QPushButton, QScrollArea, QVBoxLayout,
    QWidget,
)

from . import profiles
from . import theme
from . import themes

SCALES = [0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0]    # as shown; applied × theme.SCALE_BASE
KIND = "theme"


def _label(text: str, name: str = "") -> QLabel:
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    return lb


class _Swatch(QPushButton):
    """A colour chip: click to pick a colour."""

    def __init__(self, on_pick):
        super().__init__()
        self.setFixedSize(46, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._on_pick = on_pick
        self.clicked.connect(self._pick)
        self.colour = "#000000"

    def set_colour(self, c: str):
        self.colour = c
        line = theme.mix(c, "#ffffff", 0.25) if themes.luminance(c) < 0.2 else theme.mix(c, "#000000", 0.35)
        self.setStyleSheet(f"QPushButton {{ background: {c}; border: 1px solid {line}; border-radius: 4px; padding: 0; }}"
                           f"QPushButton:hover {{ border: 2px solid {theme.ACCENT}; }}")

    def _pick(self):
        c = QColorDialog.getColor(QColor(self.colour), self.window(), "Pick a colour")
        if c.isValid():
            self._on_pick(c.name())


class ThemeTab(QWidget):
    def __init__(self, settings: dict, parent=None):
        super().__init__(parent)
        self.pal = theme.full_palette(settings.get("theme_palette") or {})
        self.name = themes.matching(self.pal) or settings.get("theme_name") or themes.DEFAULT_NAME
        self._rows: dict[str, tuple[_Swatch, QLineEdit]] = {}

        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(16)

        # ---- left: presets, scale, colours
        left = QVBoxLayout()
        left.setSpacing(10)
        pick = QHBoxLayout()
        pick.setSpacing(8)
        lab = _label("Preset:")
        lab.setFixedWidth(70)
        pick.addWidget(lab)
        self.combo = QComboBox()
        self.combo.setMinimumWidth(220)
        self.combo.activated.connect(self._picked)
        pick.addWidget(self.combo, 1)
        left.addLayout(pick)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        bar.addSpacing(78)
        for text, fn, tip in (("Save as…", self._save, "Save these colours as a named preset"),
                              ("Delete", self._delete, "Delete the selected saved preset"),
                              ("Import…", self._import, "Add a theme file, e.g. one someone shared"),
                              ("Export…", self._export, "Save these colours as a file to share"),
                              ("Open folder", self._open, "Show the saved theme files")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            if text == "Delete":
                self.del_btn = b
            bar.addWidget(b)
        bar.addStretch(1)
        left.addLayout(bar)

        scale_row = QHBoxLayout()
        scale_row.setSpacing(8)
        lab = _label("UI scale:")
        lab.setFixedWidth(70)
        scale_row.addWidget(lab)
        self.scale = QComboBox()
        for s in SCALES:
            self.scale.addItem(f"{round(s * 100)} %", s)
        cur = float(settings.get("ui_scale") or 1.0)
        i = min(range(len(SCALES)), key=lambda k: abs(SCALES[k] - cur))
        self.scale.setCurrentIndex(i)
        scale_row.addWidget(self.scale)
        scale_row.addWidget(_label("Makes everything bigger or smaller. Applies after a restart.", "Faint"), 1)
        left.addLayout(scale_row)
        self.robert = QCheckBox("Robert background")
        self.robert.setToolTip("A faint newsprint picture of Robert behind the whole app, in the theme's colour")
        self.robert.setChecked(bool(settings.get("robert_background", True)))
        self.evil = QCheckBox("Evil mode")
        self.evil.setToolTip("Robert in negative")
        self.evil.setChecked(bool(settings.get("robert_evil", False)))
        self.evil.setEnabled(self.robert.isChecked())
        self.robert.toggled.connect(self.evil.setEnabled)
        robert_row = QHBoxLayout()
        robert_row.setSpacing(18)
        robert_row.addWidget(self.robert)
        robert_row.addWidget(self.evil)
        robert_row.addStretch(1)
        left.addLayout(robert_row)

        grid_host = QWidget()
        grid_host.setObjectName("Hinted")
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 8, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        r = 0
        for group, rows in theme.PALETTE_GROUPS:
            sec = _label(group.upper(), "Section")
            if group in theme.STATE_GROUPS:
                # task states have their own Reset: back to the default colours, whatever the preset
                head = QHBoxLayout()
                head.setSpacing(8)
                head.addWidget(sec)
                rb = QPushButton("↺  Reset")
                rb.setObjectName("Flat")
                rb.setToolTip(f"Back to the default {group.lower()} colours")
                rb.clicked.connect(lambda _=False, keys=[k for k, _ in rows]: self._reset_keys(keys))
                head.addWidget(rb)
                head.addStretch(1)
                grid.addLayout(head, r, 0, 1, 4)
            else:
                grid.addWidget(sec, r, 0, 1, 3)
            r += 1
            for key, text in rows:
                sw = _Swatch(lambda c, k=key: self._set(k, c))
                hx = QLineEdit()
                hx.setFixedWidth(96)
                hx.setMaxLength(7)
                hx.editingFinished.connect(lambda k=key, e=hx: self._typed(k, e))
                lb = _label(text)
                lb.setMinimumWidth(170)
                grid.addWidget(lb, r, 0)
                grid.addWidget(sw, r, 1)
                grid.addWidget(hx, r, 2)
                self._rows[key] = (sw, hx)
                r += 1
        grid.setColumnStretch(3, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(grid_host)
        left.addWidget(scroll, 1)
        reset = QPushButton(f"Reset to {themes.DEFAULT_NAME} (default)")
        reset.clicked.connect(lambda: self._load(themes.BUILTIN[themes.DEFAULT_NAME], themes.DEFAULT_NAME))
        left.addWidget(reset, 0, Qt.AlignmentFlag.AlignLeft)
        outer.addLayout(left, 3)

        # ---- right: live preview
        right = QVBoxLayout()
        right.addWidget(_label("PREVIEW", "Section"))
        self.preview = self._build_preview()
        right.addWidget(self.preview, 1)
        outer.addLayout(right, 2)

        self._reload_presets(self.name)
        self._fill()

    # ------------------------------------------------------------------ preview
    def _build_preview(self) -> QFrame:
        root = QFrame()
        root.setObjectName("ThemePreview")
        lay = QVBoxLayout(root)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)
        top = QFrame()
        top.setObjectName("TopBar")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(12, 6, 8, 6)
        tl.addWidget(_label("V4C Movie Master", "Brand"))
        tl.addStretch(1)
        for t, on in (("Encode", True), ("Library", False)):
            b = QPushButton(t)
            b.setObjectName("Nav")
            b.setCheckable(True)
            b.setChecked(on)
            tl.addWidget(b)
        lay.addWidget(top)

        panel = QFrame()
        panel.setObjectName("Panel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(12, 12, 12, 12)
        pl.setSpacing(8)
        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(4)
        cl.addWidget(_label("Charade (1963)", "H2"))
        cl.addWidget(_label("Charade.1963.1080p.BluRay.mkv", "Faint"))
        self.tags = QHBoxLayout()
        self.tags.setSpacing(6)
        cl.addLayout(self.tags)
        pl.addWidget(card)
        self.done_card = QFrame()
        self.failed_card = QFrame()
        self.running_card = QFrame()
        for f, text in ((self.running_card, "Encoding"), (self.done_card, "Encoded"), (self.failed_card, "Failed")):
            fl = QHBoxLayout(f)
            fl.setContentsMargins(12, 8, 12, 8)
            fl.addWidget(_label(f"{text} card"))
            fl.addStretch(1)
            pl.addWidget(f)
        bar = QProgressBar()
        bar.setValue(62)
        bar.setTextVisible(False)
        pl.addWidget(bar)
        pl.addWidget(_label("Muted text for details and labels", "Muted"))
        lay.addWidget(panel)

        form = QFrame()
        form.setObjectName("SubCard")
        fl = QGridLayout(form)
        fl.setContentsMargins(12, 10, 12, 10)
        fl.setSpacing(8)
        le = QLineEdit("Night of the Living Dead")
        cb = QComboBox()
        cb.addItems(["1080p + 720p - x264", "NVENC"])
        chk = QCheckBox("Checkbox")
        chk.setChecked(True)
        fl.addWidget(le, 0, 0, 1, 2)
        fl.addWidget(cb, 1, 0)
        fl.addWidget(chk, 1, 1)
        lst = QListWidget()
        lst.setObjectName("Plain")
        lst.addItems(["List item", "Selected item", "Another item"])
        lst.setCurrentRow(1)
        lst.setFixedHeight(112)
        fl.addWidget(lst, 2, 0, 1, 2)
        lay.addWidget(form)

        btns = QHBoxLayout()
        for text, name in (("Button", ""), ("Primary", "Primary"), ("Delete…", "Danger"), ("Flat", "Flat")):
            b = QPushButton(text)
            if name:
                b.setObjectName(name)
            btns.addWidget(b)
        lay.addLayout(btns)
        lay.addStretch(1)
        return root

    def _refresh_preview(self):
        p = self.pal
        self.preview.setStyleSheet(theme.build_qss(p) +
                                   f"QFrame#ThemePreview {{ background: {p['bg']}; border: 1px solid {p['border']};"
                                   f" border-radius: {theme.RADIUS_PANEL}px; }}")
        for f, key in ((self.running_card, "running"), (self.done_card, "done"), (self.failed_card, "failed")):
            f.setStyleSheet(f"QFrame {{ background: {p[key + '_card']}; border: 1px solid "
                            f"{theme.mix(p[key + '_card'], p[key], 0.32)}; border-radius: {theme.RADIUS_CARD}px; }}"
                            f"QLabel {{ border: none; color: {p['text']}; }}")
        while self.tags.count():
            w = self.tags.takeAt(0).widget()
            if w:
                w.deleteLater()
        ar, ag, ab = theme._rgb(p["accent"])
        enc_fg, enc_rgb = theme.encode_pill_colours(p)
        for text, fg, rgb in (("1080p 3200k", enc_fg, enc_rgb),
                              ("2 subs", theme.PILLS["sub"][0], theme.PILLS["sub"][1]),
                              ("tt0056923", theme.mix(p["accent_hi"], p["text"], 0.15), (ar, ag, ab))):
            r, g, b = rgb
            lb = QLabel(text)
            lb.setStyleSheet(f"QLabel {{ color: {fg}; background: rgba({r},{g},{b},0.15); border: 2px solid "
                             f"rgba({r},{g},{b},0.42); border-radius: 9px; padding: 0 8px; font-size: 8pt; font-weight: 600; }}")
            lb.setFixedHeight(19)
            self.tags.addWidget(lb)
        self.tags.addStretch(1)

    # ------------------------------------------------------------------ editing
    def _fill(self):
        for k, (sw, hx) in self._rows.items():
            sw.set_colour(self.pal[k])
            hx.setText(self.pal[k])
        self._refresh_preview()

    def _set(self, key: str, colour: str):
        self.pal[key] = QColor(colour).name()
        sw, hx = self._rows[key]
        sw.set_colour(self.pal[key])
        hx.setText(self.pal[key])
        self._changed()

    def _reset_keys(self, keys):
        for k in keys:
            self.pal[k] = theme.DEFAULT_PALETTE[k]
            sw, hx = self._rows[k]
            sw.set_colour(self.pal[k])
            hx.setText(self.pal[k])
        self._changed()

    def _typed(self, key: str, edit: QLineEdit):
        text = edit.text().strip()
        if not text.startswith("#"):
            text = "#" + text
        if QColor(text).isValid() and len(text) in (4, 7):
            if QColor(text).name() != self.pal[key]:
                self._set(key, text)
        else:
            edit.setText(self.pal[key])

    def _changed(self):
        self.name = themes.matching(self.pal) or self._saved_match() or ""
        self._select(self.name)
        self._refresh_preview()

    def _load(self, pal: dict, name: str):
        self.pal = theme.full_palette(pal)
        self.name = name
        self._fill()
        self._select(name)

    # ------------------------------------------------------------------ presets
    def _reload_presets(self, select: str | None = None):
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem("Custom (unsaved)", None)
        for n in themes.BUILTIN:
            self.combo.addItem(f"{n}" + ("  (default)" if n == themes.DEFAULT_NAME else ""), ("builtin", n))
        for n in profiles.list_profiles(KIND):
            self.combo.addItem(f"{n}  (saved)", ("saved", n))
        self.combo.blockSignals(False)
        self._select(select or "")

    def _select(self, name: str):
        for i in range(self.combo.count()):
            d = self.combo.itemData(i)
            if d and d[1] == name:
                self.combo.setCurrentIndex(i)
                self.del_btn.setEnabled(d[0] == "saved")
                return
        self.combo.setCurrentIndex(0)
        self.del_btn.setEnabled(False)

    def _saved_match(self) -> str | None:
        for n in profiles.list_profiles(KIND):
            try:
                vals = profiles.load(KIND, n)
            except (profiles.ProfileError, OSError, ValueError):
                continue
            if theme.full_palette(vals) == self.pal:
                return n
        return None

    def _picked(self, _i):
        d = self.combo.currentData()
        if not d:
            return
        kind, name = d
        try:
            pal = themes.BUILTIN[name] if kind == "builtin" else profiles.load(KIND, name)
        except (profiles.ProfileError, OSError, ValueError) as e:
            QMessageBox.warning(self, "Themes", str(e))
            return
        self._load(pal, name)

    def _save(self):
        name, ok = QInputDialog.getText(self, "Save theme", "Theme name:", text=self.name
                                        if self.name and self.name not in themes.BUILTIN else "")
        name = name.strip()
        if not ok or not name:
            return
        if name in themes.BUILTIN:
            QMessageBox.warning(self, "Save theme", f"'{name}' is a built-in theme. Pick another name.")
            return
        if name in profiles.list_profiles(KIND) and QMessageBox.question(
                self, "Save theme", f"Replace the theme '{name}'?") != QMessageBox.StandardButton.Yes:
            return
        profiles.save(KIND, name, self.pal)
        self.name = name
        self._reload_presets(name)

    def _delete(self):
        d = self.combo.currentData()
        if d and d[0] == "saved" and QMessageBox.question(
                self, "Delete theme", f"Delete the theme '{d[1]}'?") == QMessageBox.StandardButton.Yes:
            profiles.delete(KIND, d[1])
            self.name = themes.matching(self.pal) or ""
            self._reload_presets(self.name)

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import theme", "", "Theme files (*.json)")
        if not path:
            return
        try:
            name = profiles.import_file(KIND, path)
            self._load(profiles.load(KIND, name), name)
        except (profiles.ProfileError, OSError, ValueError) as e:
            QMessageBox.warning(self, "Import theme", str(e))
            return
        self._reload_presets(name)

    def _export(self):
        name = self.name or "My theme"
        path, _ = QFileDialog.getSaveFileName(self, "Export theme", f"{name}.json", "Theme files (*.json)")
        if not path:
            return
        saved = profiles._path_for(KIND, name) if name in profiles.list_profiles(KIND) else None
        try:
            if saved is not None and theme.full_palette(profiles.load(KIND, name)) == self.pal:
                shutil.copyfile(saved, path)
            else:
                Path(path).write_text(json.dumps({"kind": KIND, "name": name, "values": self.pal}, indent=2),
                                      encoding="utf-8")
        except OSError as e:
            QMessageBox.warning(self, "Export theme", str(e))

    def _open(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(profiles.folder(KIND))))

    # ------------------------------------------------------------------ result
    def settings_values(self) -> dict:
        default = theme.DEFAULT_PALETTE
        return {"theme_palette": {k: v for k, v in self.pal.items() if v != default[k]},
                "theme_name": self.name or "Custom", "ui_scale": float(self.scale.currentData()),
                "robert_background": self.robert.isChecked(), "robert_evil": self.evil.isChecked()}
