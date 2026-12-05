"""Settings dialog: tools, presets, metadata, subtitles, bunny.net and the manifest template."""

from __future__ import annotations

import copy
import json

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontDatabase, QPainter
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGridLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QMessageBox,
    QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget, QScrollArea, QFrame, QButtonGroup,
)

from . import bitmap_subs as bs
from . import ffmpeg_tools as ff
from . import profiles
from . import desktop
from . import theme
from .config import BUNNY_REGIONS, DEFAULT_PRESETS
from . import encoding as enc
from .encoding import kbps_to_gib


def _mono() -> QFont:
    f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    f.setPointSize(max(f.pointSize(), 9))
    return f


def _spin(lo: int, hi: int, step: int, suffix: str = "") -> QSpinBox:
    sp = QSpinBox()
    sp.setRange(lo, hi)
    sp.setSingleStep(step)
    sp.setSuffix(suffix)
    sp.setMinimumWidth(110)
    return sp


TAB_MARGINS = (14, 12, 14, 12)   # the same inner margins on every Settings tab


def _choice(items) -> QComboBox:
    c = QComboBox()
    for text, data in items:
        c.addItem(text, data)
    c.setMinimumWidth(120)
    return c


def _select(combo: QComboBox, value, make_item):
    """Select ``value`` in a combo, adding it if a saved preset uses a value that isn't listed."""
    i = combo.findData(value)
    if i < 0:
        combo.addItem(*make_item(value))
        i = combo.count() - 1
    combo.setCurrentIndex(i)


def _section_label(text: str) -> QLabel:
    lb = QLabel(text)
    lb.setObjectName("Section")
    return lb


def _hinted(widget: QWidget, hint: str) -> QWidget:
    """A field with an always-visible hint in small faded text underneath it."""
    w = QWidget()
    w.setObjectName("Hinted")                  # transparent (see theme QSS), so the panel shows through
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 4)
    lay.setSpacing(3)
    lay.addWidget(widget)
    h = QLabel(hint)
    h.setWordWrap(True)
    h.setStyleSheet(f"color: {theme.mix(theme.FAINT, theme.MUTED, 0.3)}; font-size: 8.5pt;")
    lay.addWidget(h)
    return w


def _browse_row(edit: QLineEdit, pick) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(edit, 1)
    b = QPushButton("Browse…")
    b.clicked.connect(pick)
    lay.addWidget(b)
    return w


class ProfileBar(QWidget):
    """Saved-login presets for one settings group: pick to load, save, delete, import."""

    def __init__(self, kind: str, get_values, set_values, parent=None):
        super().__init__(parent)
        self.kind, self.get_values, self.set_values = kind, get_values, set_values
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 6)
        lay.setSpacing(6)
        self.combo = QComboBox()
        self.combo.setMinimumWidth(220)
        self.combo.activated.connect(self._picked)
        lay.addWidget(self.combo, 1)
        for text, fn, tip in (("Save as…", self._save, "Save the fields below as a named preset file"),
                              ("Delete", self._delete, "Delete the selected preset file"),
                              ("Import…", self._import, "Add a preset file, e.g. copied from another PC"),
                              ("Open folder", self._open, "Show the preset files")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            lay.addWidget(b)
        self.reload()

    def reload(self, select: str | None = None):
        current = select or profiles.matching(self.kind, self.get_values())
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem("Unsaved / custom", None)
        for name in profiles.list_profiles(self.kind):
            self.combo.addItem(name, name)
        idx = self.combo.findData(current) if current else 0
        self.combo.setCurrentIndex(max(0, idx))
        self.combo.blockSignals(False)

    def _picked(self, _i):
        name = self.combo.currentData()
        if name:
            try:
                self.set_values(profiles.load(self.kind, name))
            except (profiles.ProfileError, OSError, ValueError) as e:
                QMessageBox.warning(self, "Presets", str(e))

    def _save(self):
        default = self.combo.currentData() or ""
        name, ok = QInputDialog.getText(self, "Save preset", f"{profiles.KINDS[self.kind][0]} preset name:",
                                        text=default)
        if not ok or not name.strip():
            return
        if name.strip() in profiles.list_profiles(self.kind) and name.strip() != default and \
                QMessageBox.question(self, "Save preset", f"Replace the preset '{name.strip()}'?") != \
                QMessageBox.StandardButton.Yes:
            return
        try:
            profiles.save(self.kind, name.strip(), self.get_values())
        except (profiles.ProfileError, OSError) as e:
            QMessageBox.warning(self, "Presets", str(e))
            return
        self.reload(name.strip())

    def _delete(self):
        name = self.combo.currentData()
        if name and QMessageBox.question(self, "Delete preset", f"Delete the preset '{name}'?") == \
                QMessageBox.StandardButton.Yes:
            profiles.delete(self.kind, name)
            self.reload()

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import preset", "", "Preset files (*.json)")
        if not path:
            return
        try:
            name = profiles.import_file(self.kind, path)
            self.set_values(profiles.load(self.kind, name))
        except (profiles.ProfileError, OSError, ValueError) as e:
            QMessageBox.warning(self, "Presets", str(e))
            return
        self.reload(name)

    def _open(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(profiles.folder(self.kind))))


class _TabShield(QWidget):
    """The shield after a section tab's text: the same gap between the text and the shield as
    between the shield and the tab's edge (theme.SHIELD_GAP); the tab's right padding makes room."""
    PAD_LEFT = 16                    # the tabs' normal horizontal padding (theme QSS)
    BORDER = 1

    def __init__(self, button: QPushButton):
        super().__init__(button)
        self.b = button
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        button.installEventFilter(self)

    @staticmethod
    def size_for(button) -> tuple[float, float]:
        return theme.shield_size(button.fontMetrics().height() * 1.25)

    @classmethod
    def set(cls, button: QPushButton, on: bool):
        cur = button.findChild(_TabShield)
        if on:
            import math
            from PySide6.QtGui import QFontMetricsF
            sw, _sh = cls.size_for(button)
            button.setStyleSheet("QPushButton#SectionTab { padding-right: 0px; }")   # placeholder, set below
            button.ensurePolished()
            fm = QFontMetricsF(button.font())
            text_w = math.ceil(fm.horizontalAdvance(button.text()))      # the width the text is laid out in
            ink_end = theme.text_ink_end(button.font(), button.text())  # where its last letter ends
            # exact width (no slack around the centred text), and the shield SHIELD_GAP after the ink
            # and SHIELD_GAP before the edge
            pad_r = math.ceil(2 * theme.SHIELD_GAP + sw - (text_w - ink_end))
            button.setStyleSheet(f"QPushButton#SectionTab {{ padding-right: {pad_r}px; }}")
            button.setFixedWidth(cls.BORDER * 2 + cls.PAD_LEFT + text_w + pad_r)
            if cur is None:
                cur = _TabShield(button)
            cur._text_end = cls.BORDER + cls.PAD_LEFT + ink_end
            cur._place()
            cur.show()
            button.setToolTip("Storage and account API key both connected")
        else:
            button.setStyleSheet("")
            button.setMinimumWidth(0)
            button.setMaximumWidth(16777215)
            if cur is not None:
                cur.hide()
            button.setToolTip("")

    def _place(self):
        sw, sh = self.size_for(self.b)
        x = getattr(self, "_text_end", self.b.width() - self.BORDER - 2 * theme.SHIELD_GAP - sw) + theme.SHIELD_GAP
        self.setGeometry(round(x), round((self.b.height() - sh) / 2), int(sw + 1), int(sh + 1))
        self._sw, self._sh = sw, sh
        self.update()

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Move):
            self._place()
        return False

    def paintEvent(self, _e):
        p = QPainter(self)
        theme.paint_shield(p, QRectF(0, 0, self._sw, self._sh), theme.PILLS["copy"][0])
        p.end()


