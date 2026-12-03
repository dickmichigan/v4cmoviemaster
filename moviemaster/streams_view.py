"""Per-movie stream cards in the Encode preview.

Video and subtitle output streams are listed as vertical cards. Clicking an editable pill opens a
small editor; the change applies to that one stream only (never the preset) and the pill gets a
thicker outline. Each section ends with a dashed "add" card the same size as a stream card.
"""

from __future__ import annotations

import copy
from typing import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from . import analysis as an
from . import encoding as enc
from . import ffmpeg_tools as ff
from .theme import Pill, PillRow

ADD_CARD_DEFAULT_HEIGHT = 92


def _label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    lb.setWordWrap(wrap)
    return lb


# ============================================================================ field editors
def _spin(lo, hi, step, suffix="", decimals=None, special=""):
    sp = QDoubleSpinBox() if decimals is not None else QSpinBox()
    sp.setRange(lo, hi)
    sp.setSingleStep(step)
    if decimals is not None:
        sp.setDecimals(decimals)
    if suffix:
        sp.setSuffix(suffix)
    if special:
        sp.setSpecialValueText(special)
    sp.setMinimumWidth(150)
    return sp


def _combo(items: list[tuple[str, object]], current) -> QComboBox:
    c = QComboBox()
    for text, data in items:
        c.addItem(text, data)
    i = c.findData(current)
    c.setCurrentIndex(i if i >= 0 else 0)
    c.setMinimumWidth(200)
    return c


LANG_CHOICES = sorted({code: name for code, name in ff.LANG_NAMES.items() if len(code) == 3}.items(),
                      key=lambda t: t[1])


def build_editor(field: str, values: dict):
    """(title, [(label, widget)], getter) for one editable pill."""
    if field == "max_height":
        h = int(values.get("max_height") or 1080)
        items = [(f"{r}p  (fits inside {an._even(r * 16 / 9)}×{r})", r) for r in an.RESOLUTIONS]
        if h not in an.RESOLUTIONS:
            items.append((f"{h}p", h))
        w = _combo(items, h)
        return "Resolution", [("Max size", w)], lambda: {"max_height": w.currentData()}
    if field == "video_bitrate_kbps":
        w = _spin(300, 60000, 100, " kbps")
        w.setValue(int(values.get("video_bitrate_kbps") or 3200))
        return "Video bitrate", [("Target (two-pass average)", w)], lambda: {"video_bitrate_kbps": w.value()}
    if field == "encoder":
        e = _combo([("x264 (CPU, best quality)", "libx264"), ("NVENC (NVIDIA GPU, fast)", "h264_nvenc")],
                   values.get("encoder", "libx264"))
        tp = QCheckBox("Two-pass")
        tp.setChecked(bool(values.get("two_pass", True)))
        return "Encoder", [("Encoder", e), ("", tp)], lambda: {
            "encoder": e.currentData(), "two_pass": tp.isChecked()}
    if field == "audio_bitrate_kbps":
        cur = int(values.get("audio_bitrate_kbps") or 192)
        w = _combo(enc.audio_bitrate_items(cur), cur)
        return "AAC bitrate", [("Stereo / mono bitrate (5.1 gets double)", w)], \
            lambda: {"audio_bitrate_kbps": w.currentData()}
    if field == "audio_channels":
        w = _combo([(t, k) for k, t in enc.CHANNEL_CHOICES.items()], int(values.get("audio_channels", 2)))
        return "Audio channels", [("Layout (never upmixed)", w)], lambda: {"audio_channels": w.currentData()}
    if field == "drc":
        w = _spin(0, 20, 0.5, decimals=1, special="Off")
        w.setValue(float(values.get("drc") or 0))
        return "Dynamic range compression", [("Ratio N:1 (0 = off)", w)], lambda: {"drc": w.value()}
    if field == "volume_db":
        w = _spin(-20, 20, 0.5, " dB", decimals=1)
        w.setValue(float(values.get("volume_db") or 0))
        return "Volume boost", [("Gain after DRC", w)], lambda: {"volume_db": w.value()}
    if field == "language":
        cur = str(values.get("language", "und")).lower()
        items = [(f"{name}  ({code})", code) for code, name in LANG_CHOICES]
        if cur not in dict(LANG_CHOICES):
            items.insert(0, (f"{ff.LANG_NAMES.get(cur, 'Unknown')}  ({cur})", cur))
        w = _combo(items, cur)
        return "Subtitle language", [("Language", w)], lambda: {"language": w.currentData()}
    if field == "forced":
        w = QCheckBox("Forced: only signs and foreign-language lines")
        w.setChecked(bool(values.get("forced")))
        return "Forced subtitles", [("", w)], lambda: {"forced": w.isChecked()}
    if field == "main":
        w = QCheckBox("Main track: listed first and marked default")
        w.setChecked(bool(values.get("main")))
        return "Main subtitle track", [("", w)], lambda: {"main": w.isChecked()}
    return None