class SettingsPage(QWidget):
    """Settings, as a page of the main window (the Settings tab next to Encode and Library).

    Each section scrolls on its own, so the page fits any window size; Save and Discard sit in a
    bar at the bottom that's always visible. ``saved`` carries the new settings dict."""
    saved = Signal(dict)
    discarded = Signal()
    _tools_checked = Signal(int, object)          # from the background tool check
    key_checked = Signal()                         # Test connection checked a Bunny.net API key
    update_check = Signal()                        # Updates tab: "Check for updates" pressed
    update_install = Signal()                      # Updates tab: "Update and restart…" pressed
    import_key = Signal()                          # Credentials: Import Key…
    export_key = Signal()                          # Credentials / General: Export key file…
    install_packages = Signal()                    # Credentials: Install packages (FFmpeg + OCR)
    clear_data = Signal()                          # General: Clear local save data…

    def __init__(self, settings: dict, parent=None, tick=None):
        """``tick``: called between the steps of building the page (about 20), so the window can keep
        a loading throbber turning while it's built."""
        super().__init__(parent)
        tick = tick or (lambda: None)
        self.s = copy.deepcopy(settings)
        self.presets = copy.deepcopy(self.s["presets"])
        self._current_preset = -1
        self.result_settings = None
        self._tools_checked.connect(self._show_tools)

        tabs = QTabWidget()
        self.tabs = tabs
        tabs.setObjectName("Cards")
        from .theme_tab import ThemeTab

        def theme_section():
            self.theme_tab = ThemeTab(self.s)
            return self.theme_tab
        # Two groups of sections, pushed to the left and right of the header: the app's own settings,
        # and the services and tools (in the same order as the status pills in the top bar).
        # Built one at a time, with a tick in between (see ``tick``).
        left, right = [], []
        for out, builders in ((left, [(self._general_tab, "General"), (self._presets_tab, "Encoding presets"),
                                      (theme_section, "Theme"), (self._updates_tab, "Updates")]),
                              (right, [(self._credentials_tab, "Credentials"), (self._ffmpeg_tab, "FFmpeg"),
                                       (self._ocr_tab, "Subtitle OCR"), (self._opensubs_tab, "OpenSubtitles"),
                                       (self._metadata_tab, "OMDb"), (self._bunny_tab, "Bunny.net")])):
            for build, name in builders:
                out.append((build(), name))
                tick()
        for widget, name in left + right:
            tabs.addTab(self._scrolling(widget), name)
            tick()
        tabs.tabBar().hide()                      # replaced by the split header below
        # the update-badge toggle is in General and in Updates: one setting, two boxes
        self.notify_updates.toggled.connect(self.notify_updates2.setChecked)
        self.notify_updates2.toggled.connect(self.notify_updates.setChecked)
        self._check_tools()

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(2)
        self._section_btns: list[QPushButton] = []
        group = QButtonGroup(self)
        group.setExclusive(True)
        for i, (_w, name) in enumerate(left + right):
            if i == len(left):
                header.addStretch(1)
            if name == "Updates":                # holds the "update waiting" badge
                b = theme.NavButton(name, "SectionTab")
                self._update_badge = theme.TabBadge(16)
                b.add_badge(self._update_badge)
            else:
                b = QPushButton(name)
            if name == "Credentials":            # the familiar key, left of its name
                b.setIcon(theme.key_icon(theme.MUTED))
                b.setIconSize(QSize(15, 15))
            b.setObjectName("SectionTab")
            b.setProperty("group", "app" if i < len(left) else "tool")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            b.clicked.connect(lambda _=False, i=i: tabs.setCurrentIndex(i))
            group.addButton(b)
            header.addWidget(b)
            self._section_btns.append(b)
        self._section_group = group
        tabs.currentChanged.connect(lambda i: self._section_btns[i].setChecked(True) if 0 <= i < len(
            self._section_btns) else None)
        tabs.currentChanged.connect(lambda _i: self._remind_import())
        self._section_btns[0].setChecked(True)
        self._section_names = [name for _w, name in left + right]

        bar = QHBoxLayout()
        bar.setContentsMargins(4, 0, 4, 0)
        bar.setSpacing(8)
        self.status = QLabel("")
        self.status.setObjectName("Muted")
        bar.addWidget(self.status, 1)
        self.discard_btn = QPushButton("Discard changes")
        self.discard_btn.setToolTip("Put every field back to the saved settings")
        self.discard_btn.clicked.connect(self.reject)
        self.save_btn = QPushButton("Save settings")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setMinimumWidth(150)
        self.save_btn.clicked.connect(self._save)
        bar.addWidget(self.discard_btn)
        bar.addWidget(self.save_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 12, 0, 12)
        lay.setSpacing(10)
        lay.addLayout(header)
        lay.addWidget(tabs, 1)
        lay.addLayout(bar)
        for b in self.findChildren(QPushButton):        # icon + text: even room around the icon
            theme.balance_icon(b)
        self._baseline = self._snapshot()
        self.discard_btn.setEnabled(False)
        from PySide6.QtCore import QTimer
        self._watch = QTimer(self)                 # cheap "unsaved changes" indicator
        self._watch.setInterval(700)
        self._watch.timeout.connect(self._update_status)   # runs only while the page is shown

    def set_duplicate_pref(self, key: str, value: str):
        """A duplicate dialog's "Always" changed this setting: show it here too (so saving the page
        later doesn't put the old value back), without making the page look edited."""
        combo = getattr(self, "dup_combos", {}).get(key)
        if combo is None:
            return
        was_dirty = self.is_dirty()
        self.s[key] = value
        i = combo.findData(value)
        if i >= 0:
            combo.setCurrentIndex(i)
        if not was_dirty:
            self._baseline = self._snapshot()

    def set_section_states(self, states: dict, shield: bool = False):
        """Colour the tool / service tabs like their pills in the top bar (``states``: tab name ->
        pill kind "copy" / "warn" / "error"); Bunny.net gets a shield when its account API key works."""
        for name, b in zip(self._section_names, self._section_btns):
            if b.property("group") != "tool":
                continue
            state = states.get(name, "")
            if b.property("state") != state:
                b.setProperty("state", state)
                b.style().unpolish(b)
                b.style().polish(b)
            if name == "Bunny.net":
                _TabShield.set(b, shield)

    # ------------------------------------------------------------------ Credentials
    CRED_ROWS = (("ACCOUNTS", ("Bunny.net", "OMDb", "OpenSubtitles")), ("PACKAGES", ("FFmpeg", "Subtitle OCR")))
    DOT = {"ok": "#5fd17a", "missing": "#f2c14e", "error": "#f0565a"}

    def _credentials_tab(self) -> QWidget:
        """Every account and package in one place (the status dot in the top bar opens this)."""
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(*TAB_MARGINS)
        v.setSpacing(10)
        intro = QLabel("Everything the app needs, in one place. Import a key file (or drop one onto the "
                       "window like a movie) to fill in logins; export one to move them to another PC.")
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        v.addWidget(intro)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        for text, icon, sig in (("Import Key…", theme.key_icon(theme.TEXT), self.import_key),
                                ("Export key file…", theme.key_icon(theme.MUTED), self.export_key),
                                ("Install packages", theme.package_icon(theme.TEXT), self.install_packages)):
            b = QPushButton(text)
            b.setIcon(icon)
            b.clicked.connect(sig.emit)
            btns.addWidget(b)
            if text.startswith("Install"):
                self.cred_install_btn = b
            elif text.startswith("Import"):
                self.cred_import_btn = b
        btns.addStretch(1)
        v.addLayout(btns)
        self.cred_rows = {}
        for title, names in self.CRED_ROWS:
            v.addSpacing(6)
            v.addWidget(_section_label(title))
            for name in names:
                row = QHBoxLayout()
                row.setSpacing(10)
                dot = QLabel("●")
                dot.setFixedWidth(16)
                lab = QLabel(f"<b>{name}</b>")
                lab.setFixedWidth(130)
                txt = QLabel("")
                txt.setObjectName("Muted")
                txt.setWordWrap(True)
                go = QPushButton("Set up  ›")
                go.setObjectName("Flat")
                go.clicked.connect(lambda _=False, n=name: self.show_tab(n))
                row.addWidget(dot)
                row.addWidget(lab)
                row.addWidget(txt, 1)
                row.addWidget(go)
                v.addLayout(row)
                self.cred_rows[name] = (dot, txt, go)
        v.addStretch(1)
        return w

    CRED_KEYS = ("Bunny.net", "OMDb", "OpenSubtitles")   # the logins a key file holds

    def _remind_import(self):
        """On the Credentials section with logins missing or failing: pulse Import Key a few times.
        (Bunny.net counts as set once its storage login works; its optional account API key, the
        shield, doesn't matter here.)"""
        btn = getattr(self, "cred_import_btn", None)
        if btn is None or not self.isVisible() or not getattr(self, "_creds_missing", False):
            return
        if self._section_names[self.tabs.currentIndex()] != "Credentials":
            return
        QTimer.singleShot(120, lambda: btn.isVisible() and theme.pulse(btn))

    def set_credentials_status(self, status: dict):
        """``status``: name -> (state "ok" / "missing" / "error", text), from the main window."""
        self._creds_missing = any(status.get(n, ("missing",))[0] != "ok" for n in self.CRED_KEYS)
        for name, (dot, txt, go) in getattr(self, "cred_rows", {}).items():
            state, text = status.get(name, ("missing", ""))
            dot.setStyleSheet(f"color: {self.DOT.get(state, self.DOT['missing'])}; font-size: 13pt;")
            txt.setText(text)
            go.setText("Open  ›" if state == "ok" else "Set up  ›")
        pk = [n for n in ("FFmpeg", "Subtitle OCR") if status.get(n, ("ok",))[0] != "ok"]
        if hasattr(self, "cred_install_btn"):
            self.cred_install_btn.setEnabled(bool(pk))
            self.cred_install_btn.setToolTip("Installs " + " and ".join(pk) if pk else "Everything is installed")
        overall = "error" if status.get("Bunny.net", ("ok",))[0] != "ok" else \
            "warn" if any(v[0] != "ok" for v in status.values()) else "copy"
        for n, b in zip(self._section_names, self._section_btns):
            if n == "Credentials" and b.property("state") != overall:
                b.setProperty("state", overall)
                b.style().unpolish(b)
                b.style().polish(b)

    # ------------------------------------------------------------------ Updates
    def _updates_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(*TAB_MARGINS)
        v.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(10)
        from . import updater as _upd
        ver = QLabel(f"V4C Movie Master <b>{_upd.version_label()}</b>")
        ver.setToolTip(_upd.build_tooltip())
        ver.setTextFormat(Qt.TextFormat.RichText)
        top.addWidget(ver)
        top.addStretch(1)
        self.update_btn = QPushButton("Check for updates")
        self.update_btn.setMinimumWidth(170)
        self.update_btn.clicked.connect(self._update_btn_clicked)
        top.addWidget(self.update_btn)
        v.addLayout(top)
        self.update_status = QLabel("")
        self.update_status.setObjectName("Muted")
        self.update_status.setWordWrap(True)
        self.update_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(self.update_status)
        self.notify_updates2 = QCheckBox("Show a badge on the Settings tab when an update is waiting")
        self.notify_updates2.setToolTip("The same setting as in General: the up-arrow badge while an update "
                                        "is waiting.")
        self.notify_updates2.setChecked(self.s.get("notify_updates", True))
        v.addWidget(self.notify_updates2)
        self.update_prompt = QCheckBox("Ask me when an update is available")
        self.update_prompt.setToolTip("When a new version is out, a popup offers to update and restart the app "
                                      "(once per version, and only while nothing is running). It never updates "
                                      "without asking.")
        self.update_prompt.setChecked(self.s.get("update_prompt", True))
        v.addWidget(self.update_prompt)
        v.addWidget(_section_label("CHANGELOG"))
        from PySide6.QtWidgets import QTextBrowser
        self.changelog = QTextBrowser()
        self.changelog.setOpenExternalLinks(True)
        self.changelog.setObjectName("Changelog")
        self.changelog.setFrameShape(QFrame.Shape.NoFrame)
        self.changelog.setStyleSheet("QTextBrowser#Changelog { background: transparent; }")
        v.addWidget(self.changelog, 1)
        self._update_info = None
        self.show_update(None)
        return w

    def _update_btn_clicked(self):
        info = self._update_info
        if info is not None and info.available:
            self.update_install.emit()
        else:
            self.update_check.emit()

    def set_update_busy(self, text: str):
        self.update_btn.setEnabled(False)
        self.update_status.setText(text)

    def show_update(self, info, checked_at: str = "", pending: dict | None = None):
        """``info``: an updater.UpdateInfo from a check (None = not checked in this session);
        ``pending``: the update found earlier and not installed yet ({"version", "sha"})."""
        from . import __version__, updater
        self._update_info = info
        self.update_btn.setEnabled(True)
        new_text = ""
        if info is not None and not info.supported:
            self.update_btn.setText("Check for updates")
            self.update_btn.setEnabled(False)
            status = info.note
        elif info is not None and info.error:
            self.update_btn.setText("Check for updates")
            status = f"Couldn't check for updates: {info.error}"
        elif info is not None and info.available:
            self.update_btn.setText("Update and restart…")
            what = f"Version {info.remote_version}" if info.remote_version and \
                updater.version_tuple(info.remote_version) > updater.version_tuple(__version__) else "An update"
            status = (f"{what} is available ({info.behind} change{'s' if info.behind != 1 else ''} "
                      f"since this copy).")
            new_text = info.remote_changelog
        elif info is not None:
            self.update_btn.setText("Check for updates")
            status = "You're up to date." + (f" Checked {checked_at}." if checked_at else "")
        else:
            self.update_btn.setText("Check for updates")
            pv = (pending or {}).get("version") or ""
            status = (f"An update{(' to ' + pv) if pv else ''} is waiting. Press Check for updates to "
                      "see what's new." if pending else "Not checked yet.")
        self.update_status.setText(status)
        self.changelog.setHtml(self._changelog_html(new_text))

    @staticmethod
    def _changelog_html(remote_text: str = "") -> str:
        """The changelog (GitHub's newer one when an update is available), newest first; versions
        newer than this copy are marked New."""
        import html
        import re as _re
        from . import __version__, updater
        mine = updater.version_tuple(__version__)
        releases = updater.parse_changelog(remote_text) or updater.parse_changelog(updater.local_changelog())
        if not releases:
            return f"<p style='color:{theme.MUTED}'>No changelog found.</p>"
        out = []
        for r in releases:
            new = updater.version_tuple(r.version) > mine
            tag = (f" <span style='color:{theme.ACCENT}; font-weight:600'>&nbsp;New</span>" if new else "")
            here = (f" <span style='color:{theme.MUTED}'>&nbsp;(this copy)</span>"
                    if updater.version_tuple(r.version) == mine else "")
            date = f" <span style='color:{theme.MUTED}; font-weight:400'>· {html.escape(r.date)}</span>" if r.date else ""
            out.append(f"<h3 style='margin:14px 0 4px 0'>{html.escape(r.version)}{date}{tag}{here}</h3><ul style='margin-top:0'>")
            for it in r.items:
                t = html.escape(it)
                t = _re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
                out.append(f"<li style='margin-bottom:4px'>{t}</li>")
            out.append("</ul>")
        return "".join(out)

    def set_update_badge(self, on: bool, tip: str = ""):
        if on:
            self._update_badge.set_update(tip)
        else:
            self._update_badge.clear()

    def showEvent(self, e):
        super().showEvent(e)
        self._watch.start()
        self._remind_import()                  # opened straight onto Credentials

    def hideEvent(self, e):
        self._watch.stop()
        super().hideEvent(e)

    @staticmethod
    def _scrolling(widget: QWidget) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        sa.setWidget(widget)
        return sa

    # ------------------------------------------------------------------ unsaved changes
    def _snapshot(self) -> str:
        return json.dumps(self._collect(), sort_keys=True, default=str)

    def is_dirty(self) -> bool:
        try:
            return self._snapshot() != self._baseline
        except Exception:
            return False

    def _update_status(self):
        dirty = self.is_dirty()
        if dirty:
            self.status.setText("Unsaved changes")
        elif self.status.text() == "Unsaved changes":
            self.status.setText("")
        self.discard_btn.setEnabled(dirty)

    def mark_saved(self):
        self._baseline = self._snapshot()
        self.status.setText("Saved ✔")
        self.discard_btn.setEnabled(False)

    # QDialog-style API (kept so callers and tests read the same)
    def accept(self):
        self.result_settings = self.result_settings or self._collect()
        self.saved.emit(self.result_settings)

    def reject(self):
        self.discarded.emit()

    def _redact(self, text: str) -> str:
        from .vault import redact
        return redact(text, [self.omdb_key.text(), self.os_key.text(), self.os_pw.text(), self.zone_pw.text(),
                             self.bunny_api.text()])

    def show_tab(self, name: str):
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == name:
                self.tabs.setCurrentIndex(i)
                return

    # ------------------------------------------------------------------ General
    def _ffmpeg_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(*TAB_MARGINS)
        f.setVerticalSpacing(10)
        self.ffmpeg = QLineEdit(self.s.get("ffmpeg_path", ""))
        self.ffmpeg.setPlaceholderText("auto-detect (next to the app, then PATH)")
        self.ffprobe = QLineEdit(self.s.get("ffprobe_path", ""))
        self.ffprobe.setPlaceholderText("auto-detect (next to the app, then PATH)")
        from .desktop import exe_filter as _exe_filter
        exe_filter = _exe_filter()
        f.addRow("ffmpeg:", _browse_row(self.ffmpeg, lambda: self._pick_file(self.ffmpeg, exe_filter)))
        f.addRow("ffprobe:", _browse_row(self.ffprobe, lambda: self._pick_file(self.ffprobe, exe_filter)))
        self.tool_status = QLabel()
        self.tool_status.setWordWrap(True)
        detect = QPushButton("Check tools")
        detect.clicked.connect(self._check_tools)
        f.addRow(detect, self.tool_status)
        get = QPushButton("Download / update ffmpeg")
        get.setToolTip("Downloads the latest ffmpeg + ffprobe build for this app (~90 MB)")
        get.clicked.connect(self._download_ffmpeg)
        f.addRow("", get)
        note = QLabel("ffmpeg does the encoding and ffprobe reads the source files. Leave the paths empty to use "
                      "the copy downloaded from inside the app, then one in ffmpeg\\bin next to the app, then PATH. "
                      "A path here overrides them all.")
        note.setWordWrap(True)
        note.setObjectName("Faint")
        f.addRow("", note)
        return w

    def _general_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(*TAB_MARGINS)
        f.setVerticalSpacing(10)
        self.output_dir = QLineEdit(self.s.get("output_dir", ""))
        f.addRow("Local output folder:", _browse_row(self.output_dir, self._pick_dir))
        self.auto_start = QCheckBox("Start the queue as soon as dropped files are analyzed (skip reviewing the preview)")
        self.auto_start.setChecked(self.s.get("auto_start", True))
        f.addRow("", self.auto_start)
        self.encrypt_encode = QCheckBox("Encrypt Filename: vowel-less file names for encoded movies and uploads")
        self.encrypt_encode.setToolTip("e.g. nght_f_th_lvng_dd_1968_1080p.mp4: lowercase, underscores for spaces\n"
                                       "(folder, videos, subtitles and JSON alike).\n"
                                       "Only the file names change: the title in the metadata and manifest stays "
                                       "complete. Applies to the files saved on this PC and to the names they're "
                                       "uploaded under.")
        self.encrypt_encode.setChecked(bool(self.s.get("shrink_filename_encode", True)))
        f.addRow("", self.encrypt_encode)
        self.delete_local = QCheckBox("Delete local encoded video/subtitle files after a successful upload")
        self.delete_local.setChecked(self.s.get("delete_local_after_upload", False))
        f.addRow("", self.delete_local)
        self.clear_trash = QCheckBox("Clear the Trash Cache when closing the app (deletes finished movies' files "
                                     "from this PC, never from the server)")
        self.clear_trash.setChecked(bool(self.s.get("clear_trash_on_close", False)))
        f.addRow("", self.clear_trash)
        self.trash_auto = QSpinBox()
        self.trash_auto.setRange(0, 99)
        self.trash_auto.setSpecialValueText("Never")
        self.trash_auto.setValue(int(self.s.get("trash_auto_clear", 3)))
        self.trash_auto.setMaximumWidth(90)
        f.addRow("Auto-clear the Trash Cache over:", _hinted(self.trash_auto,
                 "When a finished movie makes the Trash Cache hold more than this many, its files are deleted from "
                 "this PC automatically (never from the server). Never = only when you clear it."))
        self.gpu_accel = QCheckBox("GPU Acceleration: Fast and Turbo encoding use NVENC when this PC has an "
                                   "NVIDIA GPU")
        self.gpu_accel.setToolTip("Much quicker encodes on the graphics card. Slow always uses x264 on the "
                                  "CPU for the best quality.\nWithout an NVIDIA GPU this does nothing.")
        self.gpu_accel.setChecked(bool(self.s.get("gpu_acceleration", True)))
        f.addRow("", self.gpu_accel)
        self.speed_mb = QCheckBox("Show upload speed in megabytes per second (MB/s) instead of megabits (Mbps)")
        self.speed_mb.setChecked(self.s.get("speed_in_megabytes", False))
        f.addRow("", self.speed_mb)
        self.notify_updates = QCheckBox("Show a badge on the Settings tab when an update is waiting")
        self.notify_updates.setToolTip("The same setting as in Updates: the up-arrow badge while an update is "
                                       "waiting. (Settings → Updates also has \"Ask me when an update is available\".)")
        self.notify_updates.setChecked(self.s.get("notify_updates", True))
        f.addRow("", self.notify_updates)
        # duplicates: what to do without asking (the duplicate dialog's "Always" boxes set these too)
        from .naming_dialogs import DUP_CHOICES
        self.dup_combos = {}
        for key, label, hint in (
                ("duplicate_encode", "Movie already encoded:",
                 "When a movie's output folder already holds an encoded movie (or another queued movie "
                 "writes there): ask, skip it, overwrite it, or save it as a copy (\"Title Year (2)\")."),
                ("duplicate_upload", "Movie already on server:",
                 "When a movie's folder already exists on the server: ask, skip it, overwrite its files, "
                 "or upload it as a copy (\"title-year-2\").")):
            combo = QComboBox()
            for k, text in DUP_CHOICES.items():
                combo.addItem(text, k)
            i = combo.findData(self.s.get(key, "ask"))
            combo.setCurrentIndex(max(0, i))
            self.dup_combos[key] = combo
            f.addRow(label, _hinted(combo, hint))

        f.addRow(_section_label("CREDENTIALS"))
        exp = QPushButton("Export key file…")
        exp.setIcon(theme.key_icon(theme.MUTED))
        exp.clicked.connect(lambda: self.export_key.emit())
        f.addRow("All-in-one key:", _hinted(exp, "Packs your Bunny.net, OMDb and OpenSubtitles logins (any or all, "
                                            "current or saved) into one encrypted .v4ckey file. Import it with "
                                            "Import Key, or drop it onto the window."))
        f.addRow(_section_label("SUBTITLES"))
        self.extract_subs = QCheckBox("Extract embedded subtitles and convert them to .vtt")
        self.extract_subs.setChecked(self.s.get("extract_subtitles", True))
        f.addRow("", self.extract_subs)
        self.sidecar_subs = QCheckBox("Also convert subtitle files next to the movie (Movie.en.srt, Movie.sup, …)")
        self.sidecar_subs.setChecked(self.s.get("include_sidecar_subtitles", True))
        f.addRow("", self.sidecar_subs)
        self.max_subs = QSpinBox()
        self.max_subs.setRange(0, 20)
        self.max_subs.setValue(int(self.s.get("max_auto_subtitles", 3)))
        self.max_subs.setMaximumWidth(90)
        f.addRow("Subtitles added automatically:", _hinted(self.max_subs,
                 "A new movie gets at most this many subtitle tracks: the main one (full subtitles in your "
                 "preferred language) first, then the file's default, then the rest. The others stay "
                 "available under + Add subtitle stream. 0 = none."))

        f.addRow(_section_label("AUDIO"))
        self.audio_lang = QLineEdit(self.s.get("preferred_audio_language", ""))
        self.audio_lang.setPlaceholderText("e.g. eng. Empty = the file's default audio track")
        f.addRow("Preferred audio language:", self.audio_lang)

        f.addRow(_section_label("RESET"))
        clear = QPushButton("Clear Local Save Data…")
        clear.setObjectName("Danger")
        clear.clicked.connect(lambda: self.clear_data.emit())
        f.addRow("", _hinted(clear, "Back to a fresh install: removes every setting, saved login, credential, "
                                    "custom theme and preset from this PC, then restarts the app. Your encoded "
                                    "movies and the server are not touched."))
        return w

    def _ocr_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(*TAB_MARGINS)
        f.setVerticalSpacing(10)
        self.ocr_subs = QCheckBox("OCR picture subtitles (Blu-ray PGS / .sup, DVD VobSub / .idx+.sub) into .vtt")
        self.ocr_subs.setChecked(self.s.get("ocr_picture_subtitles", True))
        f.addRow("", self.ocr_subs)
        self.tesseract = QLineEdit(self.s.get("tesseract_path", ""))
        self.tesseract.setPlaceholderText("auto-detect (C:\\Program Files\\Tesseract-OCR, next to the app, PATH)")
        f.addRow("Tesseract OCR:", _browse_row(self.tesseract,
                                               lambda: self._pick_file(self.tesseract, desktop.exe_filter())))
        self.tess_status = QLabel()
        self.tess_status.setWordWrap(True)
        self.tess_status.setOpenExternalLinks(True)
        f.addRow("", self.tess_status)
        ocr_btns = QHBoxLayout()
        ocr_btns.setSpacing(6)
        get_ocr = QPushButton("Install / update Tesseract")
        get_ocr.setToolTip("Download Tesseract OCR and set it up for this app (~50 MB, Windows)")
        get_ocr.clicked.connect(self._install_tesseract)
        add_lang = QPushButton("Add OCR languages…")
        add_lang.setToolTip("Download language files so subtitles in other languages are read correctly")
        add_lang.clicked.connect(self._add_ocr_languages)
        ocr_btns.addWidget(get_ocr, 1)
        ocr_btns.addWidget(add_lang, 1)
        f.addRow("", ocr_btns)
        check = QPushButton("Check again")
        check.clicked.connect(self._check_tools)
        f.addRow("", check)
        note = QLabel("Tesseract reads Blu-ray and DVD picture subtitles. It's set up by unpacking it into the app's "
                      "folder (no installer, no admin prompt), and a language a track needs is downloaded "
                      "automatically. Text subtitles (SRT, ASS) never need it.")
        note.setWordWrap(True)
        note.setObjectName("Faint")
        f.addRow("", note)
        return w

    def _pick_file(self, edit: QLineEdit, flt: str):
        path, _ = QFileDialog.getOpenFileName(self, "Select file", edit.text(), flt)
        if path:
            edit.setText(path)
            self._check_tools()

    def _install_tesseract(self):
        from .ffmpeg_dialog import install_tesseract
        if install_tesseract(self):
            self.tesseract.clear()          # use the freshly installed copy
            self._check_tools()
            self._notify_ocr()

    def _add_ocr_languages(self):
        from .ffmpeg_dialog import add_ocr_languages
        t = bs.find_tesseract(self.tesseract.text().strip())
        if not t:
            QMessageBox.information(self, "OCR languages", "Install Tesseract first.")
            return
        if add_ocr_languages(self, t):
            self._check_tools()
            self._notify_ocr()

    def _notify_ocr(self):
        win = self.parent()
        if win is not None and hasattr(win, "ocr_changed"):
            win.ocr_changed()

    def _download_ffmpeg(self):
        from .ffmpeg_dialog import download_ffmpeg
        if download_ffmpeg(self):
            # a freshly downloaded copy should win over stale custom paths
            self.ffmpeg.clear()
            self.ffprobe.clear()
            self._check_tools()

    def _pick_dir(self):
        path = QFileDialog.getExistingDirectory(self, "Select output folder", self.output_dir.text())
        if path:
            self.output_dir.setText(path)

    def _check_tools(self):
        """Look for ffmpeg/ffprobe/Tesseract in the background (it starts programs, which is slow on
        Windows) and fill in the status lines when done."""
        import threading
        ff_paths = (self.ffmpeg.text().strip(), self.ffprobe.text().strip()) if hasattr(self, "tool_status") else None
        tess_path = self.tesseract.text().strip() if hasattr(self, "tess_status") else None
        if ff_paths is not None:
            self.tool_status.setText(f"<span style='color:{theme.MUTED}'>Checking…</span>")
        if tess_path is not None:
            self.tess_status.setText(f"<span style='color:{theme.MUTED}'>Checking…</span>")
        self._check_id = getattr(self, "_check_id", 0) + 1
        req = self._check_id

        def work():
            res = {}
            if ff_paths is not None:
                res["ff"] = (ff.find_tool("ffmpeg", ff_paths[0]), ff.find_tool("ffprobe", ff_paths[1]))
            if tess_path is not None:
                tess = bs.find_tesseract(tess_path)
                res["tess"] = (tess, sorted(bs.tesseract_languages(tess) - {"osd"}) if tess else [])
            self._tools_checked.emit(req, res)
        threading.Thread(target=work, daemon=True, name="check-tools").start()

    def _show_tools(self, req: int, res: dict):
        if req != getattr(self, "_check_id", 0):
            return                                   # an older check finishing late
        ok = f"<span style='color:{theme.PILLS['copy'][0]}'>✔ {{}}</span>"
        bad = f"<span style='color:{theme.DANGER_TEXT}'>✘ {{}} not found</span>"
        if "ff" in res:
            a, b = res["ff"]
            self.tool_status.setText("<br>".join([ok.format(a) if a else bad.format("ffmpeg"),
                                                  ok.format(b) if b else bad.format("ffprobe")]))
        if "tess" in res:
            tess, langs = res["tess"]
            if tess:
                self.tess_status.setText(ok.format(tess) + f"<br><span style='color:{theme.MUTED}'>OCR languages: "
                                         f"{', '.join(langs) or 'none'}</span>")
            else:
                self.tess_status.setText(bad.format("Tesseract") + " - needed only for picture subtitles. "
                                         "Click Install / update Tesseract below.")

    # ------------------------------------------------------------------ Presets
    def _presets_tab(self) -> QWidget:
        w = QWidget()
        outer = QHBoxLayout(w)
        outer.setContentsMargins(*TAB_MARGINS)
        outer.setSpacing(18)

        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(_section_label("PRESETS"))
        self.preset_list = QListWidget()
        self.preset_list.setObjectName("Plain")
        self.preset_list.setMinimumWidth(260)
        self.preset_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.preset_list.setWordWrap(True)
        self.preset_list.currentRowChanged.connect(self._preset_selected)
        left.addWidget(self.preset_list, 1)
        for text, fn in (("Add", self._preset_add), ("Duplicate", self._preset_dup),
                         ("Rename", self._preset_rename), ("Delete", self._preset_delete),
                         ("Restore built-in presets", self._preset_restore)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            left.addWidget(b)
        outer.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(6)
        help_ = QLabel(
            "Every output is .mp4 · H.264 · constant frame rate · AAC. Video and audio are always "
            "re-encoded at the bitrates (or Constant Quality RF) below, even when the source already matches. "
            "The Encode speed (Slow / Fast / Turbo) still sets how hard the encoder works, for either. Each movie can still "
            "add, remove or tweak streams in its preview.")
        help_.setWordWrap(True)
        help_.setStyleSheet(f"color: {theme.mix(theme.FAINT, theme.MUTED, 0.3)}; font-size: 8.5pt;")
        # Subtitle tracks: off for presets like Basic (one stream, no subtitles); shown so it's never a
        # hidden flag that a copied or edited preset carries along unnoticed.
        self.preset_subs = QCheckBox("Subtitle tracks: convert the movie's subtitles (in it, next to it, "
                                     "or downloaded) to .vtt")
        self.preset_subs.setToolTip("Off: movies with this preset get no subtitle tracks unless you add "
                                    "one in the preview (their cards show a red \"no subs\").")
        right.addWidget(self.preset_subs)
        self.v_edits = []
        self.v2_on = QCheckBox("Second version")
        self.v2_on.setToolTip("Untick for a preset with one video stream (like Basic)")
        for i in range(2):
            right.addSpacing(8 if i == 0 else 14)
            if i == 0:
                right.addWidget(_section_label("VERSION 1"))
            else:
                hdr = QHBoxLayout()
                hdr.setSpacing(10)
                hdr.addWidget(_section_label("VERSION 2"))
                hdr.addWidget(self.v2_on)
                hdr.addStretch(1)
                right.addLayout(hdr)
            box = QWidget()
            box.setObjectName("Hinted")           # transparent: the panel colour shows, like other tabs
            g = QGridLayout(box)
            g.setContentsMargins(0, 2, 0, 0)
            g.setHorizontalSpacing(10)
            g.setVerticalSpacing(7)
            e = {
                "label": QLineEdit(), "suffix": QLineEdit(),
                "max_width": _spin(320, 7680, 2), "max_height": _spin(240, 4320, 2),
                "encoder": QComboBox(), "two_pass": QCheckBox("Two-pass"),
                "video_bitrate_kbps": _spin(100, 100000, 100, " kbps"),
                "rate_mode": QComboBox(), "rf": _spin(enc.RF_MIN, enc.RF_MAX, 1),
                "audio_bitrate_kbps": _choice(enc.audio_bitrate_items()),
                "audio_channels": _choice([(t, k) for k, t in enc.CHANNEL_CHOICES.items()]),
                "extra_video_args": QLineEdit(),
                "_target": QLabel(),
            }
            e["encoder"].addItem("x264 (CPU)", "libx264")
            e["encoder"].addItem("NVENC (NVIDIA GPU)", "h264_nvenc")
            e["encoder"].setToolTip("x264: best quality per bitrate, slower. NVENC: much faster on an NVIDIA GPU.")
            e["rate_mode"].addItem("Bitrate (VBR)", "vbr")
            e["rate_mode"].addItem("Constant Quality (RF)", "cq")
            e["rate_mode"].setToolTip("Bitrate: a target bitrate, so predictable file sizes (two-pass on Slow).\n"
                                      "Constant Quality: an RF, the same look all through; the size follows the "
                                      "movie. One pass on every speed (x264 CRF, or NVENC CQ on Fast/Turbo).")
            e["rf"].setPrefix("RF ")
            e["rf"].setToolTip("Constant Quality: lower looks better and makes a bigger file (HandBrake's RF). "
                               f"{enc.RF_DEFAULT}-23 suits most movies.")
            e["extra_video_args"].setPlaceholderText("optional, e.g. -tune film")
            e["_target"].setStyleSheet(f"color: {theme.MUTED}")
            res = QHBoxLayout()
            res.setSpacing(8)
            res.addWidget(e["max_width"])
            res.addWidget(QLabel("×"))
            res.addWidget(e["max_height"])
            res.addStretch(1)
            enc_row = QHBoxLayout()
            enc_row.setSpacing(8)
            enc_row.addWidget(e["encoder"])
            enc_row.addWidget(e["two_pass"])
            enc_row.addStretch(1)
            r = 0
            for text, field in (("Label:", e["label"]), ("File suffix:", e["suffix"])):
                g.addWidget(QLabel(text), r, 0)
                g.addWidget(field, r, 1, 1, 3)
                r += 1
            g.addWidget(QLabel("Max resolution:"), r, 0)
            g.addLayout(res, r, 1, 1, 3)
            r += 1
            g.addWidget(QLabel("Video encoder:"), r, 0)
            g.addLayout(enc_row, r, 1, 1, 3)
            r += 1
            rate_row = QHBoxLayout()
            rate_row.setSpacing(8)
            rate_row.addWidget(e["rate_mode"])
            rate_row.addWidget(e["rf"])
            rate_row.addStretch(1)
            g.addWidget(QLabel("Rate control:"), r, 0)
            g.addLayout(rate_row, r, 1, 1, 3)
            r += 1
            g.addWidget(QLabel("Video bitrate:"), r, 0)
            g.addWidget(e["video_bitrate_kbps"], r, 1)
            g.addWidget(QLabel("AAC audio:"), r, 2)
            ab = QHBoxLayout()
            ab.setSpacing(8)
            e["audio_bitrate_kbps"].setMinimumWidth(110)
            e["audio_channels"].setMinimumWidth(165)
            ab.addWidget(e["audio_bitrate_kbps"])
            ab.addWidget(e["audio_channels"], 1)
            g.addLayout(ab, r, 3)
            r += 1
            g.addWidget(e["_target"], r, 1, 1, 3)
            r += 1
            g.addWidget(QLabel("Extra x264/NVENC args:"), r, 0)
            g.addWidget(e["extra_video_args"], r, 1, 1, 3)
            e["video_bitrate_kbps"].valueChanged.connect(lambda _=0, e=e: self._update_size_labels(e))
            e["rate_mode"].currentIndexChanged.connect(lambda _=0, e=e: self._update_size_labels(e))
            e["audio_bitrate_kbps"].currentIndexChanged.connect(lambda _=0, e=e: self._update_size_labels(e))
            right.addWidget(box)
            e["_box"] = box
            self.v_edits.append(e)
        self.v2_on.toggled.connect(lambda on: self.v_edits[1]["_box"].setEnabled(on))
        right.addSpacing(6)
        right.addWidget(help_)
        right.addStretch(1)
        outer.addLayout(right, 3)

        self._refresh_preset_list(self.s.get("active_preset"))
        return w

    @staticmethod
    def _update_size_labels(e: dict):
        def size(kbps):
            return f"{kbps_to_gib(kbps, 3600):.2f} GiB/hour · {kbps_to_gib(kbps, 7200):.2f} GiB per 2 h movie"
        cq = e["rate_mode"].currentData() == "cq"
        e["rf"].setEnabled(cq)
        e["two_pass"].setVisible(not cq)               # Constant Quality is always one pass
        e["two_pass"].setToolTip("Two passes (on Slow): the bitrate spent where the movie needs it")
        e["video_bitrate_kbps"].setEnabled(not cq)
        if cq:
            e["_target"].setText("Encoded size: follows the movie (Constant Quality)")
            return
        target = e["video_bitrate_kbps"].value() + int(e["audio_bitrate_kbps"].currentData() or 0)
        e["_target"].setText(f"Encoded size: {target} kbps total = {size(target)}")

    def _refresh_preset_list(self, select_name=None):
        self._current_preset = -1
        self.preset_list.blockSignals(True)
        self.preset_list.clear()
        for p in self.presets:
            self.preset_list.addItem(p["name"])
        self.preset_list.blockSignals(False)
        idx = next((i for i, p in enumerate(self.presets) if p["name"] == select_name), 0)
        self.preset_list.setCurrentRow(idx)
        self._preset_selected(idx)

    def _store_current_preset(self):
        i = self._current_preset
        if 0 <= i < len(self.presets):
            versions = []
            for n, e in enumerate(self.v_edits):
                if n == 1 and not self.v2_on.isChecked():
                    break                          # a one-stream preset stays one stream
                label = e["label"].text().strip() or "version"
                versions.append({
                    "label": label,
                    "suffix": e["suffix"].text().strip() or label,
                    "max_width": e["max_width"].value(), "max_height": e["max_height"].value(),
                    "encoder": e["encoder"].currentData(),
                    "two_pass": e["two_pass"].isChecked(),
                    "rate_mode": e["rate_mode"].currentData(),
                    "rf": e["rf"].value(),
                    "video_bitrate_kbps": e["video_bitrate_kbps"].value(),
                    "audio_bitrate_kbps": int(e["audio_bitrate_kbps"].currentData()),
                    "audio_channels": int(e["audio_channels"].currentData()),
                    "extra_video_args": e["extra_video_args"].text().strip(),
                })
            self.presets[i]["versions"] = versions
            if self.preset_subs.isChecked():
                self.presets[i].pop("subtitles", None)
            else:
                self.presets[i]["subtitles"] = False

    def _preset_selected(self, row: int):
        self._store_current_preset()
        self._current_preset = row
        if not (0 <= row < len(self.presets)):
            return
        versions = self.presets[row]["versions"]
        self.preset_subs.setChecked(self.presets[row].get("subtitles", True) is not False)
        self.v2_on.setChecked(len(versions) > 1)
        self.v_edits[1]["_box"].setEnabled(len(versions) > 1)
        for i, e in enumerate(self.v_edits):
            v = {**DEFAULT_PRESETS[0]["versions"][i], **(versions[i] if i < len(versions) else {})}
            e["label"].setText(v["label"])
            e["suffix"].setText(v["suffix"])
            e["max_width"].setValue(int(v["max_width"]))
            e["max_height"].setValue(int(v["max_height"]))
            e["encoder"].setCurrentIndex(max(0, e["encoder"].findData(v["encoder"])))
            e["two_pass"].setChecked(bool(v["two_pass"]))
            e["rate_mode"].setCurrentIndex(max(0, e["rate_mode"].findData(v.get("rate_mode", "vbr"))))
            e["rf"].setValue(enc.stream_rf(v))
            e["video_bitrate_kbps"].setValue(int(v["video_bitrate_kbps"]))
            _select(e["audio_bitrate_kbps"], int(v["audio_bitrate_kbps"]),
                    lambda val: (f"{val} kbps", val))
            _select(e["audio_channels"], int(v["audio_channels"]),
                    lambda val: (enc.CHANNEL_CHOICES.get(val, f"{val} ch"), val))
            e["extra_video_args"].setText(v.get("extra_video_args", ""))
            self._update_size_labels(e)

    def _unique_name(self, base: str) -> str:
        names = {p["name"] for p in self.presets}
        name, n = base, 2
        while name in names:
            name, n = f"{base} ({n})", n + 1
        return name

    def _preset_add(self):
        self._store_current_preset()
        name, ok = QInputDialog.getText(self, "New preset", "Preset name:")
        if ok and name.strip():
            p = copy.deepcopy(DEFAULT_PRESETS[0])
            p["name"] = self._unique_name(name.strip())
            self.presets.append(p)
            self._refresh_preset_list(p["name"])

    def _preset_dup(self):
        self._store_current_preset()
        i = self.preset_list.currentRow()
        if i >= 0:
            p = copy.deepcopy(self.presets[i])
            p["name"] = self._unique_name(p["name"] + " copy")
            self.presets.append(p)
            self._refresh_preset_list(p["name"])

    def _preset_rename(self):
        self._store_current_preset()
        i = self.preset_list.currentRow()
        if i < 0:
            return
        name, ok = QInputDialog.getText(self, "Rename preset", "Preset name:", text=self.presets[i]["name"])
        if ok and name.strip() and name.strip() != self.presets[i]["name"]:
            self.presets[i]["name"] = self._unique_name(name.strip())
            self._refresh_preset_list(self.presets[i]["name"])

    def _preset_delete(self):
        i = self.preset_list.currentRow()
        if i < 0 or len(self.presets) <= 1:
            QMessageBox.information(self, "Presets", "At least one preset is required.")
            return
        self._current_preset = -1
        del self.presets[i]
        self._refresh_preset_list(self.presets[max(0, i - 1)]["name"])

    def _preset_restore(self):
        self._store_current_preset()
        names = {p["name"] for p in self.presets}
        for p in DEFAULT_PRESETS:
            if p["name"] in names:
                idx = next(i for i, q in enumerate(self.presets) if q["name"] == p["name"])
                self.presets[idx] = copy.deepcopy(p)
            else:
                self.presets.append(copy.deepcopy(p))
        self._refresh_preset_list(self.preset_list.currentItem().text() if self.preset_list.currentItem() else None)

    # ------------------------------------------------------------------ Metadata
    def _metadata_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(*TAB_MARGINS)
        f.setVerticalSpacing(10)
        self.omdb_key = QLineEdit(self.s.get("omdb_api_key", ""))
        theme.secure_field(self.omdb_key)
        self.omdb_key.setPlaceholderText("e.g. a1b2c3d4")
        f.addRow("OMDb API key:", _hinted(self.omdb_key, "The 8-character key omdbapi.com emails you, e.g. a1b2c3d4. Movie titles, years, IMDb IDs, plot, genres, cast and posters come from OMDb (IMDb data). Without a key, the title and year come from the file name."))
        links = QLabel('Get a free key: <a href="https://www.omdbapi.com/apikey.aspx">omdbapi.com/apikey.aspx</a>')
        links.setOpenExternalLinks(True)
        f.addRow("", links)
        test = QPushButton("Test lookup…")
        test.clicked.connect(self._test_metadata)
        f.addRow("", test)
        self.meta_profiles = ProfileBar("metadata", self._meta_values, self._set_meta_values)
        f.insertRow(0, "Saved logins:", self.meta_profiles)
        return w

    def _meta_values(self) -> dict:
        return {"omdb_api_key": self.omdb_key.text().strip()}

    def _set_meta_values(self, v: dict):
        self.omdb_key.setText(v.get("omdb_api_key", ""))

    def _test_metadata(self):
        from . import metadata as md
        text, ok = QInputDialog.getText(self, "Test lookup", "Movie title (optionally with year):",
                                        text="The Matrix 1999")
        if not ok or not text.strip():
            return
        guess = md.parse_filename(text.strip() + ".mkv")
        try:
            meta = md.lookup(self._collect(), guess["title"], guess["year"], guess["imdb_id"])
            QMessageBox.information(self, "OMDb", json.dumps(meta, indent=2, ensure_ascii=False)[:3000])
        except Exception as e:
            QMessageBox.warning(self, "OMDb", self._redact(str(e)))

    # ------------------------------------------------------------------ OpenSubtitles
    def _opensubs_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(*TAB_MARGINS)
        f.setVerticalSpacing(10)
        self.os_key = QLineEdit(self.s.get("opensubtitles_api_key", ""))
        theme.secure_field(self.os_key)
        self.os_key.setPlaceholderText("e.g. Xy7kQ2mN8pR4tV1wZ3aB5cD6eF9gH0jL")
        f.addRow("API key:", _hinted(self.os_key, "opensubtitles.com → your profile → API consumers → New consumer. The 32-character key it shows, e.g. Xy7kQ2mN8pR4…"))
        self.os_user = QLineEdit(self.s.get("opensubtitles_username", ""))
        self.os_user.setPlaceholderText("your opensubtitles.com username")
        f.addRow("Username:", _hinted(self.os_user, "Optional but recommended: without a login the daily download allowance is tiny. A free account gets about 20 downloads a day."))
        self.os_pw = QLineEdit(self.s.get("opensubtitles_password", ""))
        theme.secure_field(self.os_pw)
        f.addRow("Password:", self.os_pw)
        self.os_auto = QCheckBox("When a movie has no subtitles, download the best match automatically")
        self.os_auto.setChecked(self.s.get("opensubtitles_auto", True))
        f.addRow("", self.os_auto)
        self.os_sync = QCheckBox("Sync downloaded subtitles to the movie's audio")
        self.os_sync.setChecked(self.s.get("opensubtitles_sync", True))
        f.addRow("", _hinted(self.os_sync, "Downloads are often timed for another release of the movie: a second or two early or late, or drifting (made for 25 fps). The movie's audio is compared with the subtitle and the timing is shifted to match. A subtitle that doesn't clearly match is left as it was."))
        self.os_langs = QLineEdit(self.s.get("opensubtitles_languages", "eng"))
        self.os_langs.setPlaceholderText("eng")
        f.addRow("Languages:", _hinted(self.os_langs, "Languages to fetch automatically, comma separated, e.g. eng or eng, spa. British, Canadian and American English all count as English. In the preview, + Add subtitle stream → OpenSubtitles lets you pick from a shortlist in any language."))
        links = QLabel('Get a key: <a href="https://www.opensubtitles.com/en/consumers">opensubtitles.com/consumers</a>')
        links.setOpenExternalLinks(True)
        f.addRow("", links)
        test = QPushButton("Test search…")
        test.clicked.connect(self._test_opensubs)
        f.addRow("", test)
        self.os_profiles = ProfileBar("opensubtitles", self._os_values, self._set_os_values)
        f.insertRow(0, "Saved logins:", self.os_profiles)
        return w

    def _os_values(self) -> dict:
        return {"opensubtitles_api_key": self.os_key.text().strip(),
                "opensubtitles_username": self.os_user.text().strip(),
                "opensubtitles_password": self.os_pw.text()}

    def _set_os_values(self, v: dict):
        self.os_key.setText(v.get("opensubtitles_api_key", ""))
        self.os_user.setText(v.get("opensubtitles_username", ""))
        self.os_pw.setText(v.get("opensubtitles_password", ""))

    def _test_opensubs(self):
        from . import metadata as md
        from . import opensubs
        text, ok = QInputDialog.getText(self, "Test search", "Movie title (optionally with year or tt-ID):",
                                        text="The Matrix 1999")
        if not ok or not text.strip():
            return
        g = md.parse_filename(text.strip() + ".mkv")
        s = self._collect()
        try:
            opensubs.login(s, force=True)
            res = opensubs.search(s, "eng", g["imdb_id"], g["title"], g["year"])
            lines = [f"{r.release or r.file_name}  ·  {r.downloads:,} downloads" for r in res[:10]]
            QMessageBox.information(self, "OpenSubtitles", ("Login OK. " if s.get("opensubtitles_username") else "")
                                    + f"{len(res)} English subtitles found:\n\n" + "\n".join(lines))
        except Exception as e:
            QMessageBox.warning(self, "OpenSubtitles", self._redact(str(e)))

    # ------------------------------------------------------------------ Bunny
    def _bunny_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(*TAB_MARGINS)
        f.setVerticalSpacing(10)
        self.cdn = QLineEdit(self.s.get("bunny_cdn_hostname", ""))
        self.cdn.setPlaceholderText("yourzone.b-cdn.net  (pull zone linked to this storage zone)")
        f.addRow("CDN hostname:", _hinted(self.cdn, 'The Pull Zone linked to this storage zone, without https://, e.g. v4cup.b-cdn.net or a custom hostname like cdn.example.com.'))
        self.region = QComboBox()
        self.region.addItems(list(BUNNY_REGIONS))
        self.region.setCurrentText(self.s.get("bunny_region", next(iter(BUNNY_REGIONS))))
        f.addRow("Primary region:", _hinted(self.region, "The zone's main region (shown on its overview page). It sets the upload host, e.g. Falkenstein → storage.bunnycdn.com, New York → ny.storage.bunnycdn.com."))
        self.zone = QLineEdit(self.s.get("bunny_storage_zone", ""))
        f.addRow("Storage zone name:", _hinted(self.zone, "The name in bunny.net → Storage → your zone, e.g. v4cup. Not the pull zone's name."))
        self.base_path = QLineEdit(self.s.get("bunny_base_path", "movies"))
        f.addRow("Base folder in zone:", _hinted(self.base_path, 'Folder inside the zone that holds the movie folders, no leading slash, e.g. store/movies/_m4c. Leave empty for the zone root. Upload → Browse… can pick it. Each movie gets its own folder named like uncle-buck-1989, holding Uncle Buck 1989_1080p.mp4, Uncle Buck 1989_eng.vtt and Uncle Buck 1989.json.'))
        self.zone_pw = QLineEdit(self.s.get("bunny_storage_password", ""))
        theme.secure_field(self.zone_pw)
        self.zone_pw.setPlaceholderText("Storage zone → FTP & API Access → Password")
        f.addRow("Storage password:", _hinted(self.zone_pw, "Storage zone → FTP & API Access → Password, e.g. 5a3f0c2e-91d4-…-b7e1. Not your account API key. The read-only password can't upload."))
        self.bunny_api = theme.secure_field(QLineEdit(self.s.get("bunny_api_key", "")))
        self.bunny_api.setPlaceholderText("optional: bunny.net → Account settings → API key")
        # label with a small neutral shield: this is the key that gives the app full (admin) API access
        key_lbl = QWidget()
        key_lbl.setObjectName("KeyLabel")
        key_lbl.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        key_lbl.setStyleSheet("QWidget#KeyLabel { background: transparent; }")
        kl = QHBoxLayout(key_lbl)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.setSpacing(6)
        sh = QLabel()
        sh.setObjectName("shield")
        sh.setPixmap(theme.shield_icon(theme.MUTED, 14).pixmap(14, 14))
        sh.setToolTip("Gives the app full (admin) access to your account: used only to clear the CDN cache")
        kl.addWidget(sh)
        kl.addWidget(QLabel("Account API key:"))
        f.addRow(key_lbl, _hinted(self.bunny_api, "Optional. Used only to clear the CDN cache when you remove or replace a movie on the server, so the old files stop playing straight away instead of when their cache runs out. This is your account's API key, not the storage password."))
        self.auto_refresh = QCheckBox("Refresh the server list whenever you come back to the Library")
        self.auto_refresh.setChecked(self.s.get("library_auto_refresh", True))
        f.addRow("", self.auto_refresh)
        test = QPushButton("Test connection")
        test.clicked.connect(self._test_bunny)
        f.addRow("", test)
        self.bunny_profiles = ProfileBar("bunny", self._bunny_values, self._set_bunny_values)
        f.insertRow(0, "Saved logins:", self.bunny_profiles)
        return w

    def _bunny_values(self) -> dict:
        return {"bunny_storage_zone": self.zone.text().strip(),
                "bunny_storage_password": self.zone_pw.text().strip(),
                "bunny_region": self.region.currentText(), "bunny_cdn_hostname": self.cdn.text().strip(),
                "bunny_base_path": self.base_path.text().strip().strip("/"),
                "bunny_api_key": self.bunny_api.text().strip()}

    def _set_bunny_values(self, v: dict):
        self.zone.setText(v.get("bunny_storage_zone", ""))
        self.zone_pw.setText(v.get("bunny_storage_password", ""))
        if v.get("bunny_region"):
            self.region.setCurrentText(v["bunny_region"])
        self.cdn.setText(v.get("bunny_cdn_hostname", ""))
        self.base_path.setText(v.get("bunny_base_path", ""))
        if "bunny_api_key" in v:
            self.bunny_api.setText(v.get("bunny_api_key", ""))

    def _test_bunny(self):
        """Test both credentials: the storage password (uploads) and the account API key (cache)."""
        from .bunny import BunnyStorage
        from .naming_dialogs import ConnectionDialog
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            try:
                b = BunnyStorage(self._collect())
            except Exception as e:
                b, storage = None, ("rejected", self._redact(str(e)))
            if b is not None:
                if not b.password:
                    storage = ("none", "Not set. Uploads and the server list need it.")
                else:
                    try:
                        storage = ("ok", b.test_connection())
                    except Exception as e:
                        storage = ("rejected", self._redact(str(e)))
                try:
                    k = b.check_api_key(timeout=10)
                except Exception:
                    k = "unknown"
                api = (k, {"ok": "Accepted. Removed or replaced movies are cleared from the CDN cache straight away.",
                           "rejected": "Rejected by bunny.net. Check Account settings → API key.",
                           "none": "Not set (optional). Removed movies keep playing from the CDN cache "
                                   "until it runs out.",
                           "unknown": "Couldn't reach bunny.net to check it."}[k])
            else:
                api = ("unknown", "Not checked.")
        finally:
            QApplication.restoreOverrideCursor()
        self.key_checked.emit()
        ConnectionDialog(self, [("Storage password", *storage), ("Account API key", *api)],
                         shield=storage[0] == "ok" and api[0] == "ok").exec()

    # ------------------------------------------------------------------ Manifest
    # ------------------------------------------------------------------ Save
    def _collect(self) -> dict:
        self._store_current_preset()
        s = self.s
        s.update({
            "ffmpeg_path": self.ffmpeg.text().strip(),
            "ffprobe_path": self.ffprobe.text().strip(),
            "output_dir": self.output_dir.text().strip(),
            "auto_start": self.auto_start.isChecked(),
            "shrink_filename_encode": self.encrypt_encode.isChecked(),
            "shrink_filename_upload": self.encrypt_encode.isChecked(),
            "delete_local_after_upload": self.delete_local.isChecked(),
            "clear_trash_on_close": self.clear_trash.isChecked(),
            "trash_auto_clear": self.trash_auto.value(),
            "gpu_acceleration": self.gpu_accel.isChecked(),
            "speed_in_megabytes": self.speed_mb.isChecked(),
            "notify_updates": self.notify_updates.isChecked(),
            "update_prompt": self.update_prompt.isChecked(),
            **{k: c.currentData() for k, c in self.dup_combos.items()},
            "extract_subtitles": self.extract_subs.isChecked(),
            "include_sidecar_subtitles": self.sidecar_subs.isChecked(),
            "max_auto_subtitles": self.max_subs.value(),
            "ocr_picture_subtitles": self.ocr_subs.isChecked(),
            "tesseract_path": self.tesseract.text().strip(),
            "preferred_audio_language": self.audio_lang.text().strip(),
            "presets": copy.deepcopy(self.presets),
            "omdb_api_key": self.omdb_key.text().strip(),
            **self._os_values(),
            "opensubtitles_auto": self.os_auto.isChecked(),
            "opensubtitles_sync": self.os_sync.isChecked(),
            "opensubtitles_languages": self.os_langs.text().strip() or "eng",
            "bunny_storage_zone": self.zone.text().strip(),
            "bunny_storage_password": self.zone_pw.text().strip(),
            "bunny_region": self.region.currentText(),
            "bunny_cdn_hostname": self.cdn.text().strip(),
            "bunny_base_path": self.base_path.text().strip().strip("/"),
            "library_auto_refresh": self.auto_refresh.isChecked(),
            "bunny_api_key": self.bunny_api.text().strip(),
        })
        s.update(self.theme_tab.settings_values())
        if s.get("active_preset") not in {p["name"] for p in self.presets}:
            s["active_preset"] = self.presets[0]["name"]
        return s

    def _save(self):
        self.result_settings = self._collect()
        self.saved.emit(self.result_settings)


SettingsDialog = SettingsPage        # the old name