class PillEditor(QFrame):
    """Small popup under a pill: the setting's controls plus Reset / Apply."""

    def __init__(self, parent: QWidget, title: str, rows, getter: Callable[[], dict],
                 on_apply: Callable[[dict], None], on_reset: Callable[[], None] | None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("Editor")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        lay.addWidget(_label(title.upper(), "Section"))
        for text, w in rows:
            if text:
                lay.addWidget(_label(text, "Muted"))
            lay.addWidget(w)
        lay.addWidget(_label("Applies to this stream only, not the preset.", "Faint"))
        btns = QHBoxLayout()
        # Close the popup first, then apply on the next event-loop turn: applying rebuilds the stream
        # cards, which must not happen while the popup (and its mouse grab) is still alive.
        if on_reset:
            reset = QPushButton("Reset to default")
            reset.setObjectName("Flat")
            reset.clicked.connect(lambda: (self.close(), QTimer.singleShot(0, on_reset)))
            btns.addWidget(reset)
        btns.addStretch(1)
        ok = QPushButton("Apply")
        ok.setObjectName("Primary")
        ok.setDefault(True)

        def apply():
            vals = getter()
            self.close()
            QTimer.singleShot(0, lambda: on_apply(vals))
        ok.clicked.connect(apply)
        btns.addWidget(ok)
        lay.addLayout(btns)

    def popup_under(self, w: QWidget):
        self.adjustSize()
        pos = w.mapToGlobal(QPoint(0, w.height() + 4))
        screen = w.screen().availableGeometry() if w.screen() else None
        if screen is not None:
            pos.setX(min(pos.x(), screen.right() - self.width() - 8))
            if pos.y() + self.height() > screen.bottom():
                pos.setY(w.mapToGlobal(QPoint(0, 0)).y() - self.height() - 4)
        self.move(pos)
        self.show()


# ============================================================================ cards
class _MatchHeight(QObject):
    """Keeps the dashed add card exactly as tall as a reference stream card."""

    def __init__(self, ref: QWidget, target: QWidget):
        super().__init__(target)
        self.ref, self.target = ref, target
        ref.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Resize and obj is self.ref:
            self.target.setFixedHeight(max(ADD_CARD_DEFAULT_HEIGHT, self.ref.height()))
        return False


def stream_card(title: str, right: str, pills: list[an.PillSpec], grey: bool, editable: bool,
                on_pill: Callable[[str, Pill], None], on_remove: Callable[[], None] | None,
                detail: list[str] = (), on_reset: Callable[[], None] | None = None,
                has_edits: bool = False) -> QFrame:
    card = QFrame()
    card.setObjectName("SubCard" if grey else "Card")
    cl = QVBoxLayout(card)
    cl.setContentsMargins(14, 10, 10, 12)
    cl.setSpacing(8)
    head = QHBoxLayout()
    head.setSpacing(8)
    t = _label(title, "H2")
    head.addWidget(t)
    head.addStretch(1)
    if right:
        head.addWidget(_label(right, "Faint"))
    if on_reset and editable:
        rs = QPushButton("↺")
        rs.setObjectName("Remove")
        rs.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        rs.setEnabled(has_edits)
        rs.setToolTip("Reset this stream to the current defaults (undo every edit on it)" if has_edits
                      else "No edits on this stream")
        rs.clicked.connect(lambda _checked=False: on_reset())    # (clicked passes a bool)
        head.addWidget(rs)
    if on_remove and editable:
        x = QPushButton("×")
        x.setObjectName("Remove")
        x.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        x.setToolTip("Remove this stream from the output")
        x.clicked.connect(lambda _checked=False: on_remove())    # (clicked passes a bool)
        head.addWidget(x)
    cl.addLayout(head)
    row = PillRow()
    card._field_pills = {}                     # field -> pill (to point at the editable ones)
    for spec in pills:
        clickable = editable and spec.field is not None
        pill = Pill(spec.text, spec.kind, spec.tip, clickable=clickable, edited=spec.edited)
        if clickable:
            pill.clicked.connect(lambda f=spec.field, p=pill: on_pill(f, p))
            card._field_pills[spec.field] = pill
        row.flow.addWidget(pill)
    row._sync(400)
    cl.addWidget(row)
    for d in detail:
        cl.addWidget(_label("· " + d, "Faint", wrap=True))
    return card


def add_card(text: str, enabled: bool, on_click: Callable[[QPushButton], None],
             match: QWidget | None) -> QPushButton:
    b = QPushButton(f"＋  {text}")
    b.setObjectName("AddCard")
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setEnabled(enabled)
    b.setFixedHeight(ADD_CARD_DEFAULT_HEIGHT)
    b.clicked.connect(lambda: on_click(b))
    if match is not None:
        _MatchHeight(match, b)
    return b


# ============================================================================ the two sections
class StreamsController:
    """Builds the stream sections for a job and applies edits to job.video_streams/sub_streams."""

    def __init__(self, panel):
        self.panel = panel            # PreviewPanel: .job, .win.settings, .changed signal

    # -- state helpers ---------------------------------------------------------
    @property
    def job(self):
        return self.panel.job

    @property
    def settings(self) -> dict:
        return self.panel.win.settings

    def _videos(self) -> list[dict]:
        if self.job.video_streams is None:
            self.job.video_streams = an.default_video_streams(self.settings, self.job.preset_name)
        return self.job.video_streams

    def _subs(self) -> list[dict]:
        if self.job.sub_streams is None:
            self.job.sub_streams = an.default_sub_streams(self.job.analysis)
        return self.job.sub_streams

    def _changed(self):
        self.panel.changed.emit(self.job)

    # -- building --------------------------------------------------------------
    def build(self, layout: QVBoxLayout, pv: an.Preview, editable: bool):
        # video
        head = QHBoxLayout()
        head.addWidget(_label("VIDEO STREAMS", "Section"))
        head.addWidget(_label(f"{len(pv.versions)}", "Badge"))
        head.addStretch(1)
        if editable and (self.job.video_streams is not None or self.job.sub_streams is not None):
            reset = QPushButton("Reset streams")
            reset.setObjectName("Flat")
            reset.setToolTip("Back to the preset's video streams and all subtitle tracks, without edits")
            reset.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            reset.clicked.connect(self._reset_streams)
            head.addWidget(reset)
        layout.addLayout(head)
        last = None
        for n, vp in enumerate(pv.versions, start=1):
            right = f"{vp.plan.projected_kbps:.0f} kbps avg" if vp.plan else ""
            title = f"Video {n}  ·  {vp.label}" + ("  ·  added" if vp.custom else "")
            last = stream_card(title, right, vp.pills, grey=False, editable=editable,
                               on_pill=lambda f, p, i=vp.index, v=vp.version: self._edit_video(i, f, p, v),
                               on_remove=lambda i=vp.index: self._remove_video(i), detail=vp.detail,
                               on_reset=lambda i=vp.index: self._reset_video(i, None),
                               has_edits=bool(vp.version.get("_edits")))
            last._stream = ("video", n - 1)
            layout.addWidget(last)
        layout.addWidget(add_card("Add video stream", editable, self._add_video_menu, last))

        # subtitles
        layout.addSpacing(6)
        head = QHBoxLayout()
        head.addWidget(_label("SUBTITLE STREAMS", "Section"))
        head.addWidget(_label(f"{len(pv.subtitles)}", "Badge"))
        head.addStretch(1)
        layout.addLayout(head)
        last = None
        for n, sp in enumerate(pv.subtitles, start=1):
            last = stream_card(f"Subtitle {n}  ·  {sp.title}", "", sp.pills, grey=True, editable=editable,
                               on_pill=lambda f, p, i=sp.index, st=sp.sub: self._edit_sub(i, f, p, st),
                               on_remove=lambda i=sp.index: self._remove_sub(i),
                               on_reset=lambda i=sp.index: self._reset_sub(i, None),
                               has_edits=bool(sp.sub.get("_edits")))
            last._stream = ("sub", n - 1)
            layout.addWidget(last)
        layout.addWidget(add_card("Add subtitle stream", editable, lambda b, pv=pv: self._add_sub_menu(b, pv), last))

    # -- video edits -----------------------------------------------------------
    def _edit_video(self, idx: int, field: str, pill: Pill, values: dict):
        spec = build_editor(field, values)
        if not spec:
            return
        title, rows, getter = spec
        keys = ("encoder", "two_pass") if field == "encoder" else (field,)
        edited = any(k in values.get("_edits", ()) for k in keys)
        PillEditor(pill.window(), title, rows, getter,
                   lambda vals: self._apply_video(idx, vals),
                   (lambda: self._reset_video(idx, keys)) if edited else None).popup_under(pill)

    def _apply_video(self, idx: int, vals: dict):
        streams = self._videos()
        edits = streams[idx].setdefault("edits", {})
        edits.update(vals)
        # A value equal to what the stream would have anyway isn't an edit: drop it (no thick outline).
        for k in list(vals):
            trial = copy.deepcopy(streams)
            trial[idx]["edits"].pop(k, None)
            base = next(v for v in an.resolve_video_streams(self.settings, self.job.preset_name,
                                                             self.job.overrides, trial) if v["_stream"] == idx)
            if base.get(k) == vals[k]:
                edits.pop(k, None)
        self._changed()

    def _reset_video(self, idx: int, keys):
        """Drop edits on one stream (``keys`` None = all of them, back to the current defaults)."""
        edits = self._videos()[idx].setdefault("edits", {})
        for k in (list(edits) if keys is None else keys):
            edits.pop(k, None)
        self._changed()

    def _remove_video(self, idx: int):
        self._videos().pop(idx)
        self._changed()

    def _add_video_menu(self, button: QPushButton):
        menu = QMenu(button)
        preset = an.get_preset(self.settings, self.job.preset_name)["versions"][:2]
        present = {st.get("preset_index") for st in self._videos() if "preset_index" in st}
        for i, v in enumerate(preset):
            if i not in present:
                menu.addAction(f"{v.get('label')} from the preset", lambda i=i: self._add_video({"preset_index": i,
                                                                                              "edits": {}}))
        if not menu.isEmpty():
            menu.addSeparator()
        for h in an.RESOLUTIONS:
            vk, _ak = an.CUSTOM_BITRATES.get(h, (0, 0))
            menu.addAction(f"New {h}p stream  ·  {vk}k", lambda h=h: self._add_video(
                an.custom_video_stream(self.settings, self.job.preset_name, h)))
        menu.exec(button.mapToGlobal(QPoint(16, button.height() // 2)))

    def _add_video(self, stream: dict):
        self._videos().append(stream)
        self._changed()

    # -- subtitle edits --------------------------------------------------------
    def _edit_sub(self, idx: int, field: str, pill: Pill, values: dict):
        spec = build_editor(field, values)
        if not spec:
            return
        title, rows, getter = spec
        edited = field in values.get("_edits", ())
        PillEditor(pill.window(), title, rows, getter,
                   lambda vals: self._apply_sub(idx, vals),
                   (lambda: self._reset_sub(idx, field)) if edited else None).popup_under(pill)

    def _apply_sub(self, idx: int, vals: dict):
        streams = self._subs()
        if vals.get("main") is True:          # only one main track
            for st in streams:
                if st.get("edits", {}).get("main") is True:
                    st["edits"].pop("main")
        edits = streams[idx].setdefault("edits", {})
        edits.update(vals)
        base = dict(streams[idx].get("file") or {})
        if not base:
            match = [s for s in self.job.analysis.subtitles if an.sub_key(s) == streams[idx].get("key")]
            base = match[0] if match else {}
        for k in list(vals):
            if k in ("language", "forced") and base.get(k) == vals[k]:
                edits.pop(k, None)
        self._changed()

    def _reset_sub(self, idx: int, field: str | None):
        edits = self._subs()[idx].setdefault("edits", {})
        if field is None:
            edits.clear()
        else:
            edits.pop(field, None)
        self._changed()

    def _remove_sub(self, idx: int):
        self._subs().pop(idx)
        self._changed()

    def _add_sub_menu(self, button: QPushButton, pv: an.Preview):
        menu = QMenu(button)
        for st in pv.unused_subs:
            name = ff.LANG_NAMES.get(str(st.get("language", "")).lower(), st.get("label") or "Unknown")
            where = f"track #{st['index']}" if st.get("source") == "embedded" else "file next to movie"
            menu.addAction(f"{name}  ·  {an.sub_format(st)}  ·  {where}" + ("  ·  forced" if st.get("forced") else ""),
                           lambda st=st: self._add_sub({"key": an.sub_key(st), "edits": {}}))
        if not menu.isEmpty():
            menu.addSeparator()
        menu.addAction("From a subtitle file…", lambda: self._add_sub_file(button))
        from . import opensubs
        if opensubs.configured(self.settings):
            menu.addAction("Download from OpenSubtitles…", lambda: self._add_sub_download(button))
        else:                       # no key: the reminder bubble by the status dot explains (Import Key)
            win = button.window()
            menu.addAction("Download from OpenSubtitles…  (needs an API key)",
                           lambda: win.remind_credentials("OpenSubtitles") if hasattr(win, "remind_credentials") else None)
        menu.exec(button.mapToGlobal(QPoint(16, button.height() // 2)))

    def _add_sub_file(self, parent: QWidget):
        path, _ = QFileDialog.getOpenFileName(parent, "Add a subtitle file", "",
                                              "Subtitles (*.srt *.ass *.ssa *.vtt *.sup *.idx);;All files (*)")
        if path:
            self._add_sub(an.file_sub_stream(path))

    def _add_sub_download(self, parent: QWidget):
        from .subs_dialog import OpenSubsDialog
        job = self.job
        meta = (job.analysis.meta if job.analysis else None) or {}
        s = self.settings
        langs = [x.strip() for x in (s.get("opensubtitles_languages") or "eng").split(",") if x.strip()]
        have = {ff.norm_lang(st.get("language")) for st in an.resolve_sub_streams(job.analysis, job.sub_streams)}
        lang = next((x for x in langs if ff.norm_lang(x) not in have), langs[0] if langs else "eng")
        dlg = OpenSubsDialog(parent.window(), s, job.path, meta, lang)
        if dlg.exec() and dlg.picked and self.job is job:
            path, res = dlg.picked
            self._add_sub(an.file_sub_stream(str(path), res.language, "OpenSubtitles", res.hearing_impaired,
                                             res.foreign_parts_only, (res.release or "")[:48]))

    def _add_sub(self, stream: dict):
        self._subs().append(stream)
        self._changed()

    def _reset_streams(self):
        self.job.video_streams = None
        self.job.sub_streams = None
        self._changed()
