"""Main window: batch queue (left) and conversion preview + per-job adjustments (right)."""

from __future__ import annotations

import copy
import os
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QSize, Qt, QThread, QTimer, Signal
from html import escape
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter,
    QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from . import APP_NAME, __version__
from . import analysis as an
from . import bitmap_subs as bs
from . import encoding as enc
from . import ffmpeg_tools as ff
from . import theme
from .eta import Eta
from .config import get_preset, load_settings, save_settings
from .pipeline import Job, Reporter, encode_segments, process
from .library_view import LibraryPage
from .settings_dialog import SettingsPage
from .streams_view import StreamsController
from .theme import CardRow, Pill, PillRow, Spinner, pill_row

VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".mov", ".avi", ".wmv", ".ts", ".m2ts", ".mts", ".webm",
              ".mpg", ".mpeg", ".vob", ".flv"}


def job_eta_text(job) -> str:
    """ "12m left" for an encoding movie ("" while paused or before there's an estimate)."""
    eta = getattr(job, "eta", None)
    if eta is None or ff.ENCODE_PAUSE.paused or theme.queue_paused("encode"):
        return ""
    return eta.text()

# job.state values
ANALYZING, READY, BAD, RUNNING, DONE, FAILED, CANCELLED = (
    "analyzing", "ready", "bad", "running", "done", "failed", "cancelled")
EDITABLE = {READY, FAILED, CANCELLED}
STATE_PILL = {ANALYZING: ("info", "Analyzing"), READY: ("neutral", "Ready"), BAD: ("error", "Can't read"),
              RUNNING: ("running", "Working"), DONE: ("copy", "Encoded"), FAILED: ("error", "Failed"),
              CANCELLED: ("warn", "Cancelled")}


def video_paths(urls) -> list[str]:
    out = []
    for url in urls:
        p = Path(url.toLocalFile())
        if p.is_dir():
            out += [str(f) for f in sorted(p.rglob("*")) if f.suffix.lower() in VIDEO_EXTS]
        elif p.suffix.lower() in VIDEO_EXTS:
            out.append(str(p))
    return out


def _label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    lb.setWordWrap(wrap)
    return lb


def _clear_layout(lay):
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w:
            # Detach now: deleteLater alone leaves the widget visible until the event loop runs.
            w.hide()            # hidden now, deleted shortly (never re-parented to a top-level window)
            w.deleteLater()
        elif it.layout():
            _clear_layout(it.layout())


# ============================================================================ background work
class Bridge(QObject):
    analyzed = Signal(object, object, object)      # job, Analysis | None, error | None
    meta_done = Signal(object)                     # job
    meta_early = Signal(object, object, object)    # job, metadata, error: looked up right after adding


class Worker(QObject):
    log = Signal(object, str)
    stage = Signal(object, str, float)
    job_done = Signal(object, dict)
    job_failed = Signal(object, str)
    finished = Signal()

    def __init__(self, next_job, get_settings):
        super().__init__()
        self._next_job = next_job
        self._get_settings = get_settings
        self.cancel = threading.Event()
        self.stop_after_current = False

    def run(self):
        while not self.stop_after_current:
            job = self._next_job()
            if job is None:
                break
            self.cancel.clear()
            last = {"s": None, "p": -1.0}

            def on_stage(status: str, p: float, job=job):
                if status != last["s"] or p - last["p"] >= 0.002 or p >= 1.0:
                    last["s"], last["p"] = status, p
                    self.stage.emit(job, status, p)

            rep = Reporter(log=lambda m, job=job: self.log.emit(job, m), stage=on_stage)
            try:
                result = process(job, self._get_settings(), rep, self.cancel)
                self.job_done.emit(job, result)
            except ff.Cancelled:
                self.job_failed.emit(job, "Cancelled")
            except Exception as e:
                self.log.emit(job, traceback.format_exc().rstrip())
                self.job_failed.emit(job, str(e))
        self.finished.emit()


# ============================================================================ queue item
class JobItem(CardRow):
    ROW_HEIGHT = 125
    warnings_clicked = Signal(object)      # job
    stream_clicked = Signal(object, str, int)   # job, "video" / "sub", stream number
    stream_reset = Signal(object, str, int)     # right-clicked: that stream back to its default
    remove_clicked = Signal(object)        # job: the card's trash can
    cancel_clicked = Signal(object)        # job: the card's X (cancel the running encode)
    delete_clicked = Signal(object)        # job: the card's trash can (delete the encoded movie)
    title_renamed = Signal(object, str)    # job, new title (double-click the title to rename)
    volume_changed = Signal(object, float) # job, volume boost in dB (the card's volume pill)
    channels_changed = Signal(object, int) # job, audio channels (0 = the most the source has, up to 5.1)
    meta_clicked = Signal(object)          # job: the metadata pill (search OMDb with the card's title)
    sync_clicked = Signal(object)          # job: the audio-sync pill (check lip sync / cancel the check)
    sync_reset = Signal(object)            # job: right-clicked the sync pill (back to the file's own timing)
    VOLUME_STEPS = (-6.0, -3.0, 0.0, 3.0, 6.0, 9.0, 12.0)
    queue_busy = False                     # set by the window: no single encode while a queue runs

    def __init__(self, job: Job):
        super().__init__()
        self.job = job
        lay = QVBoxLayout(self)
        # even room between the rows (title, file name, pills, bottom row) and around them
        lay.setContentsMargins(14, 10, 14, 15)
        lay.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = theme.EditableTitle(name="CardTitle")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.renamed.connect(lambda t: self.title_renamed.emit(self.job, t))
        top.addWidget(self.title, 1)
        self.spinner = Spinner(14)
        top.addWidget(self.spinner)
        self.state_slot = QHBoxLayout()
        top.addLayout(self.state_slot)
        lay.addLayout(top)
        lay.addSpacing(1)
        self.file = theme.ElideLabel(name="CardFile")
        self.file.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        file_row = QHBoxLayout()
        file_row.setSpacing(5)
        self.copy_mark = theme.CopyMark()        # left of the file name: encoding as a copy ("Title Year (2)")
        self.copy_mark.hide()
        file_row.addWidget(self.copy_mark)
        file_row.addWidget(self.file, 1)
        lay.addLayout(file_row)
        self.pills_lay = QHBoxLayout()
        self.pills_lay.setSpacing(4)
        self.pills_lay.setContentsMargins(0, 4, 0, 0)
        lay.addLayout(self.pills_lay)
        lay.addStretch(1)
        self.bar = theme.ProgressBubble(10)
        self.bar.bar.pause_key = "encode"        # no sweep while encoding is paused
        sp = self.bar.sizePolicy()
        sp.setRetainSizeWhenHidden(True)        # constant row height whether or not the bar shows
        self.bar.setSizePolicy(sp)
        bar_box = QHBoxLayout()
        bar_box.setContentsMargins(0, 7, 2, 0)   # as much room above the icons as between the other rows
        bar_box.setSpacing(6)
        # bottom-left: X clears the card (cancels a running encode); the trash can deletes the encoded movie
        self.clear_btn = theme.TrashButton("Clear from the list")
        self.clear_btn.set_kind("cancel", "Clear from the list")
        self.clear_btn.clicked.connect(self._clear_clicked)
        self.trash = theme.TrashButton("Delete the encoded movie from this PC")
        self.trash.clicked.connect(lambda: self.delete_clicked.emit(self.job))
        bar_box.addWidget(self.clear_btn)
        bar_box.addWidget(self.trash)
        # volume boost, adjustable right here: click for a list of levels, or scroll over it (±1 dB)
        self.vol = Pill("Vol +0 dB", "audio", small=True, clickable=True)
        self.vol.clicked.connect(self._volume_menu)
        self.vol.right_clicked.connect(lambda: self._volume_editable() and self.volume_changed.emit(self.job, 0.0))
        self.vol.installEventFilter(self)
        bar_box.addSpacing(2)
        bar_box.addWidget(self.vol)
        # audio channels, right next to it: the most the source has (up to 5.1) unless changed here
        self.ch = Pill("Stereo", "audio", small=True, clickable=True)
        self.ch.clicked.connect(self._channels_menu)
        self.ch.right_clicked.connect(lambda: self.ch.isEnabled() and self.channels_changed.emit(self.job, 0))
        bar_box.addWidget(self.ch)
        # audio sync, after them: click to check the lip sync, right-click to undo a shift
        self.sync = theme.SyncPill("audio")
        self.sync.clicked.connect(lambda: self.sync.isEnabled() and self.sync_clicked.emit(self.job))
        self.sync.right_clicked.connect(lambda: self.sync.isEnabled() and self.sync_reset.emit(self.job))
        bar_box.addWidget(self.sync)
        bar_box.addSpacing(4)
        bar_box.addWidget(self.bar, 1)
        lay.addLayout(bar_box)
        # the subtitle pill opens this: the movie's subtitle tracks, editable right on the card
        self.subs_box = QFrame()
        self.subs_box.setObjectName("CardSubs")
        self.subs_box.setStyleSheet(theme.sub_panel_qss())
        self.subs_lay = QVBoxLayout(self.subs_box)
        self.subs_lay.setContentsMargins(0, 0, 0, 0)
        self.subs_lay.setSpacing(4)
        self.subs_box.hide()
        lay.addWidget(self.subs_box)
        self._summary_key = None
        self.setFixedHeight(self.ROW_HEIGHT)
        self.refresh()

    def _clear_clicked(self):
        (self.cancel_clicked if self.job.state == RUNNING else self.remove_clicked).emit(self.job)

    def _volume(self) -> float:
        return float((self.job.overrides or {}).get("volume_db", 0.0))

    def _volume_editable(self) -> bool:
        return self.job.state not in (RUNNING, DONE)

    def _volume_menu(self):
        if not self._volume_editable():
            return
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        cur = self._volume()
        for db in self.VOLUME_STEPS:
            a = m.addAction(("Off (0 dB)" if db == 0 else f"{db:+g} dB") + ("   ✓" if abs(db - cur) < 0.05 else ""))
            a.triggered.connect(lambda _=False, d=db: self.volume_changed.emit(self.job, d))
        m.addSeparator()
        hint = m.addAction("Scroll over the pill for ±1 dB steps")
        hint.setEnabled(False)
        m.exec(self.vol.mapToGlobal(QPoint(0, self.vol.height() + 2)))

    CHANNEL_NAMES = {1: "Mono", 2: "Stereo", 6: "5.1"}

    def _channel_options(self) -> list[int]:
        """The layouts this movie's audio can come out in, most channels first (never upmixed)."""
        src = self.job.analysis.source if self.job.analysis else None
        n = int(getattr(src, "a_channels", 0) or 2)
        return [c for c in (6, 2, 1) if c <= max(n, 1)]

    def _channels(self) -> int:
        """The output layout now (0, "match the source", shows as the most the source has)."""
        opts = self._channel_options()
        want = int((self.job.overrides or {}).get("audio_channels", 0))
        return opts[0] if want == 0 else min([c for c in opts if c <= want] or [opts[-1]])

    def _channels_menu(self):
        if not self._volume_editable() or self.job.analysis is None:
            return
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        opts, cur = self._channel_options(), self._channels()
        for c in opts:
            a = m.addAction(self.CHANNEL_NAMES[c] + ("  (default)" if c == opts[0] else "") + ("   ✓" if c == cur else ""))
            a.triggered.connect(lambda _=False, c=c: self.channels_changed.emit(self.job, 0 if c == opts[0] else c))
        m.exec(self.ch.mapToGlobal(QPoint(0, self.ch.height() + 2)))

    def _refresh_sync(self):
        j = self.job
        busy = getattr(j, "sync_busy", None)          # (what, 0..1) while checking
        delay = float(getattr(j, "audio_delay_ms", 0) or 0)
        editable = self._volume_editable()
        self.sync.set_busy(busy is not None)
        if busy is not None:
            what, p = busy
            self.sync.setText(f"{what} {int(p * 100)}%")
            self.sync.set_edited(False)
            self.sync.setToolTip("Checking the lip sync… Click to stop.")
        else:
            self.sync.setText(f"{delay:+.0f} ms" if delay else "")
            self.sync.set_edited(bool(delay))
            if not editable:
                self.sync.setToolTip("Audio sync" + (f": sound shifted {delay:+.0f} ms" if delay else "") +
                                     " (can't change it while it's encoding or once it's encoded)")
            elif delay:
                self.sync.setToolTip(f"Audio sync: the sound is {'delayed' if delay > 0 else 'moved earlier'} by "
                                     f"{abs(delay):.0f} ms in the encode. Click to check again; right-click to "
                                     "go back to the file's own timing")
            else:
                self.sync.setToolTip("Audio sync: click to check whether the sound matches people's lips "
                                     "(takes a minute; offers a fix if it's off)")
        self.sync.setEnabled(editable and j.analysis is not None and j.analysis.source is not None
                             and j.analysis.source.a_index is not None)

    def eventFilter(self, obj, ev):
        if obj is self.vol and ev.type() == QEvent.Type.Wheel and self._volume_editable():
            step = 1.0 if ev.angleDelta().y() > 0 else -1.0 if ev.angleDelta().y() < 0 else 0.0
            if step:
                self.volume_changed.emit(self.job, max(-20.0, min(20.0, round(self._volume() + step))))
            ev.accept()
            return True
        return super().eventFilter(obj, ev)

    def _has_opensubs(self) -> bool:
        a = self.job.analysis
        if a is None:
            return False
        try:
            return any(st.get("origin") == "OpenSubtitles" for st in an.resolve_sub_streams(a, self.job.sub_streams))
        except Exception:
            return False

    def refresh(self, summary=None, segments=None):
        j = self.job
        self.clear_btn.set_kind("cancel",
            "Cancel this encode (the queue moves on to the next movie)" if j.state == RUNNING else
            "Clear from the list (the encoded movie is kept in the Upload tab)" if j.state == DONE else
            "Clear from the list (no files are touched)")
        done = j.state == DONE and bool((j.result or {}).get("folder"))
        self.trash.set_kind("trash", "Delete the encoded movie from this PC, and clear it from the list" if done
                            else "Delete the encoded movie (once it's encoded)")
        self.trash.setEnabled(done)
        vol = self._volume()
        self.vol.setText(f"Vol {vol:+g} dB" if vol else "Vol 0 dB")
        self.vol.set_edited(bool(vol))          # aqua, as in the preview; thick outline when changed
        self.vol.setEnabled(self._volume_editable())
        self.vol.setToolTip("Volume boost for this movie (every stream that doesn't have its own): click for "
                            "levels, or scroll over it. Right-click: back to 0 dB" if self._volume_editable() else
                            "Volume boost (can't change it while it's encoding or once it's encoded)")
        ch = self._channels()
        self.ch.setText(self.CHANNEL_NAMES[ch])
        changed = ch != self._channel_options()[0]
        self.ch.set_edited(bool(changed))
        self.ch.setEnabled(self._volume_editable() and j.analysis is not None)
        self.ch.setToolTip("Audio channels: click to change (the default is the most the source has, up to 5.1; "
                           "never upmixed). Right-click: back to the default" if self._volume_editable() else
                           "Audio channels (can't change them while it's encoding or once it's encoded)")
        self._refresh_sync()
        if segments is not None:
            self.bar.set_segments(segments)
        meta = j.analysis.meta if j.analysis and j.analysis.meta else None
        name = f"{meta['title']} ({meta['year']})" if meta and meta.get("year") else (
            meta["title"] if meta else j.search_title or Path(j.path).stem)
        self.title.setText(name)
        title_only = meta["title"] if meta else (j.search_title or Path(j.path).stem)
        if j.state == RUNNING:
            self.title.set_editable(False, why_not="Can't rename while it's encoding")
        elif j.state == DONE:
            self.title.set_editable(False, why_not="Encoded: rename it in the Upload tab")
        else:
            self.title.set_editable(True, title_only)
        self.file.setText(Path(j.path).name)
        self.copy_mark.setVisible(bool(j.copy_n))
        self.setToolTip(j.path)
        _clear_layout(self.state_slot)
        kind, text = STATE_PILL.get(j.state, ("neutral", j.state))
        if j.state == RUNNING:
            self.bar.set_progress(j.progress)
            text = f"{j.status} · {self.bar.segment_progress()[1] * 100:.0f}%"   # % of the current step
            left = job_eta_text(j)
            if left:
                text += f" · {left}"
        self.state_slot.addWidget(Pill(text, kind, small=True, tooltip=j.error or ""))
        if summary is not None and summary != self._summary_key:
            self._summary_key = summary
            _clear_layout(self.pills_lay)
            n_video = 0
            for k, t in summary:
                if "warning" in t:             # jump to the warnings in the preview
                    wp = Pill(t, k, small=True, clickable=True, tooltip="Show the warnings")
                    wp.setToolTip("Click to show these warnings in the preview")
                    wp.clicked.connect(lambda j=self.job: self.warnings_clicked.emit(j))
                    self.pills_lay.addWidget(wp)
                elif k in ("encode", "sub") or t == "no subs":   # a video stream / the subtitles
                    target = ("video", n_video) if k == "encode" else ("sub", 0)
                    n_video += k == "encode"
                    edited = k == "encode" and t.endswith(" *")       # changed for this stream: thick outline
                    sp = Pill(t[:-2] if edited else t, "ready_soft" if k == "sub" else k, small=True,
                              clickable=True, edited=edited)
                    sp.setToolTip("No subtitle track chosen: click to add one" if t == "no subs" else
                                  ("Bitrate changed for this stream. " if edited else "")
                                  + "Click to change this stream's bitrate" if k == "encode" else
                                  "Click to edit the subtitle tracks")
                    sp.clicked.connect(lambda j=self.job, tg=target: self.stream_clicked.emit(j, *tg))
                    sp.right_clicked.connect(lambda j=self.job, tg=target: self.stream_reset.emit(j, *tg))
                    if k == "sub" and self._has_opensubs():
                        sp.set_cloud()                 # some tracks come from OpenSubtitles
                        sp.setToolTip(sp.toolTip() + "\n☁ Includes subtitles downloaded from OpenSubtitles")
                    sp.setToolTip(sp.toolTip() + "\nRight-click: back to the default")
                    self.pills_lay.addWidget(sp)
                elif k == "loading":                   # analysing: a blank pill with "...", pulsing
                    self.pills_lay.addWidget(theme.LoadingPill(int(t)))
                elif k == "meta":                      # metadata: missing / searching / found (see MetaPill)
                    mp = theme.MetaPill(t, getattr(self.job, "meta_note", "") or "")
                    mp.clicked.connect(lambda j=self.job: self.meta_clicked.emit(j))
                    self.pills_lay.addWidget(mp)
                else:
                    self.pills_lay.addWidget(Pill(t, k, small=True))
            self.pills_lay.addStretch(1)
        self.spinner.pause_key = "encode" if j.state == RUNNING else None   # a pause sign while paused
        self.spinner.set_running(j.state in (ANALYZING, RUNNING))
        self.set_done(j.state == DONE)           # finished: the whole card turns green
        self.set_failed(j.state in (FAILED, BAD))  # failed (or unreadable): red
        self.set_running(j.state == RUNNING)     # processing: the in-progress colour
        self.bar.setVisible(j.state in (RUNNING, DONE, FAILED, CANCELLED) and j.progress > 0)
        self.bar.set_progress(j.progress, failed=j.state in (FAILED, CANCELLED))


# ============================================================================ preview panel
class PreviewPanel(QWidget):
    changed = Signal(object)         # job whose overrides changed
    apply_all = Signal(object)       # job whose overrides should be copied to all editable jobs
    lookup = Signal(object, str, object)

    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.win = window
        self.job: Job | None = None
        self._loading = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        # empty state
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.addStretch(1)
        e1 = _label("Nothing selected", "H2")
        e1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        e2 = _label("Select a movie in the queue to preview its conversion.", "Muted")
        e2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(e1)
        el.addWidget(e2)
        el.addStretch(2)
        self.stack.addWidget(empty)

        # content: scrolling preview on top, static "defaults" zone below it
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hbar = scroll.horizontalScrollBar()           # never scrolled sideways (content always fits)
        hbar.valueChanged.connect(lambda v, b=hbar: v and b.setValue(0))
        body = QWidget()
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(8, 8, 8, 8)        # with the box's 2 px padding: 10 px all round
        self.body.setSpacing(10)
        scroll.setWidget(body)
        scroll.setObjectName("PreviewScroll")
        # The scroll bar sits halfway between the cards and the edge (like the card lists): while it's
        # shown, the cards give up their right margin to it, so both sides stay even.
        scroll.verticalScrollBar().rangeChanged.connect(
            lambda _lo, hi: self.body.setContentsMargins(8, 8, 0 if hi > 0 else 8, 8))
        pl.addWidget(scroll, 1)
        self.scroll = scroll
        self.fade = theme.BottomFade(scroll)          # cards fade out above the defaults zone
        self.dim = theme.FocusDim(scroll, painted=scroll.viewport())   # faded + greyer when not in use
        self.warn_card = None
        self._warn_elevated = False
        self._shown_job = None
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)   # safe place to park focus during rebuilds
        self.stack.addWidget(page)
        self.streams = StreamsController(self)

        # header
        self.h_title = _label(name="H1", wrap=True)
        self.h_file = _label(name="Faint", wrap=True)
        self.h_pills = PillRow()
        self.h_pills_lay = self.h_pills.flow
        search = QHBoxLayout()
        search.setSpacing(6)
        self.q_title = QLineEdit()
        self.q_title.setPlaceholderText("Search title")
        self.q_year = QLineEdit()
        self.q_year.setPlaceholderText("Year")
        self.q_year.setFixedWidth(64)
        self.q_btn = QPushButton("Look up")
        self.q_btn.clicked.connect(self._lookup)
        self.q_title.returnPressed.connect(self._lookup)
        self.q_year.returnPressed.connect(self._lookup)
        search.addWidget(self.q_title, 1)
        search.addWidget(self.q_year)
        self.lookup_spin = Spinner(16)
        search.addWidget(self.lookup_spin)
        search.addWidget(self.q_btn)
        header = QFrame()
        header.setObjectName("Card")
        hl = QVBoxLayout(header)
        hl.setContentsMargins(16, 14, 16, 14)
        hl.setSpacing(6)
        hl.addWidget(self.h_title)
        hl.addWidget(self.h_file)
        hl.addWidget(self.h_pills)
        hl.addSpacing(4)
        hl.addLayout(search)
        names_row = QHBoxLayout()
        names_row.setSpacing(8)
        names_row.addWidget(_label("Saved as", "Faint"))
        self.h_names = _label()
        self.h_names.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        names_row.addWidget(self.h_names, 1)
        hl.addLayout(names_row)
        self.body.addWidget(header)

        # dynamic sections
        self.dyn = QVBoxLayout()
        self.dyn.setSpacing(10)
        self.body.addLayout(self.dyn)

        # defaults zone (static, below the scrolling preview)
        card = QFrame()
        card.setObjectName("SubCard")
        outer_adj = QVBoxLayout(card)
        outer_adj.setContentsMargins(14, 11, 14, 14)
        outer_adj.setSpacing(10)
        adj_head = QHBoxLayout()
        sect = _label("DEFAULTS FOR EVERY STREAM", "Section")
        sect.setToolTip("Stream edits (thick outline) override these")
        adj_head.addWidget(sect)
        adj_head.addStretch(1)
        hint = _label("Stream edits (thick outline) override these", "Faint")
        self._adj_hint = hint
        hint.setWordWrap(True)                      # (narrow preview: wraps instead of holding it wide)
        hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hint.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        adj_head.addWidget(hint, 1)
        outer_adj.addLayout(adj_head)
        g = QGridLayout()
        outer_adj.addLayout(g)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        self.preset = QComboBox()
        self.preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset.setMinimumContentsLength(14)     # long preset names elide instead of widening the panel
        self.preset.currentTextChanged.connect(self._preset_changed)
        self.vb = [QSpinBox(), QSpinBox()]
        self.vb_lbl = [_label(name="Muted"), _label(name="Muted")]
        for sp in self.vb:
            sp.setRange(300, 60000)
            sp.setSingleStep(100)
            sp.setSuffix(" kbps")
            sp.valueChanged.connect(self._edited)
        self.channels = QComboBox()
        self.channels.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.channels.setMinimumContentsLength(10)
        for k, t in enc.CHANNEL_CHOICES.items():
            self.channels.addItem(t, k)
        self.channels.currentIndexChanged.connect(self._edited)
        self.volume = QDoubleSpinBox()
        self.volume.setRange(-20, 20)
        self.volume.setSingleStep(0.5)
        self.volume.setDecimals(1)
        self.volume.setSuffix(" dB")
        self.volume.valueChanged.connect(self._edited)
        self.drc = QDoubleSpinBox()
        self.drc.setRange(0, 20)
        self.drc.setSingleStep(0.5)
        self.drc.setDecimals(1)
        self.drc.setSpecialValueText("Off")
        self.drc.setToolTip("Dynamic range compression ratio (N:1). Above -24 dBFS, every N dB of input becomes\n"
                            "1 dB of output, with automatic make-up gain. Quiet dialogue comes up and loud\n"
                            "effects come down. 0 = off. Default 6.")
        self.drc.valueChanged.connect(self._edited)
        # roomy enough for real values ("3200 kbps", "-12.5 dB"), not for the widest possible one, so the
        # box fits two settings per row in the (narrower) default preview
        for sp in (*self.vb, self.volume, self.drc):
            sp.setMinimumWidth(92)
        self.channels.setMinimumContentsLength(6)
        # wide: a compact 3-row grid (preset | video bitrates + channels | DRC, volume + buttons);
        # narrow (a slim preview): one label + field per row (see _place_adjust_buttons)
        self._adj_labels = {"preset": _label("Preset", "Muted"), "channels": _label("Channels", "Muted"),
                            "drc": _label("DRC ratio", "Muted"), "volume": _label("Volume", "Muted")}
        btns = QHBoxLayout()
        self.reset_btn = QPushButton("↺  Reset to preset")
        self.reset_btn.setObjectName("Flat")
        self.reset_btn.setToolTip("Back to the master preset's values (Settings → Encoding presets)")
        self.reset_btn.clicked.connect(self._reset)
        self.all_btn = QPushButton("Apply to all queued")
        self.all_btn.setToolTip("Use these defaults on this movie and every waiting movie, replacing\n"
                                "per-stream edits of bitrate, channels, volume and DRC")
        self.all_btn.clicked.connect(lambda: self.job and self.apply_all.emit(self.job))
        btns.addStretch(1)
        for b in (self.reset_btn, self.all_btn):
            b.setMinimumWidth(b.sizeHint().width())      # never clipped in a narrow window
            btns.addWidget(b)
        self.adjust_card = card
        self._adj_grid, self._adj_btns, self._btns_wide = g, btns, None
        self._layout_adjust("narrow")
        narrow_min = g.minimumSize().width()
        self._layout_adjust("medium")
        self._medium_min = g.minimumSize().width() + 2
        self._layout_adjust("wide")
        self._wide_min = g.minimumSize().width() + 2
        # the box may be as narrow as its one-per-row layout needs (it switches when the preview is slim)
        cm = card.layout().contentsMargins() if card.layout() else None
        card.setMinimumWidth(narrow_min + (cm.left() + cm.right() if cm else 30) + 2)
        zone = _ResizeWatch(self._place_adjust_buttons)
        zl = QVBoxLayout(zone)
        zl.setContentsMargins(8, 8, 8, 8)            # lines up with the scrolling cards and the scroll bar
        zl.addWidget(card)
        pl.addWidget(zone)
        self.body.addStretch(1)

    def _place_adjust_buttons(self, zone_width: int):
        """The defaults box: the compact grid when it fits, else one setting per row (a slim preview)."""
        room = zone_width - 16 - 30                       # zone and card margins
        self._layout_adjust("wide" if room >= self._wide_min else
                            "medium" if room >= self._medium_min else "narrow")

    def _layout_adjust(self, mode: str):
        """wide: preset | 2 bitrates + channels | DRC, volume + buttons. medium: two settings per row.
        narrow: one per row."""
        if mode == self._btns_wide:
            return
        self._btns_wide = mode
        wide = mode == "wide"
        if getattr(self, "_adj_hint", None) is not None:
            self._adj_hint.setVisible(mode == "wide")     # narrower: the hint is the heading's tooltip
        g, L = self._adj_grid, self._adj_labels
        for wdg in (L["preset"], self.preset, self.vb_lbl[0], self.vb[0], self.vb_lbl[1], self.vb[1],
                    L["channels"], self.channels, L["drc"], self.drc, L["volume"], self.volume):
            g.removeWidget(wdg)
        g.removeItem(self._adj_btns)
        for c in range(6):
            g.setColumnStretch(c, 0)
        if wide:
            g.addWidget(L["preset"], 0, 0)
            g.addWidget(self.preset, 0, 1, 1, 5)
            g.addWidget(self.vb_lbl[0], 1, 0)
            g.addWidget(self.vb[0], 1, 1)
            g.addWidget(self.vb_lbl[1], 1, 2)
            g.addWidget(self.vb[1], 1, 3)
            g.addWidget(L["channels"], 1, 4)
            g.addWidget(self.channels, 1, 5)
            g.addWidget(L["drc"], 2, 0)
            g.addWidget(self.drc, 2, 1)
            g.addWidget(L["volume"], 2, 2)
            g.addWidget(self.volume, 2, 3)
            g.addLayout(self._adj_btns, 2, 4, 1, 2)
            for c in (1, 3, 5):
                g.setColumnStretch(c, 1)
        elif mode == "medium":
            g.addWidget(L["preset"], 0, 0)
            g.addWidget(self.preset, 0, 1, 1, 3)
            pairs = [(self.vb_lbl[0], self.vb[0]), (self.vb_lbl[1], self.vb[1]),
                     (L["drc"], self.drc), (L["volume"], self.volume)]
            for k, (lab, fld) in enumerate(pairs):
                r, c = 1 + k // 2, (k % 2) * 2
                g.addWidget(lab, r, c)
                g.addWidget(fld, r, c + 1)
            g.addWidget(L["channels"], 3, 0)                 # the widest choice gets a row of its own
            g.addWidget(self.channels, 3, 1, 1, 3)
            g.addLayout(self._adj_btns, 4, 0, 1, 4)
            for c in (1, 3):
                g.setColumnStretch(c, 1)
        else:
            rows = [(L["preset"], self.preset), (self.vb_lbl[0], self.vb[0]), (self.vb_lbl[1], self.vb[1]),
                    (L["channels"], self.channels), (L["drc"], self.drc), (L["volume"], self.volume)]
            for r, (lab, fld) in enumerate(rows):
                g.addWidget(lab, r, 0)
                g.addWidget(fld, r, 1)
            g.addLayout(self._adj_btns, len(rows), 0, 1, 2)
            g.setColumnStretch(1, 1)

    # ------------------------------------------------------------ binding
    def show_job(self, job: Job | None):
        self.job = job
        if job is None:
            self.stack.setCurrentIndex(0)
            return
        self.stack.setCurrentIndex(1)
        self._loading = True
        s = self.win.settings
        self.preset.blockSignals(True)
        self.preset.clear()
        self.preset.addItems([p["name"] for p in s["presets"]])
        self.preset.setCurrentText(job.preset_name)
        self.preset.blockSignals(False)
        if job.overrides is None:
            job.overrides = an.default_overrides(s, job.preset_name)
        self._load_overrides(job.overrides)
        self.q_title.setText(job.search_title)
        self.q_year.setText(str(job.search_year or ""))
        self._loading = False
        self.refresh()

    def _load_overrides(self, o: dict):
        was = self._loading
        self._loading = True
        versions = get_preset(self.win.settings, self.job.preset_name)["versions"][:2]
        for i in range(2):
            label = versions[i].get("label", f"Version {i + 1}") if i < len(versions) else f"Version {i + 1}"
            self.vb_lbl[i].setText(f"{label} video")
            self.vb[i].setValue(int(o["video_kbps"][i]) if i < len(o["video_kbps"]) else 0)
            for wdg in (self.vb_lbl[i], self.vb[i]):      # a one-stream preset (Basic) has no second bitrate
                wdg.setVisible(i < len(versions))
        self.channels.setCurrentIndex(max(0, self.channels.findData(int(o.get("audio_channels", 2)))))
        self.volume.setValue(float(o.get("volume_db", 0)))
        self.drc.setValue(float(o.get("drc", 0)))
        self._loading = was

    def refresh(self):
        job = self.job
        if job is None:
            return
        s = self.win.settings
        editable = job.state in EDITABLE
        for wdg in (self.preset, *self.vb, self.channels, self.volume, self.drc, self.reset_btn,
                    self.q_title, self.q_year, self.q_btn):
            wdg.setEnabled(editable or (job.state == ANALYZING and wdg in (self.q_title, self.q_year)))
        self.all_btn.setEnabled(editable)

        a = job.analysis
        meta = a.meta if a else None
        if meta:
            self.h_title.setText(f"{meta['title']}" + (f"  ({meta['year']})" if meta.get("year") else ""))
        else:
            self.h_title.setText(job.search_title or Path(job.path).stem)
        self.h_file.setText(job.path)
        self.h_pills_lay.clear()
        kind, text = STATE_PILL.get(job.state, ("neutral", job.state))
        self.h_pills_lay.addWidget(Pill(job.status if job.state == RUNNING else text, kind))
        if meta:
            if meta.get("imdb_id"):
                self.h_pills_lay.addWidget(Pill(meta["imdb_id"], "accent", "IMDb ID"))
            for gname in (meta.get("genres") or [])[:3]:
                self.h_pills_lay.addWidget(Pill(gname, "neutral"))
            if meta.get("source") == "filename":
                self.h_pills_lay.addWidget(Pill("Title from filename", "warn"))
        if job.result:
            self.h_pills_lay.addWidget(Pill("In library", "copy", job.result["folder"]))
        self.h_pills._sync(self.h_pills.width())
        from .pipeline import job_names
        from .library import base_name, fmt_names
        nm = job_names(job, s)
        self.h_names.setText(f"<b>{base_name(nm)}</b>  ·  {fmt_names(s.get('folder_template') or '{slug}', nm)}/")

        # Keep the scroll position when the same movie is re-rendered (edits, added/removed streams).
        # Focus is parked on the panel first: if a button that's about to be deleted kept focus, Qt
        # would move focus to the next control and scroll the view to it (the "jumps to the bottom" bug).
        same = self._shown_job is job
        self._shown_job = job
        sb = self.scroll.verticalScrollBar()
        pos = sb.value() if same else 0
        fw = QApplication.focusWidget()
        if fw is not None and self.scroll.isAncestorOf(fw):
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.warn_card = None
        self._warn_elevated = False
        try:
            return self._build(job, a, s, editable)
        finally:
            sb.setValue(pos)
            for delay in (0, 30):       # again once the new cards have been laid out
                QTimer.singleShot(delay, lambda p=pos, sb=sb: sb.setValue(p))

    def _build(self, job, a, s, editable):
        _clear_layout(self.dyn)
        if job.state == ANALYZING or a is None:
            if job.state == BAD or job.analysis_error:
                self._section("PROBLEM", [("error", job.analysis_error or "Analysis failed")])
            else:
                card, cl = self._card("ANALYZING", grey=True)
                row = QHBoxLayout()
                row.setSpacing(10)
                sp = Spinner(18)
                sp.start()
                row.addWidget(sp)
                row.addWidget(_label("Reading streams, frame timing, audio bitrate and subtitles…", "Muted"), 1)
                cl.addLayout(row)
            return
        try:
            pv = an.build_preview(a, s, job.preset_name, job.overrides, job.video_streams, job.sub_streams)
        except Exception as e:  # never let a preview bug take the window down
            self._section("PROBLEM", [("error", f"Preview failed: {e}")])
            return
        self._section("SOURCE", pv.source + [("audio", f"Audio: {t}") for k, t in pv.audio[:1]] +
                      pv.audio[2:], grey=True)
        self.dyn.addSpacing(4)
        self.streams.build(self.dyn, pv, editable)
        self.dyn.addSpacing(4)
        if pv.warnings:
            n = sum(1 for k, _ in pv.warnings if k in ("warn", "error"))
            elevated = any(k == "error" for k, _ in pv.warnings)   # a red, raised warnings box
            card, cl = self._card("WARNINGS", right=f"{n} to check" if n else "notes only")
            self.warn_card = card
            self._warn_elevated = elevated
            if elevated:
                r, g, b = theme.PILLS["error"][1]
                card.setStyleSheet(f"QFrame#Card {{ background: rgba({r},{g},{b},0.10); "
                                   f"border: 1px solid rgba({r},{g},{b},0.60); "
                                   f"border-radius: {theme.RADIUS_CARD}px; }}")
            cl.setSpacing(7)
            for kind, text in pv.warnings:
                row = QHBoxLayout()
                row.setSpacing(8)
                tag = Pill({"error": "Error", "warn": "Warning"}.get(kind, "Note"), kind, small=True)
                row.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
                row.addWidget(_label(text, wrap=True), 1)
                cl.addLayout(row)
        return pv

    def scroll_to_warnings(self):
        """Bring the warnings card into view and pulse it."""
        def go():
            card = self.warn_card
            if card is None:
                return
            self.dim.hold(3000)            # bright while the warning pulses, then fade back if idle
            self.fade.suppress(3000)       # nothing drawn over it while it pulses
            self.scroll_into_view(card)
            theme.pulse(card, theme.PILLS["error"][1] if self._warn_elevated else (240, 140, 60))
        QTimer.singleShot(60, go)       # after the preview has been rebuilt and laid out

    FOCUS_PILLS = {"video": ("max_height", "video_bitrate_kbps", "encoder"), "sub": ("language",)}

    def focus_stream(self, kind: str, n: int):
        """Scroll to stream card ``n`` ("video" / "sub"), pulse it (neutral) and pulse the pills on it
        that can be clicked to change it (resolution, bitrate and format; a subtitle's language)."""
        def go():
            body = self.scroll.widget()          # (old cards from a previous rebuild linger hidden)
            cards = [c for c in body.findChildren(QFrame) if getattr(c, "_stream", None) and c.isVisibleTo(body)]
            card = next((c for c in cards if c._stream == (kind, n)), None)
            if card is None:
                card = next((c for c in cards if c._stream[0] == kind), None)
            if card is None:
                return
            self.dim.hold(3000)
            self.fade.suppress(3000)
            self.scroll_into_view(card)
            theme.pulse(card, theme.NEUTRAL_PULSE)
            for field in self.FOCUS_PILLS.get(kind, ()):
                pill = getattr(card, "_field_pills", {}).get(field)
                if pill is not None:
                    pill.pulse()
        QTimer.singleShot(60, go)       # after the preview has been rebuilt and laid out

    def scroll_into_view(self, w: QWidget):
        """Scroll the preview (vertically only) so ``w`` is fully visible and clear of the bottom fade.
        (QScrollArea.ensureWidgetVisible may also scroll sideways when the layout hasn't settled,
        e.g. right after switching tabs, which cut the content off on the left.)"""
        self.body.activate() if hasattr(self.body, "activate") else None
        bar = self.scroll.verticalScrollBar()
        top = w.mapTo(self.scroll.widget(), w.rect().topLeft()).y()
        view_h = self.scroll.viewport().height()
        margin = self.fade.height() + 8
        if top - 8 < bar.value():
            bar.setValue(max(bar.minimum(), top - 8))
        elif top + w.height() + margin > bar.value() + view_h:
            bar.setValue(min(bar.maximum(), top + w.height() + margin - view_h))
        self.scroll.horizontalScrollBar().setValue(0)

    def _card(self, title: str, right: str = "", grey: bool = False, add: bool = True):
        """A self-contained card with its title inside. Grey (neutral) and brown cards alternate
        so neighbouring sections read as separate blocks."""
        card = QFrame()
        card.setObjectName("SubCard" if grey else "Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 11, 14, 13)
        cl.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(_label(title, "Section"))
        head.addStretch(1)
        if right:
            head.addWidget(_label(right, "Faint"))
        cl.addLayout(head)
        if add:
            self.dyn.addWidget(card)
        return card, cl

    def _section(self, title: str, pills, grey: bool = False):
        _card, cl = self._card(title, grey=grey)
        cl.addWidget(pill_row(pills))

    # ------------------------------------------------------------ edits
    def _edited(self, *_):
        if self._loading or self.job is None:
            return
        self.job.overrides = {
            "video_kbps": [self.vb[0].value(), self.vb[1].value()],
            "audio_channels": self.channels.currentData(),
            "volume_db": self.volume.value(),
            "drc": self.drc.value(),
        }
        self.changed.emit(self.job)

    def _preset_changed(self, name: str):
        if self._loading or self.job is None or not name:
            return
        self.win.set_job_preset(self.job, name)
        self._load_overrides(self.job.overrides)
        self.changed.emit(self.job)

    def _reset(self):
        if self.job is None:
            return
        self.job.overrides = an.default_overrides(self.win.settings, self.job.preset_name)
        self._load_overrides(self.job.overrides)
        self.changed.emit(self.job)

    def _lookup(self):
        if self.job is None:
            return
        if not self.win.settings.get("omdb_api_key", "").strip():
            self.win.remind_credentials("OMDb")               # no key: the bubble by the status dot
            return
        t = self.q_title.text().strip()
        y = self.q_year.text().strip()
        self.lookup_spin.start()
        self.q_btn.setEnabled(False)
        self.lookup.emit(self.job, t, int(y) if y.isdigit() else None)


# ============================================================================ main window
class _ResizeWatch(QWidget):
    """A plain container that reports its width whenever it's resized."""

    def __init__(self, on_width):
        super().__init__()
        self._on_width = on_width

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._on_width(self.width())


class DropOverlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        lay = QVBoxLayout(self)
        self.lb = QLabel("Drop to add to the queue")
        self.lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.lb)
        self.restyle()
        self.hide()

    def restyle(self):
        r, g, b = theme._rgb(theme.BG)
        self.setStyleSheet(f"DropOverlay {{ background: rgba({r},{g},{b},0.82); border: 3px dashed {theme.ACCENT};"
                           f" border-radius: {theme.RADIUS_PANEL}px; }}")
        self.lb.setStyleSheet(f"font-size: 16pt; font-weight: 600; color: {theme.ACCENT_HI}; background: transparent;")


_DRAG_EVENTS = frozenset((QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop, QEvent.Type.DragLeave))


class MainWindow(QMainWindow):
    _admin_checked = Signal()                     # background Bunny.net account-key check finished
    _bunny_checked = Signal(str, str)             # Bunny.net connection check: "ok" / "fail", message

    def __init__(self):
        super().__init__()
        self._keys_checking: set[str] = set()
        self._unseen_done: set[int] = set()       # movies that finished while another tab was shown
        self._tool_states: dict[str, str] = {}
        self._bunny_shield = False
        self._admin_checked.connect(self._update_tool_pills)
        theme.ATTENTION_HOOK = self.request_attention          # popups flash the taskbar button too
        QApplication.instance().applicationStateChanged.connect(self._app_state_changed)
        from . import updater as _upd
        self.setWindowTitle(f"{APP_NAME} {_upd.version_label()}")   # "1.2.0-Punished Robert"; dev builds: "1.2.0-dev · <commit>"
        from . import titlebar
        self.titlebar = titlebar.install(self)       # borderless, with a themed Windows 10 style title bar
        self.setMinimumSize(1100, 560)
        self._fit_to_screen()
        self.settings = load_settings()
        # Every start begins on the default preset (1080p + 720p, x264), whatever was picked last time;
        # picking another one in a preview still sticks until the app closes.
        from .config import DEFAULT_PRESETS
        if any(p.get("name") == DEFAULT_PRESETS[0]["name"] for p in self.settings.get("presets", [])):
            self.settings["active_preset"] = DEFAULT_PRESETS[0]["name"]
        self.jobs: list[Job] = []
        self._lock = threading.Lock()
        self.thread: QThread | None = None
        self.worker: Worker | None = None
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="analyze")
        self.bridge = Bridge()
        self.bridge.analyzed.connect(self._on_analyzed)
        self.bridge.meta_done.connect(self._on_meta)
        self.bridge.meta_early.connect(self._on_meta_early)
        self.app_log: list[str] = []
        self._items: dict[int, tuple[QListWidgetItem, JobItem]] = {}
        self._summaries: dict[int, list] = {}
        self._run_jobs: list[Job] = []
        self._activity: list[tuple[int, float] | None] = [None, None]   # (files, progress) per tab
        self._taskbar = None
        self._taskbar_errors = False

        central = QWidget()
        self.setCentralWidget(central)
        self._central = central
        self.robert = None                        # Settings → Theme → Robert background
        self._update_robert()
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 0)      # the top bar floats as its own card
        root.setSpacing(0)

        # ---- top bar
        top = QFrame()
        top.setObjectName("TopBar")
        self.top_bar = top
        self._compact_pills = False
        tl = QHBoxLayout(top)
        tl.setContentsMargins(16, 8, 10, 8)
        tl.setSpacing(10)
        brand = theme.TitleLabel("V4C Movie Master")     # Limelight, frosted gold
        tl.addWidget(brand)
        ver_lbl = _label(f"v{_upd.version_label()}", "Faint")
        ver_lbl.setToolTip(_upd.build_tooltip())
        tl.addWidget(ver_lbl)
        tl.addSpacing(18)
        self.nav_encode = theme.NavButton("Encode")
        self.nav_library = theme.NavButton("Upload")
        # Each tab gets an (error) badge and a status badge: queue progress while busy, ✔ when done.
        self.badges: list[tuple[theme.TabBadge, theme.TabBadge]] = []
        self._badge_timers: list[QTimer] = []
        for i, b in enumerate((self.nav_encode, self.nav_library)):
            b.clicked.connect(lambda _=False, i=i: self.show_page(i))
            tl.addWidget(b)
            err, st = theme.TabBadge(20, "error"), theme.TabBadge(20)
            st.pause_key = ("encode", "upload")[i]
            b.add_badge(err)            # inside the tab button, red ! left of the status circle
            b.add_badge(st)
            self.badges.append((err, st))
            tm = QTimer(self)
            tm.setSingleShot(True)
            tm.timeout.connect(lambda i=i: self._clear_badges(i, only_finished=True))
            self._badge_timers.append(tm)
        self.nav_settings = theme.NavButton("Settings")
        self.update_badge = theme.TabBadge(20)          # up arrow: an update is waiting (Settings → Updates)
        self.nav_settings.add_badge(self.update_badge)
        # clicked while its page is still being built: the tab turns process yellow (see _build_settings_page)
        self._settings_building = False
        self.nav_settings.clicked.connect(lambda: self.show_page(2))
        self.nav_settings.installEventFilter(self)   # hover: start building the page before the click
        tl.addWidget(self.nav_settings)
        self.nav_encode.setChecked(True)
        tl.addStretch(1)
        # The status pills (FFmpeg, OCR, OpenSubtitles, OMDb, Bunny.net) were replaced by one glowing
        # status dot; _update_tool_pills still works out each one's state (Settings' tabs and the
        # Credentials section use them). _tool_pill() is kept for if the pills come back.
        self.status_dot = theme.StatusDot()
        self.status_dot.clicked.connect(self.toggle_bubble)    # shows / hides the help bubble
        tl.addWidget(self.status_dot)
        root.addWidget(top)

        # ---- body
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(10)
        split.setChildrenCollapsible(False)
        wrap = QWidget()
        wl = QHBoxLayout(wrap)
        wl.setContentsMargins(0, 12, 0, 12)
        wl.addWidget(split)
        self.pages = QStackedWidget()
        self.pages.addWidget(wrap)
        self.library = LibraryPage(self)
        self.library.count_changed.connect(self._library_count)
        self.library.activity.connect(lambda n, p: self._badge_busy(1, n, p))
        self.library.activity_finished.connect(lambda errs, total: self._badge_finished(
            1, errs, f"{total - errs} of {total} uploaded" + (f", {errs} failed" if errs else "")))
        self.pages.addWidget(self.library)
        self.settings_host = QWidget()           # page 2: Settings (built when first opened)
        self.settings_lay = QVBoxLayout(self.settings_host)
        self.settings_lay.setContentsMargins(0, 0, 0, 0)
        self.settings_page = None
        self.pages.addWidget(self.settings_host)
        root.addWidget(self.pages, 1)

        # left: queue
        left = QFrame()
        left.setObjectName("Panel")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 12, 12, 12)
        ll.setSpacing(8)
        lh = QHBoxLayout()
        lh.addWidget(_label("Queue", "H2"))
        self.count_lbl = _label("", "Badge")
        lh.addWidget(self.count_lbl)
        lh.addStretch(1)
        self.del_sel_btn = QPushButton("Delete selection")       # only while several cards are selected
        self.del_sel_btn.setObjectName("DeleteSel")
        self.del_sel_btn.setToolTip("Remove the selected movies from the queue (one being encoded stays)")
        self.del_sel_btn.clicked.connect(self.remove_selected)
        self.del_sel_btn.hide()
        lh.addWidget(self.del_sel_btn)
        add_btn = QPushButton("Add files…")
        add_btn.setObjectName("Flat")
        add_btn.clicked.connect(self.browse)
        lh.addWidget(add_btn)
        self.preview_btn = QPushButton()               # ☰: hide / show the preview panel
        self.preview_btn.setObjectName("Flat")
        self.preview_btn.setIcon(theme.menu_icon(theme.MUTED, expanded=True))
        self.preview_btn.setIconSize(QSize(30, 20))
        self.preview_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.preview_btn.clicked.connect(lambda: self.set_preview_visible(not self.preview_panel.isVisible()))
        lh.addWidget(self.preview_btn)
        ll.addLayout(lh)

        self.queue_stack = QStackedWidget()
        empty = QFrame()
        empty.setStyleSheet(f"QFrame {{ border: 2px dashed {theme.BORDER_HI}; border-radius: {theme.RADIUS_CARD}px;"
                            f" background: {theme.PANEL_HI}; }} QLabel {{ border: none; }}")
        el = QVBoxLayout(empty)
        el.addStretch(1)
        for text, name in (("Drop movies anywhere", "H2"),
                           ("mkv · mp4 · m2ts · avi · mov · vob · or whole folders", "Muted")):
            lb = _label(text, name)
            lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            el.addWidget(lb)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        bl = QHBoxLayout()
        bl.addStretch(1)
        bl.addWidget(browse)
        bl.addStretch(1)
        el.addSpacing(6)
        el.addLayout(bl)
        el.addStretch(2)
        self.queue_stack.addWidget(empty)
        self.list = theme.ReorderList()            # cards and the queue line can be dragged
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        theme.install_card_list(self.list)
        self.list.currentRowChanged.connect(self._selection_changed)
        self.list.itemDoubleClicked.connect(self._open_item)
        self.list.reordered.connect(self._on_reordered)
        self.list.itemSelectionChanged.connect(
            lambda: self.del_sel_btn.setVisible(len(self._selected_jobs()) > 1))
        self._subs_open = None                    # the queue card whose subtitle tracks are open (sub pill)
        self._line_item = None                    # the queue line's row (created with the first movie)
        self._line = None
        self._line_at = None                      # how many movies sit above the line
        self._anchor = None                       # the movie the queue continues from
        self._anchor_pos = 0
        self._stopping = False
        self.queue_stack.addWidget(self.list)
        ll.addWidget(self.queue_stack, 1)

        qb = QHBoxLayout()
        qb.setSpacing(6)
        # encode speed: a list that opens upwards (it sits at the bottom of the window)
        self.slow_box = theme.DropUpCombo()
        for key, label in enc.ENCODE_SPEEDS:
            self.slow_box.addItem(label, key)
        self.slow_box.setToolTip("Slow (default): x264's \"slower\" preset, two passes: the best quality.\n"
                                 "Fast: the \"medium\" preset, about twice as fast, a slightly softer picture for the\n"
                                 "same file size. Turbo: like Fast but one pass per video stream: quickest, and the\n"
                                 "bitrate is spent less evenly (busy scenes get worse).\n"
                                 "Applies to movies that start encoding after you change it.")
        self.slow_box.setCurrentIndex(max(0, self.slow_box.findData(enc.encode_speed(self.settings))))
        self.slow_box.currentIndexChanged.connect(lambda _i: self._speed_changed(self.slow_box.currentData()))
        qb.addWidget(self.slow_box)
        qb.addStretch(1)
        ll.addLayout(qb)
        run = QHBoxLayout()
        self.cancel_btn = QPushButton("Stop")
        self.cancel_btn.setObjectName("Danger")
        self.cancel_btn.setIcon(theme.stop_icon())
        self.cancel_btn.setIconSize(QSize(15, 15))
        self.cancel_btn.setMinimumHeight(34)
        self.cancel_btn.clicked.connect(self.stop)
        self.cancel_btn.setEnabled(False)
        self.pause_btn = theme.PauseButton("encoding")
        self.pause_btn.toggled_pause.connect(self._pause_encoding)
        self.pause_btn.setEnabled(False)
        self.encode_btn = QPushButton("Encode")
        self.encode_btn.setObjectName("GoSoft")
        theme.go_icons(self.encode_btn, theme.play_icon, soft=True)
        self.encode_btn.setIconSize(QSize(16, 16))
        self.encode_btn.setMinimumHeight(34)
        self.encode_btn.setToolTip("Encode the selected movie. The queue line moves under it: movies between\n"
                                   "it and the line are encoded next.")
        self.encode_btn.clicked.connect(lambda: self.start_single())
        self.start_btn = QPushButton("Encode Queue")
        self.start_btn.setObjectName("Go")
        theme.go_icons(self.start_btn, theme.queue_icon, soft=False)
        self.start_btn.setIconSize(QSize(18, 18))
        self.start_btn.setMinimumHeight(34)
        self.start_btn.setToolTip("Encode every Ready movie from the top. The queue line moves to the bottom.")
        self.start_btn.clicked.connect(lambda: self.start())
        run.addWidget(self.cancel_btn)
        run.addWidget(self.pause_btn)
        run.addWidget(self.encode_btn)
        run.addWidget(self.start_btn, 1)                # takes what's left
        self.encode_btn.setMinimumWidth(self.encode_btn.sizeHint().width() + 16)   # a little wider
        ll.addLayout(run)
        split.addWidget(left)

        # right: preview + log
        right = QFrame()
        right.setObjectName("Panel")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 6, 12, 12)      # even margins: the tab content sits inset like a window
        self.tabs = QTabWidget()
        self.tabs.setObjectName("Inner")
        self.preview = PreviewPanel(self)
        self.preview.changed.connect(self._overrides_changed)
        self.preview.apply_all.connect(self._apply_all)
        self.preview.lookup.connect(self._lookup)
        self.tabs.addTab(self.preview, "Preview")
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(20000)
        f = self.log_view.font()
        f.setFamily("Consolas")
        self.log_view.setFont(f)
        self.log_view.setObjectName("Log")
        self.tabs.addTab(self.log_view, "Log")
        rl.addWidget(self.tabs)
        split.addWidget(right)
        # The preview is about 40 % narrower than it used to be by default (≈ 39 % of the width), can be
        # dragged much narrower (its defaults box goes one setting per row), and hidden with ☰. Both
        # are remembered.
        self.split, self.preview_panel = split, right
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([800, 520])
        split.splitterMoved.connect(lambda *_: self._split_save.start())
        self._split_save = QTimer(self)
        self._split_save.setSingleShot(True)
        self._split_save.setInterval(500)
        self._split_save.timeout.connect(self._save_split)
        QTimer.singleShot(0, self._restore_split)

        # drag & drop anywhere in the window
        self.overlay = DropOverlay(central)
        # reminder bubble beside the status dot (missing credentials / packages); fades out by itself
        self.bubble = theme.SpeechBubble(central)
        self.bubble.top_widget = self.top_bar             # its top is flush with the top bar's
        self.bubble.action.connect(self._bubble_action)
        self._bubble_hide = QTimer(self)
        self._bubble_hide.setSingleShot(True)
        self._bubble_hide.setInterval(25000)
        self._bubble_hide.timeout.connect(self.bubble.fade_out)
        self._bunny_checked.connect(self._on_bunny_checked)
        self._overlay_timer = QTimer(self)
        self._overlay_timer.setSingleShot(True)
        self._overlay_timer.timeout.connect(self.overlay.hide)
        self.setAcceptDrops(True)
        QApplication.instance().installEventFilter(self)

        QShortcut(QKeySequence.StandardKey.Delete, self.list, activated=self.remove_selected)
        self._reload_presets()
        self._update_tool_pills()
        self._update_counts()
        self._library_count(sum(1 for p in self.library.packages if not p.upload))
        self.log_app("Ready. Drop movie files anywhere on the window.")
        QTimer.singleShot(400, self._first_run_ffmpeg_check)
        QTimer.singleShot(700, self.check_bunny)       # the status dot (and the launch reminder) follow it
        self._init_updates()

    # ------------------------------------------------------------------ pages
    def show_page(self, i: int):
        cur = self.pages.currentIndex()
        if cur == 2 and i != 2 and not self._leave_settings():
            self.nav_settings.setChecked(True)      # stay: the click toggled the other tab button
            for n, b in enumerate((self.nav_encode, self.nav_library)):
                b.setChecked(False)
            return
        if i == 2 and cur != 2:
            self._ensure_settings_page(clicked=True)
        self.pages.setCurrentIndex(i)
        self.nav_encode.setChecked(i == 0)
        self.nav_library.setChecked(i == 1)
        self.nav_settings.setChecked(i == 2)
        if i < 2:
            self._clear_badges(i, only_finished=True)
        if i == 1 and self.settings.get("library_auto_refresh", True):
            self.library.auto_refresh()
        self._pulse_unseen(i)

    # ------------------------------------------------------------------ tab badges
    def _badge_busy(self, i: int, remaining: int, progress: float):
        err, st = self.badges[i]
        if st.state != "busy":
            err.clear()
            self._badge_timers[i].stop()
        st.set_busy(remaining, progress)
        total = len(self._encode_run()) if i == 0 else self.library._run.get("total", 0)
        self._activity[i] = (max(1, total), progress)
        self._update_taskbar()

    def _badge_finished(self, i: int, errors: int, tip: str):
        err, st = self.badges[i]
        st.set_done(tip)
        self._activity[i] = None
        self._taskbar_errors = self._taskbar_errors or bool(errors)
        self._update_taskbar()
        if not any(self._activity):
            self.request_attention()               # the bar filled up: flash until the app is focused
        if errors:
            err.set_done(f"{errors} failed. See the log.")
        if self.pages.currentIndex() == i:          # already looking at it: clear after a moment
            self._badge_timers[i].start(4000)

    # ------------------------------------------------------------------ taskbar progress
    def _update_taskbar(self):
        """The bar behind the app's taskbar button: overall progress of every encode and upload
        still running, weighted by number of files. Red if something failed (until the window is
        next activated), gone when all is done."""
        if self._taskbar is None:
            from .taskbar import TaskbarProgress
            self._taskbar = TaskbarProgress(int(self.winId()), self)
        runs = [a for a in self._activity if a]
        if runs:
            files = sum(n for n, _ in runs)
            frac = sum(n * p for n, p in runs) / files
            (self._taskbar.error if self._taskbar_errors else self._taskbar.set)(frac)
        elif self._taskbar_errors and not self.isActiveWindow():
            self._taskbar.error(1.0)
        else:
            self._taskbar_errors = False
            self._taskbar.clear()

    def request_attention(self):
        """Something wants you (everything finished, or a question popped up): flash the taskbar
        button until the app is in front, unless it already is."""
        if QApplication.applicationState() == Qt.ApplicationState.ApplicationActive:
            return
        if self._taskbar is None:
            self._update_taskbar()
        self._taskbar.attention(True)

    def _app_state_changed(self, state):
        if state == Qt.ApplicationState.ApplicationActive and self._taskbar is not None \
                and self._taskbar.flashing:
            self._taskbar.attention(False)         # seen it (any of the app's windows): stop flashing

    def _resync_rows(self):
        """Every card's row the card's own height, and the list laid out afresh (cards placed back in
        their rows). Cheap; done when the window comes back to the front, in case anything left a card
        out of step with its row (it showed as cards drawn too big and cut off, until a drag)."""
        for item, w in list(self._items.values()):
            try:
                h = max(JobItem.ROW_HEIGHT, w.minimumHeight())
            except RuntimeError:
                continue
            if item.sizeHint().height() != h:
                item.setSizeHint(QSize(100, h))
        self.list.doItemsLayout()
        lib = getattr(self, "library", None)
        for lst in (getattr(lib, "local_list", None), getattr(lib, "server_list", None)):
            if lst is not None:
                lst.doItemsLayout()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            QTimer.singleShot(0, self._resync_rows)
        if e.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and self._taskbar_errors \
                and not any(self._activity):
            self._taskbar_errors = False      # seen it: the red bar goes
            self._update_taskbar()

    def _clear_badges(self, i: int, only_finished: bool = False):
        for b in self.badges[i]:
            if not only_finished or b.finished():
                b.clear()

    def _encode_run(self) -> list[Job]:
        """The jobs in the current (or last) queue run: the ones it took, plus the ones still between
        it and the queue line (cards dragged in or out are counted as they are now)."""
        if self.thread is not None:
            with self._lock:
                rng = list(self._queue_range())
            for j in rng:
                if j.state in (READY, ANALYZING, RUNNING) and j not in self._run_jobs:
                    self._run_jobs.append(j)
            self._run_jobs = [j for j in self._run_jobs if j.state not in (READY, ANALYZING) or j in rng]
        return [j for j in self._run_jobs if j in self.jobs]

    def _update_encode_badge(self):
        if self.thread is None:
            return
        run = self._encode_run()
        if not run:
            return
        finished = sum(1 for j in run if j.state in (DONE, FAILED, CANCELLED, BAD))
        running = sum(j.progress for j in run if j.state == RUNNING)
        self._badge_busy(0, len(run) - finished, (finished + running) / len(run))

    def _library_count(self, not_uploaded: int):
        self.nav_library.setToolTip(f"{not_uploaded} encoded movie(s) waiting to be uploaded"
                                    if not_uploaded else "Encoded movies and the server")

    # ------------------------------------------------------------------ ffmpeg
    def _ffmpeg_ok(self) -> bool:
        s = self.settings
        return bool(ff.find_tool("ffmpeg", s.get("ffmpeg_path", "")) and
                    ff.find_tool("ffprobe", s.get("ffprobe_path", "")))

    def _first_run_ffmpeg_check(self):
        if self._ffmpeg_ok():
            return
        box = QMessageBox(self)
        box.setWindowTitle("ffmpeg needed")
        box.setStyleSheet("QLabel { min-width: 380px; }")
        box.setText("<b>ffmpeg isn't installed yet.</b>")
        box.setInformativeText("V4C Movie Master needs ffmpeg and ffprobe to read and convert movies.\n\n"
                               "Download them now? (about 90 MB, installed just for this app)")
        dl = box.addButton("Download", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is dl:
            self.download_ffmpeg()

    def download_ffmpeg(self):
        from .ffmpeg_dialog import download_ffmpeg
        if download_ffmpeg(self, self.log_app):
            self.log_app("ffmpeg installed.")
            self._update_tool_pills()
            for j in self.jobs:            # retry files that couldn't be read without ffmpeg
                if j.state == BAD:
                    j.state, j.status, j.analysis_error = ANALYZING, "Analyzing", None
                    self._refresh_job(j)
                    self._analyze(j)

    def install_ocr(self):
        from .ffmpeg_dialog import install_tesseract
        if install_tesseract(self, self.log_app):
            self.log_app("Tesseract OCR installed.")
            self.ocr_changed()

    def ocr_changed(self):
        """Tesseract was installed or got new languages: refresh pills and every movie's preview."""
        self._update_tool_pills()
        tess = bs.find_tesseract(self.settings.get("tesseract_path", ""))
        langs = bs.tesseract_languages(tess) if tess else set()
        from .tesseract_setup import can_add_languages
        can_add = bool(tess) and can_add_languages(tess)
        for j in self.jobs:
            if j.analysis is not None:
                j.analysis.tesseract, j.analysis.tesseract_langs, j.analysis.tess_can_add = tess, langs, can_add
                self._refresh_job(j)

    # ------------------------------------------------------------------ drag & drop
    def eventFilter(self, obj, ev):
        t = ev.type()
        if t not in _DRAG_EVENTS:                 # fast exit: this filter sees every event in the app
            if t == QEvent.Type.Enter and obj is getattr(self, "nav_settings", None) \
                    and self.pages.currentIndex() != 2:
                QTimer.singleShot(0, self._ensure_settings_page)
            return False
        if t in _DRAG_EVENTS:
            w = obj if isinstance(obj, QWidget) else None
            if w is None or w.window() is not self:
                return False
            if t == QEvent.Type.DragLeave:
                self._overlay_timer.start(80)
                return False
            md = ev.mimeData()
            from .profiles import KEY_EXT, is_key_file
            if not md.hasUrls() or not any(Path(u.toLocalFile()).suffix.lower() in VIDEO_EXTS | {KEY_EXT, ".json"}
                                            or Path(u.toLocalFile()).is_dir() for u in md.urls()):
                return False
            ev.acceptProposedAction()
            if t == QEvent.Type.Drop:
                self._overlay_timer.stop()
                self.overlay.hide()
                keys = [u.toLocalFile() for u in md.urls() if is_key_file(u.toLocalFile())]
                for k in keys:                      # a key / login file: import it, like a movie is queued
                    self.import_key(k)
                paths = video_paths(md.urls())
                if paths:
                    self.add_files(paths, pulse=True)
            else:
                self._overlay_timer.stop()
                if not self.overlay.isVisible():
                    self.overlay.setGeometry(self.centralWidget().rect().adjusted(8, 8, -8, -8))
                    self.overlay.raise_()
                    self.overlay.show()
            return True
        return False

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_top_bar()
        if self.overlay.isVisible():
            self.overlay.setGeometry(self.centralWidget().rect().adjusted(8, 8, -8, -8))

    # ------------------------------------------------------------------ helpers
    def _redact(self, msg: str) -> str:
        from .vault import redact, settings_secrets
        return redact(msg, settings_secrets(self.settings))

    def log_app(self, msg: str):
        msg = self._redact(msg)
        line = f"[{datetime.now():%H:%M:%S}] {msg}"
        self.app_log.append(line)
        if len(self.app_log) > 6000:              # a long session: keep the recent part
            del self.app_log[:1000]
        if self.preview.job is None:
            self.log_view.appendPlainText(line)

    def log_job(self, job: Job, msg: str):
        msg = self._redact(msg)
        ts = datetime.now().strftime("%H:%M:%S")
        lines = [f"[{ts}] {ln}" for ln in (msg.splitlines() or [""])]
        job.log.extend(lines)
        if len(job.log) > 25000:                  # (the view keeps 20000 lines anyway)
            del job.log[:5000]
        if self.preview.job is job:
            for ln in lines:
                self.log_view.appendPlainText(ln)

    SHORT_NAMES = {"Subtitle OCR": "OCR", "Bunny.net": "Bunny", "OpenSubtitles": "OpenSubs"}

    def _fit_top_bar(self):
        """(Was: short pill names in a narrow window. The pills are gone; the bubble follows the dot.)"""
        if getattr(self, "bubble", None) is not None and self.bubble.isVisible():
            self.bubble.reposition()
        return
        if not hasattr(self, "top_bar"):
            return
        want = self._full_bar_width() > self.centralWidget().width() - 24
        if want != self._compact_pills:
            self._compact_pills = want
            self._update_tool_pills()

    def _full_bar_width(self) -> int:
        """Width the top bar needs with the full pill names."""
        w = self.top_bar.layout().sizeHint().width()
        if self._compact_pills:
            for p in self.tool_pills.findChildren(Pill):
                full = next((k for k, v in self.SHORT_NAMES.items() if v == p.text()), None)
                if full:
                    w += Pill(full).sizeHint().width() - p.sizeHint().width()
        return w

    def _tool_pill(self, text: str, kind: str, tip: str, tab: str, shield: bool = False) -> Pill:
        """A status pill in the top bar; clicking it opens that part of Settings."""
        full = text
        if self._compact_pills:
            text = self.SHORT_NAMES.get(text, text)
        p = Pill(text, kind, (f"{full}: " if text != full else "") + f"{tip}\nClick to open Settings → {tab}",
                 clickable=True, shield=shield)
        p.clicked.connect(lambda tab=tab: QTimer.singleShot(0, lambda: self.open_settings(tab)))
        return p

    def _update_robert(self):
        """Show or hide the Robert background (Settings → Theme)."""
        on = bool(self.settings.get("robert_background", True))
        evil = bool(self.settings.get("robert_evil", True))
        if on and self.robert is not None:
            self.robert.set_evil(evil)
        elif on and self.robert is None:
            if not theme.RobertBackground.image_path(evil).exists():
                return
            self.robert = theme.RobertBackground(self._central, evil)
            self.robert.show()
        elif not on and self.robert is not None:
            self.robert.hide()
            self.robert.deleteLater()
            self.robert = None

    def _bunny_admin_state(self) -> str | None:
        """Is the Bunny.net account (admin) API key accepted? Answered from this session's cache;
        the first time, it's checked in the background and the pills are redrawn when it's known."""
        from .bunny import BunnyStorage
        try:
            b = BunnyStorage(self.settings)
            state = b.cached_key_state()
        except Exception:
            return None
        if state is None and b.api_key not in self._keys_checking:
            self._keys_checking.add(b.api_key)

            def work(b=b):
                try:
                    b.check_api_key()
                except Exception:
                    pass
                self._admin_checked.emit()
            threading.Thread(target=work, daemon=True).start()
        return state

    def _update_tool_pills(self):
        """Work out each tool's / account's state (for the status dot, Settings' tabs and the
        Credentials section)."""
        s = self.settings
        ok_ff = bool(ff.find_tool("ffmpeg", s.get("ffmpeg_path", "")) and ff.find_tool("ffprobe", s.get("ffprobe_path", "")))
        ocr = bs.find_tesseract(s.get("tesseract_path", ""))
        os_ok = bool(s.get("opensubtitles_api_key", "").strip())
        key = bool(s.get("omdb_api_key", "").strip())
        bunny = self._bunny_configured()
        conn = getattr(self, "_bunny_conn", "")
        shield = bunny and self._bunny_admin_state() == "ok"
        self._tool_states = {
            "FFmpeg": "copy" if ok_ff else "error", "Subtitle OCR": "copy" if ocr else "warn",
            "OpenSubtitles": "copy" if os_ok else "warn", "OMDb": "copy" if key else "warn",
            "Bunny.net": "copy" if bunny and conn != "fail" else "error"}
        self._bunny_shield = shield
        if self.settings_page is not None:
            self.settings_page.set_section_states(self._tool_states, shield)
            self.settings_page.set_credentials_status(self.credentials_status())
        self._update_status_dot()

    # ------------------------------------------------------------------ status dot + reminder bubble
    def _bunny_configured(self) -> bool:
        return all(self.settings.get(k) for k in ("bunny_storage_zone", "bunny_storage_password", "bunny_cdn_hostname"))

    def credentials_status(self) -> dict:
        """name -> (state "ok" / "missing" / "error", text) for the dot, the bubble and Settings."""
        st = getattr(self, "_tool_states", {})
        conn, msg = getattr(self, "_bunny_conn", ""), getattr(self, "_bunny_msg", "")
        bunny = ("missing", "Not set up: needed for uploading") if not self._bunny_configured() else \
            ("error", f"Can't connect: {msg}" if msg else "Can't connect") if conn == "fail" else \
            ("ok", "Connected" if conn == "ok" else "Checking the connection…")
        return {
            "Bunny.net": bunny,
            "OMDb": ("ok", "API key set") if self.settings.get("omdb_api_key", "").strip() else
                    ("missing", "No API key: titles come from file names"),
            "OpenSubtitles": ("ok", "API key set") if self.settings.get("opensubtitles_api_key", "").strip() else
                             ("missing", "No API key: no subtitle downloads"),
            "FFmpeg": ("ok", "Installed") if st.get("FFmpeg") == "copy" else ("missing", "Not installed: needed to encode"),
            "Subtitle OCR": ("ok", "Installed") if st.get("Subtitle OCR") == "copy" else
                            ("missing", "Not installed: picture subtitles are skipped"),
        }

    CRED_NAMES = ("Bunny.net", "OMDb", "OpenSubtitles")
    PACKAGE_NAMES = ("FFmpeg", "Subtitle OCR")

    def _update_status_dot(self):
        if not hasattr(self, "status_dot"):
            return
        cs = self.credentials_status()
        red = cs["Bunny.net"][0] != "ok"
        missing = [n for n, (state, _t) in cs.items() if state != "ok" and n != "Bunny.net"]
        state = "red" if red else "yellow" if missing else "green"
        lines = [f"{'●' if v[0] == 'ok' else '○'} {n}: {v[1]}" for n, v in cs.items()]
        self.status_dot.set_state(state, "\n".join(lines) + "\n\nClick to show or hide the help bubble")

    DRAG_HINT = "Or drag the key file onto this window."

    def _bubble_text(self, context: str = "") -> tuple[str, str, str] | None:
        """(html, action kind "key" / "packages", button label) for the reminder, or None if all's set.
        ``context``: the account just needed ("Bunny.net", "OMDb", "OpenSubtitles"), if any. Kept short:
        the bubble is a couple of lines."""
        cs = self.credentials_status()
        if context and cs.get(context, ("ok",))[0] != "ok":
            need = {"Bunny.net": "uploading", "OMDb": "movie metadata",
                    "OpenSubtitles": "subtitle downloads"}.get(context, "this")
            return (f"<b>{context} isn't set up</b> (needed for {need}). {self.DRAG_HINT}", "key", "Import Key")
        creds = [n for n in self.CRED_NAMES if cs[n][0] != "ok"]
        if creds:
            if cs["Bunny.net"][0] == "error":
                why = escape(cs["Bunny.net"][1].split(": ", 1)[-1].rstrip("."))
                head = f"<b>Bunny.net can't connect</b> ({why})."
                others = [n for n in creds if n != "Bunny.net"]
                if others:
                    head += " Missing: " + ", ".join(others) + "."
                return (head, "key", "Import Key")
            return ("<b>Missing logins:</b> " + ", ".join(creds) + f". {self.DRAG_HINT}",
                    "key", "Import Key")
        pkgs = [n for n in self.PACKAGE_NAMES if cs[n][0] != "ok"]
        if pkgs:
            return (f"<b>Missing packages:</b> {', '.join(pkgs)}.", "packages", "Install")
        return None

    def remind_credentials(self, context: str = "") -> bool:
        """Show the reminder bubble by the status dot (at launch, or when a missing account is needed).
        Returns True if something is missing."""
        msg = self._bubble_text(context)
        if msg is None:
            if getattr(self, "bubble", None) is not None:
                self.bubble.fade_out()
            return False
        html, kind, label = msg
        icon = theme.key_icon(theme.TEXT) if kind == "key" else theme.package_icon(theme.TEXT)
        self.bubble.show_at(self.status_dot, html, kind, label, icon)
        self._bubble_hide.start()
        return True

    def toggle_bubble(self):
        """The status dot was clicked: hide the bubble if it's showing, else show what's missing (or,
        when everything is set up, say so)."""
        if self.bubble.showing():
            self._bubble_hide.stop()
            self.bubble.fade_out()
            return
        if not self.remind_credentials():               # all set: just the states, each with its dot
            self.bubble.show_at(self.status_dot, self._states_html(), "", "", QIcon(), tone="ok",
                                settings=False)
            self._bubble_hide.start()

    def _states_html(self) -> str:
        """Every connection / package with its own coloured dot, one to a line."""
        colors = {"ok": theme.StatusDot.COLORS["green"], "missing": theme.StatusDot.COLORS["yellow"],
                  "error": theme.StatusDot.COLORS["red"]}
        cs = self.credentials_status()

        def item(n):
            st, text = cs[n]
            return (f"<span style='color:{colors.get(st, colors['missing'])}'>●</span>&nbsp; <b>{escape(n)}</b>"
                    f"&nbsp; <span style='color:{theme.MUTED}'>{escape(text)}</span>")
        return "<br>".join(item(n) for n in self.CRED_NAMES + self.PACKAGE_NAMES)

    def _bubble_action(self, kind: str):
        self.bubble.fade_out()
        if kind == "key":
            self.import_key()
        elif kind == "packages":
            self.install_packages()
        elif kind == "settings":
            self.open_settings("Credentials")

    def check_bunny(self):
        """Background check that the Bunny.net storage login works (the dot goes red if it doesn't)."""
        if not self._bunny_configured():
            self._on_bunny_checked("", "")              # nothing to check: red (and the launch reminder)
            return
        settings = dict(self.settings)

        def work():
            from .bunny import BunnyStorage
            try:
                BunnyStorage(settings).list_dir(settings.get("bunny_base_path", "").strip("/"))
                self._bunny_checked.emit("ok", "")
            except Exception as e:
                self._bunny_checked.emit("fail", str(e))
        threading.Thread(target=work, daemon=True, name="bunny-check").start()

    def _on_bunny_checked(self, result: str, msg: str):
        self._bunny_conn, self._bunny_msg = result, self._redact(msg)
        self._update_tool_pills()
        if not getattr(self, "_launch_reminded", False):        # once per launch, when the state is known
            self._launch_reminded = True
            QTimer.singleShot(400, self.remind_credentials)

    # ------------------------------------------------------------------ key files + packages
    def import_key(self, path: str | None = None):
        """Import an all-in-one key file (or a single login preset file): every login is saved as a
        saved login, and the ones for accounts that aren't set up (or don't work) are used right away."""
        from . import profiles
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Import a key file", str(Path.home()),
                                                  f"V4C key files (*{profiles.KEY_EXT} *.json);;All files (*)")
            if not path:
                return
        try:
            logins = profiles.import_key_file(path)
        except profiles.ProfileError as e:
            self.log_app(f"✘ {e}")
            QMessageBox.warning(self, "Import key", str(e))
            return
        cs = self.credentials_status()
        status_of = {"bunny": "Bunny.net", "metadata": "OMDb", "opensubtitles": "OpenSubtitles"}
        new, used, kept, seen = dict(self.settings), [], [], set()
        for kind, name, values in logins:
            label = status_of[kind]
            if kind not in seen and cs[label][0] != "ok":
                new.update(values)
                used.append(f"{label} ({name})")
            else:
                kept.append(f"{label} ({name})")
            seen.add(kind)
        if used:
            self._apply_settings(new)
            if self.settings_page is not None and not self.settings_page.is_dirty():
                self._build_settings_page()
        msg = ("Imported " + ", ".join(used) + (" and saved " + ", ".join(kept) if kept else "") if used else
               "Saved " + ", ".join(kept) + " as saved logins (switch to them in Settings)")
        self.log_app(f"✔ {msg}.")
        self.check_bunny()
        self._update_tool_pills()
        self.bubble.show_at(self.status_dot, f"<b>Key imported.</b> {escape(msg)}.", "", "", QIcon(),
                           tone="ok")
        self._bubble_hide.start()

    def export_key(self):
        from .naming_dialogs import ExportKeyDialog
        ExportKeyDialog(self, self.settings).exec()

    def clear_local_data(self):
        """Settings → General → Clear Local Save Data: after a clear warning, delete everything the app
        saved on this PC and restart it as a fresh install."""
        from . import config, updater
        busy = [b for b in self._busy_work() if "unsaved" not in b]
        if busy:
            QMessageBox.information(self, "Clear local save data",
                                    "Something is still running (" + "; ".join(busy) + "). Stop it first.")
            return
        warn = theme.PILLS["warn"][0]
        box = QMessageBox(QMessageBox.Icon.Warning, "Clear local save data",
                          "<b>Clear all of V4C Movie Master's saved data on this PC?</b><br><br>"
                          "This deletes, permanently:<br>"
                          "&nbsp;&nbsp;• every setting (output folder, presets, defaults, theme and UI scale)<br>"
                          "&nbsp;&nbsp;• your credentials: Bunny.net, OMDb and OpenSubtitles logins and API keys, "
                          "and all saved logins<br>"
                          "&nbsp;&nbsp;• saved themes, the manifest template and downloaded subtitles<br><br>"
                          "It doesn't touch your encoded movies, anything on the server, or the installed "
                          "FFmpeg and Tesseract.<br><br>"
                          f"<span style='color:{warn}'>⚠ This can't be undone. Export a key file first "
                          "(Settings → General) if you want to keep your logins.</span><br><br>"
                          "The app restarts as a fresh install.", parent=self)
        box.setTextFormat(Qt.TextFormat.RichText)
        go = box.addButton("Clear and restart", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not go:
            return
        try:
            removed = config.clear_local_data()
        except Exception as e:
            QMessageBox.warning(self, "Clear local save data", f"Couldn't clear the saved data: {e}")
            return
        config.SAVING_DISABLED = True             # nothing on the way out may write the old settings back
        self.log_app(f"Cleared local save data ({', '.join(removed) or 'nothing saved yet'}). Restarting…")
        try:
            updater.relaunch()
        except Exception as e:
            QMessageBox.information(self, "Clear local save data",
                                    f"The data is cleared. Open the app again to start fresh ({e}).")
        self._updating = True                     # close without the usual questions
        self.close()

    def install_packages(self):
        """FFmpeg and Tesseract OCR in one go (whichever is missing)."""
        cs = self.credentials_status()
        if cs["FFmpeg"][0] != "ok":
            self.download_ffmpeg()
        if cs["Subtitle OCR"][0] != "ok":
            from .ffmpeg_dialog import install_tesseract
            if install_tesseract(self, self.log_app, ask=False):
                self.log_app("Tesseract OCR installed.")
                self.ocr_changed()
        self._update_tool_pills()

    PREVIEW_SHARE = 0.39             # default preview width, as a share of the Encode page

    def _restore_split(self):
        total = sum(self.split.sizes()) or self.split.width()
        if total <= 0:
            return
        saved = self.settings.get("preview_width")
        pw = int(saved) if isinstance(saved, (int, float)) and saved > 0 else int(total * self.PREVIEW_SHARE)
        pw = max(self.preview_panel.minimumSizeHint().width(), min(pw, total - 360))
        self.split.setSizes([total - pw, pw])
        self.set_preview_visible(False)                 # the preview always starts hidden; the button shows it

    def _save_split(self):
        if self.preview_panel.isVisible() and self.preview_panel.width() > 0:
            self.settings["preview_width"] = self.preview_panel.width()
            save_settings(self.settings)

    def set_preview_visible(self, on: bool):
        self.preview_panel.setVisible(bool(on))
        self.preview_btn.setToolTip("Hide the preview (more room for the queue)" if on else "Show the preview")
        self.preview_btn.setIcon(theme.menu_icon(theme.MUTED, expanded=bool(on)))   # one neutral colour, open or hidden

    def _fit_to_screen(self):
        """Open at 1320x820 at most, but never bigger than the desktop's free area (taskbar excluded)."""
        scr = self.screen() or QApplication.primaryScreen()
        if scr is None:
            self.resize(1280, 760)
            return
        av = scr.availableGeometry()
        # leave room for the title bar (~32 px) and a little breathing space
        w = max(self.minimumWidth(), min(1320, av.width() - 40))
        h = max(self.minimumHeight(), min(820, av.height() - 72))
        self.resize(min(w, av.width()), min(h, av.height() - 32))
        self.move(av.x() + max(0, (av.width() - self.width()) // 2),
                  av.y() + max(0, (av.height() - self.height() - 32) // 2))

    def _reload_presets(self):
        if self.settings.get("active_preset") not in {p["name"] for p in self.settings["presets"]}:
            self.settings["active_preset"] = self.settings["presets"][0]["name"]

    def _default_preset_changed(self, name: str):
        if name:
            self.settings["active_preset"] = name
            save_settings(self.settings)

    def _update_counts(self):
        n = len(self.jobs)
        done = sum(1 for j in self.jobs if j.state == DONE)
        ready = sum(1 for j in self.jobs if j.state in (READY, ANALYZING))
        self.count_lbl.setText(f"{n} file{'s' if n != 1 else ''}" + (f" · {done} done" if done else "")
                               if n else "")
        self.count_lbl.setVisible(bool(n))
        self.queue_stack.setCurrentIndex(1 if n else 0)
        running = self.thread is not None
        cur = self._current_job()
        self.encode_btn.setEnabled(not running and cur is not None
                                   and cur.state in (READY, ANALYZING, FAILED, CANCELLED, DONE))
        self.start_btn.setEnabled(not running and ready > 0)
        self.start_btn.setText("Encoding…" if running else (f"Encode Queue ({ready})" if ready else "Encode Queue"))
        self.cancel_btn.setEnabled(running)
        self.pause_btn.setEnabled(running)
        if not running and self.pause_btn.paused:      # the run ended: nothing left paused
            self.pause_btn.set_paused(False)
            ff.ENCODE_PAUSE.resume()
        if JobItem.queue_busy != running:
            JobItem.queue_busy = running
            for _item, w in self._items.values():
                w.refresh()
        if self._line_item is not None:
            # Nothing queued: hide the queue line (and reset it to neutral) rather than removing its row.
            # Taking the list's last row out crashed PySide6 (removing the last movie closed the app).
            row = self.list.row(self._line_item)
            if not n and not self.list.isRowHidden(row):
                self.list.setRowHidden(row, True)
                if self._line is not None:
                    self._line.set_state("idle")
            elif n and self.list.isRowHidden(row):
                self.list.setRowHidden(row, False)

    LOADING_PILLS = ("72", "54", "104")       # widths (px) of the stand-ins: a video, the subs, the metadata

    def _summary_for(self, job: Job):
        if job.analysis is None:      # still analysing: blank, softly pulsing stand-ins for the pills
            return [("loading", w) for w in self.LOADING_PILLS] if job.state == ANALYZING else []
        extra = self._meta_pill(job)
        try:
            return an.build_preview(job.analysis, self.settings, job.preset_name, job.overrides,
                                    job.video_streams, job.sub_streams).summary + extra
        except Exception:
            return [("error", "preview error")]

    def _segments_for(self, job: Job):
        try:
            return encode_segments(an.resolve_video_streams(self.settings, job.preset_name, job.overrides,
                                                            job.video_streams,
                                                            job.analysis.source if job.analysis else None))
        except Exception:
            return None

    def _refresh_job(self, job: Job, summary=True, preview=True):
        entry = self._items.get(id(job))
        if entry:
            item, w = entry
            w.refresh(self._summary_for(job) if summary else None, self._segments_for(job))
            # the card's own (fixed) height: taller while its subtitle panel is open. (Resetting the row to
            # ROW_HEIGHT here let an open card overflow onto the next one until the list laid out again.)
            item.setSizeHint(QSize(100, max(JobItem.ROW_HEIGHT, w.minimumHeight())))
        if preview and self.preview.job is job:
            self.preview.refresh()
        self._update_counts()

    # ------------------------------------------------------------------ queue
    def browse(self):
        exts = " ".join(f"*{e}" for e in sorted(VIDEO_EXTS))
        paths, _ = QFileDialog.getOpenFileNames(self, "Add movies", "", f"Video files ({exts});;All files (*)")
        if paths:
            self.add_files(paths)

    def add_files(self, paths: list[str], pulse: bool = False):
        """Queue ``paths``. ``pulse``: draw attention to the new cards (files dropped on the window)."""
        self.show_page(0)
        existing = {j.path for j in self.jobs if j.state not in (DONE, FAILED, CANCELLED)}
        added = []
        for p in paths:
            if p in existing:
                continue
            job = Job(p, self.settings.get("active_preset") or self.settings["presets"][0]["name"])
            job.state = ANALYZING
            job.status = "Analyzing"
            job.overrides = an.default_overrides(self.settings, job.preset_name)
            with self._lock:
                self.jobs.append(job)
            w = JobItem(job)
            w.warnings_clicked.connect(self._show_warnings)
            w.stream_clicked.connect(self._show_stream)
            w.stream_reset.connect(self._reset_stream)
            w.remove_clicked.connect(lambda j: self._remove([j]))
            w.cancel_clicked.connect(self.cancel_job)
            w.delete_clicked.connect(self.delete_job_output)
            w.title_renamed.connect(self._rename_job)
            w.volume_changed.connect(self._set_job_volume)
            w.channels_changed.connect(self._set_job_channels)
            w.meta_clicked.connect(self._card_meta_lookup)
            w.sync_clicked.connect(self._sync_clicked)
            w.sync_reset.connect(self._sync_reset)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, id(job))
            item.setSizeHint(QSize(100, JobItem.ROW_HEIGHT))
            if self._line_item is None:              # the neutral queue line, at the bottom by default
                self._place_line(None)
            self.list.insertItem(self.list.row(self._line_item), item)   # new movies go above the line
            self.list.setItemWidget(item, w)
            self._items[id(job)] = (item, w)
            self._refresh_job(job, preview=False)     # the blank, pulsing pills while it's analysed
            self._sync_order()
            added.append(job)
            self._analyze(job)
        if added:
            self.log_app(f"Added {len(added)} file(s).")
            if pulse:
                QTimer.singleShot(60, lambda a=list(added): self._pulse_jobs(a, scroll=True))
            if self.list.currentRow() < 0 or len(added) == len(self.jobs):
                self.list.setCurrentRow(self._row_of(added[0]))
        self._update_counts()

    def _analyze(self, job: Job):
        settings = dict(self.settings)
        title, year, imdb = job.search_title, job.search_year, job.imdb_hint

        def work():
            try:
                a = an.analyze_file(job.path, settings, title, year, imdb, job.preset_name,
                                    on_meta=lambda m, e: self.bridge.meta_early.emit(job, m, e))
                self.bridge.analyzed.emit(job, a, None)
            except Exception as e:
                self.bridge.analyzed.emit(job, None, f"{e}")
        self.pool.submit(work)

    def _on_analyzed(self, job: Job, a, err):
        if job not in self.jobs:
            return
        job.analysis, job.analysis_error = a, err
        if a is not None and a.meta is not None and getattr(job, "title_override", None):
            a.meta["title"] = job.title_override        # renamed on its card while it was analysing
        if a is not None and a.auto_subs and job.sub_streams is None:
            job.sub_streams = an.default_sub_streams(a) + [dict(st) for st in a.auto_subs]
            self.log_job(job, a.subs_note)
        if job.state == ANALYZING:
            job.state = BAD if err else READY
            job.status = "Can't read" if err else "Ready"
            if job.state == READY and self.thread is not None:
                # The queue is running and may pick this movie up next: check its output name first,
                # holding it back (not Ready) while the question is open.
                job.state = ANALYZING
                self._check_duplicates([job])
                if job.state == ANALYZING:
                    job.state = READY
        if err:
            self.log_job(job, f"Analysis failed: {err}")
        else:
            self.log_job(job, "Source " + enc.describe_source(a.source))
        self._refresh_job(job)
        if self.settings.get("auto_start") and job.state == READY:
            self.start()

    def _lookup(self, job: Job, title: str, year):
        job.search_title, job.search_year, job.imdb_hint = title, year, None
        job.title_override = None                      # Look up: OMDb's title again
        settings = dict(self.settings)

        def work():
            if job.analysis is not None:
                job.analysis.meta, job.analysis.meta_error = an.lookup_metadata(settings, title, year)
                job.analysis.meta_query = (title, year)
            self.bridge.meta_done.emit(job)
        self.pool.submit(work)

    def _on_meta(self, job: Job):
        self.preview.lookup_spin.stop()
        if job.analysis is not None:
            self._note_meta(job, job.analysis.meta, job.analysis.meta_error)
        if getattr(job, "meta_ui", None) == "searching":     # asked from the card's metadata pill
            found = not self._meta_missing(job)
            job.meta_ui = "flash" if found else None
            self.log_job(job, "Metadata found: " + self._meta_title(job) if found else
                         f"No OMDb match for \"{job.search_title}\"")
            if found:                                       # "Metadata Found!" for a second, then faint
                QTimer.singleShot(1800, lambda: self._meta_flash_over(job))
            else:
                QTimer.singleShot(0, lambda: self._pulse_meta_pill(job))
        self._refresh_job(job)

    # ------------------------------------------------------------------ the metadata pill on a card
    @staticmethod
    def _meta_title(job: Job) -> str:
        m = (job.analysis.meta if job.analysis else None) or {}
        return f"{m.get('title', '')} ({m['year']})" if m.get("year") else str(m.get("title", ""))

    def _meta_pill(self, job: Job) -> list:
        state = getattr(job, "meta_ui", None)
        if state in ("searching", "flash"):
            return [("meta", state)]
        if self._meta_missing(job):
            return [("meta", "missing")]
        a = job.analysis
        if (a is not None and a.meta and a.meta.get("source") != "filename") or getattr(job, "meta_found", None):
            return [("meta", "found")]
        return []

    def _card_meta_lookup(self, job: Job):
        """The metadata pill: search OMDb for the title on the card (as renamed in its title editor)."""
        if job not in self.jobs or getattr(job, "meta_ui", None) == "searching":
            return
        if not self.settings.get("omdb_api_key", "").strip():
            self.remind_credentials("OMDb")
            return
        if job.analysis is None or job.state in (RUNNING, DONE):
            return
        title = (job.title_override or job.search_title or "").strip()
        if not title:
            return
        job.meta_ui = "searching"
        self.log_job(job, f"Searching OMDb for \"{title}\"" + (f" ({job.search_year})" if job.search_year else ""))
        self._refresh_job(job, preview=False)
        self._lookup(job, title, job.search_year)

    def _meta_flash_over(self, job: Job):
        if getattr(job, "meta_ui", None) == "flash":
            job.meta_ui = None
            if job in self.jobs:
                self._refresh_job(job, preview=False)

    def _pulse_meta_pill(self, job: Job):
        entry = self._items.get(id(job))
        if entry:
            for mp in entry[1].findChildren(theme.MetaPill):
                mp.pulse()

    def _set_job_volume(self, job: Job, db: float):
        """The volume pill on a queue card: the movie's default volume boost (like the preview's
        Volume field; a stream with its own volume edit keeps it)."""
        if job not in self.jobs or job.state in (RUNNING, DONE):
            return
        if job.overrides is None:
            job.overrides = an.default_overrides(self.settings, job.preset_name)
        job.overrides["volume_db"] = float(db)
        self._refresh_job(job)
        if self.preview.job is job:
            self.preview._load_overrides(job.overrides)
            self.preview.refresh()

    # ------------------------------------------------------------------ audio sync (the card's sync pill)
    def _sync_signals(self):
        if getattr(self, "_sync_sig", None) is None:
            self._sync_sig = _SyncSignals()
            self._sync_sig.progress.connect(self._sync_progress)
            self._sync_sig.done.connect(self._sync_done)
            self._sync_sig.log.connect(self.log_job)
        return self._sync_sig

    def _sync_clicked(self, job: Job, deep: bool = False):
        """Check the lip sync of this movie in the background (a click while checking stops it).
        ``deep``: the slower scan offered when the quick check couldn't tell."""
        if job not in self.jobs or job.state in (RUNNING, DONE) or job.analysis is None:
            return
        if getattr(job, "sync_busy", None) is not None:
            ev = getattr(job, "sync_cancel", None)
            if ev is not None:
                ev.set()
            return
        from . import lipsync
        if not lipsync.installed():
            box = QMessageBox(self)
            box.setWindowTitle("Audio sync check")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText("<b>Check whether the sound matches people's lips?</b>")
            box.setInformativeText(
                "The first check downloads the lip-sync model (SyncNet, about 53 MB) once. It runs on the "
                "processor, not the graphics card, and takes about a minute per movie: it looks at a few "
                "close-ups of people talking.")
            go = box.addButton("Download and check", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is not go:
                return
        s = self.settings
        ffmpeg = ff.find_tool("ffmpeg", s.get("ffmpeg_path", ""))
        if not ffmpeg:
            QMessageBox.warning(self, "Audio sync check", "ffmpeg wasn't found (Settings → General).")
            return
        sig = self._sync_signals()
        cancel = threading.Event()
        job.sync_cancel = cancel
        label = "Deep scan" if deep else "Checking"
        job.sync_busy = (label, 0.0)
        self._refresh_job(job, summary=False, preview=False)
        a = job.analysis
        path, duration, a_index = job.path, a.duration, a.source.a_index
        self.log_job(job, "Audio sync: " + ("deep scan of the lip sync…" if deep else "checking the lip sync…"))

        def work():
            try:
                if not lipsync.installed():
                    lipsync.download(lambda m: sig.log.emit(job, m),
                                     lambda p: sig.progress.emit(job, "Downloading", p), cancel)
                res = lipsync.measure(ffmpeg, path, duration, a_index, lambda m: sig.log.emit(job, m),
                                      lambda p: sig.progress.emit(job, label, p), cancel, deep=deep)
                sig.done.emit(job, res, "")
            except lipsync.Cancelled:
                sig.done.emit(job, None, "")
            except Exception as e:
                sig.done.emit(job, None, str(e) or e.__class__.__name__)
        threading.Thread(target=work, daemon=True, name="lipsync").start()

    def _sync_progress(self, job: Job, what: str, p: float):
        if getattr(job, "sync_busy", None) is None:
            return
        old = job.sync_busy
        job.sync_busy = (what, p)
        if old[0] != what or int(old[1] * 100) != int(p * 100):
            entry = self._items.get(id(job))
            if entry:
                entry[1]._refresh_sync()

    def _sync_done(self, job: Job, res, error: str):
        job.sync_busy = None
        job.sync_cancel = None
        self._refresh_job(job, summary=False, preview=False)
        if job not in self.jobs:
            return
        title = "Audio sync check"
        if error:
            self.log_job(job, f"Audio sync: the check failed: {error}")
            QMessageBox.warning(self, title, f"The lip-sync check failed:\n{error}")
            return
        if res is None:
            self.log_job(job, "Audio sync: check stopped")
            return
        name = job.search_title or Path(job.path).stem
        box = QMessageBox(self)
        box.setWindowTitle(title)
        if res.scenes:
            box.setDetailedText("\n".join(
                f"{int(t) // 3600}:{int(t) // 60 % 60:02d}:{int(t) % 60:02d}  sound "
                f"{abs(f * 40):.0f} ms {'early' if f > 0 else 'late'}  (confidence {c:.1f})"
                for t, f, c in res.scenes))
        from . import lipsync
        if not res.found:
            self.log_job(job, f"Audio sync: no clear answer ({res.reason}); nothing changed")
            box.setIcon(QMessageBox.Icon.Information)
            box.setText(f"<b>Couldn't tell reliably whether {escape(name)} is in sync"
                        f"{' even with the deep scan' if res.deep else ''}.</b>")
            info = (f"Reason: {escape(res.reason)}. Nothing was changed.<br><br>This happens with films that were "
                    "dubbed in the studio, or that have few close-ups of people talking toward the camera.")
            deep_btn = None
            if not res.deep:
                est = lipsync.deep_estimate(res)
                info += ("<br><br><b>Deep scan:</b> looks at many more scenes (up to 24), longer stretches of "
                         "each and smaller faces, and adds up the evidence of all of them, so weak scenes that "
                         f"point the same way can still give an answer. It takes much longer: <b>up to about "
                         f"{_minutes(est)}</b> on this PC (this check took {_minutes(res.seconds)}).")
                deep_btn = box.addButton(f"Deep scan (~{_minutes(est)})", QMessageBox.ButtonRole.AcceptRole)
                box.addButton("Close", QMessageBox.ButtonRole.RejectRole)
            box.setInformativeText(info)
            box.exec()
            if deep_btn is not None and box.clickedButton() is deep_btn:
                self._sync_clicked(job, deep=True)
            return
        d = res.delay_ms
        n = f"{res.agreeing} of {len(res.scenes)} scenes agree"
        if abs(d) < 30:
            self.log_job(job, f"Audio sync: in sync (within {abs(d):.0f} ms; {n})")
            box.setIcon(QMessageBox.Icon.Information)
            box.setText(f"<b>The sound is in sync</b> ({n}).")
            extra = ""
            if getattr(job, "audio_delay_ms", 0):
                extra = (f"<br><br>A shift of {job.audio_delay_ms:+.0f} ms is still set; right-click the "
                         "sync pill to remove it.")
            box.setInformativeText(f"It's within {abs(d):.0f} ms, which nobody can see. Nothing to change.{extra}")
            box.exec()
            return
        early = d > 0
        self.log_job(job, f"Audio sync: sound {abs(d):.0f} ms {'early' if early else 'late'} ({n})")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"<b>The sound looks {abs(d):.0f} ms {'early' if early else 'late'}</b> ({n}).")
        box.setInformativeText(
            f"{'Delay' if early else 'Move'} the sound {abs(d):.0f} ms {'' if early else 'earlier '}"
            "when this movie is encoded? The source file isn't touched; right-click the sync pill to undo.")
        apply = box.addButton(f"Shift sound {d:+.0f} ms", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Leave it", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is apply and job.state not in (RUNNING, DONE):
            job.audio_delay_ms = float(d)
            self.log_job(job, f"Audio sync: the sound will be shifted {d:+.0f} ms in the encode")
            self._refresh_job(job, summary=False, preview=False)

    def _sync_reset(self, job: Job):
        """Right-click on the sync pill: back to the file's own timing."""
        if job not in self.jobs or job.state in (RUNNING, DONE) or not getattr(job, "audio_delay_ms", 0):
            return
        job.audio_delay_ms = 0.0
        self.log_job(job, "Audio sync: back to the file's own timing")
        self._refresh_job(job, summary=False, preview=False)

    def _set_job_channels(self, job: Job, ch: int):
        """The channels pill on a queue card: the movie's audio layout (like the preview's Channels
        field; 0 = the most the source has, up to 5.1)."""
        if job not in self.jobs or job.state in (RUNNING, DONE):
            return
        if job.overrides is None:
            job.overrides = an.default_overrides(self.settings, job.preset_name)
        job.overrides["audio_channels"] = int(ch)
        for st in job.video_streams or []:           # the card sets it for the whole movie
            st.get("edits", {}).pop("audio_channels", None)
        self._refresh_job(job)
        if self.preview.job is job:
            self.preview._load_overrides(job.overrides)
            self.preview.refresh()

    def _rename_job(self, job: Job, title: str):
        """A queue card's title was renamed: it's the movie's title from now on (file names, the
        manifest), also after the analysis or a metadata lookup finishes. Look up in the preview
        replaces it with OMDb's title again."""
        if job not in self.jobs or job.state in (RUNNING, DONE):
            return
        job.title_override = title
        job.search_title = title
        if job.analysis is not None and job.analysis.meta is not None:
            job.analysis.meta["title"] = title
            job.analysis.meta_query = (title, job.search_year)   # no fresh lookup for the new name
        self.log_job(job, f"Renamed to \"{title}\"")
        self._refresh_job(job)
        if self.preview.job is job:
            self.preview.q_title.setText(title)
        # no metadata yet: the new name may be what OMDb knows it as, so search with it
        if self._meta_missing(job) and self.settings.get("omdb_api_key", "").strip():
            self._card_meta_lookup(job)

    def _on_meta_early(self, job: Job, meta, error):
        """The metadata lookup done first thing after adding a movie (the rest is still analysing)."""
        if job not in self.jobs:
            return
        self._note_meta(job, meta, error)
        self._refresh_job(job)

    def _note_meta(self, job: Job, meta, error):
        found = bool(meta) and meta.get("source") != "filename"
        job.meta_found = found
        if found:
            job.meta_note = ""
        elif not self.settings.get("omdb_api_key", "").strip():
            job.meta_note = "No metadata: no OMDb API key is set (Settings → OMDb), so the title comes from the file name."
        else:
            why = str(error or "no match").rstrip(".").removeprefix("OMDb: ")
            job.meta_note = (f"No OMDb match: {why}. Rename the movie (click its "
                             "title) if it's wrong, then click here to search again.")
        if found:
            job.meta_note = "Metadata from OMDb. Click to search again (with the title on the card)."

    @staticmethod
    def _meta_missing(job: Job) -> bool:
        a = job.analysis
        if a is not None and a.meta is not None:
            return a.meta.get("source") == "filename"
        return getattr(job, "meta_found", None) is False

    def _overrides_changed(self, job: Job):
        self._refresh_job(job)

    def _apply_all(self, src_job: Job):
        """Push the defaults zone to every waiting movie, this one included, and let it override
        the per-stream edits of the settings it controls (bitrate, channels, volume, DRC)."""
        n = 0
        for j in self.jobs:
            if j is src_job or j.state in EDITABLE | {ANALYZING}:
                if j is not src_job:
                    if j.preset_name != src_job.preset_name and j.video_streams is not None:
                        customs = [st for st in j.video_streams if "custom" in st]
                        j.video_streams = (an.default_video_streams(self.settings, src_job.preset_name)
                                           + customs) if customs else None
                    j.preset_name = src_job.preset_name
                    j.overrides = dict(src_job.overrides or {})
                    n += 1
                an.clear_default_edits(j.video_streams)
                self._refresh_job(j, preview=j is src_job)
        self.log_app(f"Applied the defaults to this movie and {n} other queued movie(s); "
                     f"per-stream bitrate/channel/volume/DRC edits were replaced.")

    def _show_warnings(self, job: Job):
        """Warning pill on a queue card: select that movie and point at its warnings."""
        if not self.preview_panel.isVisible():
            self.set_preview_visible(True)          # the pill points into the preview: show it
        if job not in self.jobs:
            return
        row = self._row_of(job)
        if self.list.currentRow() != row:
            self.list.setCurrentRow(row)
        self.tabs.setCurrentIndex(0)
        self.preview.scroll_to_warnings()

    def dup_pref_changed(self, key: str, value: str):
        if self.settings_page is not None:
            self.settings_page.set_duplicate_pref(key, value)

    def _show_stream(self, job: Job, kind: str, n: int):
        """A stream pill on a queue card. A video pill ("1080p 3200k") offers bitrates for that stream;
        the subtitle pill opens the card's subtitle tracks. Either one also points at that stream in the
        preview, but only while the Preview tab is showing (it never opens a hidden preview)."""
        if job not in self.jobs:
            return
        row = self._row_of(job)
        if self.list.currentRow() != row:
            self.list.setCurrentRow(row)
        if self.preview_panel.isVisible() and self.tabs.currentIndex() == 0:
            self.preview.focus_stream(kind, n)
        if kind == "video":
            self._bitrate_menu(job, n)
        else:
            self._toggle_subs(job)

    def _reset_stream(self, job: Job, kind: str, n: int):
        """A stream pill on a card was right-clicked: put it back to its default (the preset's bitrate
        for a video pill; the subtitle tracks as first found, downloads included, for the subs pill)."""
        if job not in self.jobs or job.state not in EDITABLE or job.analysis is None:
            return
        if kind == "video":
            found = self._video_pill_stream(job, n)
            if found is not None:
                self._set_stream_bitrate(job, found[0], None)
            return
        a = job.analysis
        job.sub_streams = an.default_sub_streams(a) + [dict(st) for st in a.auto_subs] if a.auto_subs else None
        self._subs_edited(job)
        if self._subs_open is job:
            self._fill_subs(job)                       # the open panel shows the tracks as they are now

    # ------------------------------------------------------------------ presets + subtitles on the card
    def set_job_preset(self, job: Job, name: str):
        """Switch a movie to preset ``name`` (from its card or its preview): new bitrates, the audio
        tweaks kept, added streams kept, no subtitles for a no-subtitle preset (and back)."""
        job.preset_name = name
        self._default_preset_changed(name)           # new files use the preset picked last
        fresh = an.default_overrides(self.settings, name)
        if job.overrides:
            fresh.update({k: job.overrides[k] for k in ("audio_channels", "volume_db", "drc") if k in job.overrides})
        job.overrides = fresh
        if job.video_streams is not None:            # keep added streams; preset ones follow the new preset
            customs = [st for st in job.video_streams if "custom" in st]
            job.video_streams = (an.default_video_streams(self.settings, name) + customs) if customs else None
        from .config import preset_has_subtitles
        if not preset_has_subtitles(self.settings, name):
            job.sub_streams = []                     # e.g. the Basic preset: no subtitle tracks
        elif job.sub_streams == []:                  # back from a no-subtitle preset: the usual tracks
            job.sub_streams = None

    BITRATE_LADDER = (300, 400, 500, 600, 700, 800, 1000, 1200, 1400, 1600, 1800, 2000, 2400, 2800, 3200,
                      3600, 4000, 4500, 5000, 6000, 7000, 8000, 10000, 12000, 14000, 16000, 20000, 25000)

    def _video_pill_stream(self, job: Job, n: int):
        """(index in job.video_streams, the stream as encoded, its bitrate without an edit here) for the
        card's n-th video pill, or None."""
        src = job.analysis.source if job.analysis else None
        vs = an.resolve_video_streams(self.settings, job.preset_name, job.overrides, job.video_streams, src)
        if not (0 <= n < len(vs)):
            return None
        idx = vs[n]["_stream"]
        plain = copy.deepcopy(job.video_streams if job.video_streams is not None
                              else an.default_video_streams(self.settings, job.preset_name))
        plain[idx].get("edits", {}).pop("video_bitrate_kbps", None)
        base = next((v for v in an.resolve_video_streams(self.settings, job.preset_name, job.overrides, plain, src)
                     if v["_stream"] == idx), vs[n])
        return idx, vs[n], int(base["video_bitrate_kbps"])

    def _bitrate_menu(self, job: Job, n: int):
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QMenu
        found = self._video_pill_stream(job, n)
        if found is None:
            return
        idx, v, default = found
        cur = int(v["video_bitrate_kbps"])
        editable = job.state in EDITABLE
        m = QMenu(self)
        head = m.addAction(f"{v.get('label', 'Video')} video bitrate")
        head.setEnabled(False)
        lo, hi = default * 0.4, default * 2.0
        vals = sorted({b for b in self.BITRATE_LADDER if lo <= b <= hi} | {default, cur}, reverse=True)
        for b in vals:
            a = m.addAction(f"{b}k" + ("  (default)" if b == default else "") + ("   ✓" if b == cur else ""))
            a.setEnabled(editable)
            a.triggered.connect(lambda _=False, b=b: self._set_stream_bitrate(job, idx, None if b == default else b))
        if not editable:
            m.addSeparator()
            note = m.addAction("Can't change it while it's encoding or once it's encoded")
            note.setEnabled(False)
        m.exec(QCursor.pos())

    def _set_stream_bitrate(self, job: Job, idx: int, kbps: int | None):
        """One video stream's bitrate, from its pill on the card (None: back to the preset's)."""
        if job not in self.jobs or job.state not in EDITABLE:
            return
        if job.video_streams is None:
            job.video_streams = an.default_video_streams(self.settings, job.preset_name)
        if not (0 <= idx < len(job.video_streams)):
            return
        edits = job.video_streams[idx].setdefault("edits", {})
        if kbps is None:
            edits.pop("video_bitrate_kbps", None)
        else:
            edits["video_bitrate_kbps"] = int(kbps)
        self._overrides_changed(job)

    SUB_LANGS = ("eng", "spa", "fre", "ger", "ita", "por", "dut", "swe", "nor", "dan", "fin", "pol", "rus",
                 "jpn", "kor", "chi", "ara", "hin", "tur", "gre", "heb", "cze", "hun", "rum", "und")

    def _toggle_subs(self, job: Job):
        if self._subs_open is job:
            self._close_subs()
            return
        self._close_subs()
        if job.analysis is None:
            return
        self._subs_open = job
        self._fill_subs(job)

    def _close_subs(self):
        job, self._subs_open = self._subs_open, None
        if job is None or id(job) not in self._items:
            return
        item, w = self._items[id(job)]
        w.subs_box.hide()
        w.setFixedHeight(JobItem.ROW_HEIGHT)
        item.setSizeHint(QSize(100, JobItem.ROW_HEIGHT))

    def _sub_streams_of(self, job: Job) -> list:
        if job.sub_streams is None:
            job.sub_streams = an.default_sub_streams(job.analysis)
        return job.sub_streams

    def _subs_edited(self, job: Job):
        self._overrides_changed(job)
        if self._subs_open is job:
            self._fill_subs(job)

    def _fill_subs(self, job: Job):
        from PySide6.QtWidgets import QMenu
        from .library import order_subtitles
        item, w = self._items[id(job)]
        _clear_layout(w.subs_lay)
        # Rebuild with the panel hidden: new rows on a visible panel stay hidden until the event loop
        # shows them, so they'd count for nothing in the height worked out below (a squashed panel).
        w.subs_box.hide()
        w.subs_box.setStyleSheet(theme.sub_panel_qss())     # the current colours (the theme may have changed)
        editable = job.state in EDITABLE
        subs = an.resolve_sub_streams(job.analysis, job.sub_streams if job.sub_streams is not None
                                      else an.default_sub_streams(job.analysis))
        main = order_subtitles(subs, self.settings.get("preferred_audio_language") or "eng")[0] if subs else None
        # a faint 2 px rule with the same room above it (from the volume / channels pills) as below it
        # (to the heading)
        w.subs_lay.addSpacing(8)
        rule = QFrame()
        rule.setObjectName("SubRule")
        rule.setFixedHeight(2)
        w.subs_lay.addWidget(rule)
        w.subs_lay.addSpacing(10)
        head = QHBoxLayout()
        head.addWidget(_label("SUBTITLE TRACKS", "Section"))
        head.addStretch(1)
        if not editable:
            head.addWidget(_label("locked while encoding / encoded", "Faint"))
        w.subs_lay.addLayout(head)
        if not subs:
            w.subs_lay.addWidget(_label("No subtitle tracks: add one below.", "Muted"))
        probe = QPushButton("Make main", w.subs_box)        # the buttons' size: the boxes match it
        probe.hide()                                        # (only measured, never shown)
        probe.setObjectName("SubBtn")
        probe.ensurePolished()
        btn_h, main_w = probe.sizeHint().height(), probe.sizeHint().width() + 8
        probe.setParent(None)
        probe.deleteLater()
        for st in subs:
            idx = st["_stream"]
            row = QHBoxLayout()
            row.setSpacing(6)
            lang = ff.LANG_NAMES.get(str(st.get("language", "")).lower(), st.get("label") or "Unknown")
            lb = QPushButton(lang)
            lb.setObjectName("SubBtn")
            lb.setProperty("menu", True)
            lb.setMinimumWidth(112)
            lb.setEnabled(editable)
            lb.setToolTip("Change the language")
            lm = QMenu(lb)
            for code in self.SUB_LANGS:
                if code in ff.LANG_NAMES or code == "und":
                    lm.addAction(ff.LANG_NAMES.get(code, "Unknown"),
                                 lambda c=code, i=idx: self._sub_set(job, i, {"language": c}))
            lb.setMenu(lm)
            row.addWidget(lb)
            kind = "Forced" if st.get("forced") else "SDH" if st.get("sdh") else "Full"
            where = f"track #{st.get('index')}" if st.get("source") == "embedded" else \
                "file next to movie" if st.get("source") == "sidecar" else (st.get("origin") or "added file")
            info = _label(f"{kind}  ·  {an.sub_format(st)}  ·  {where}", "SubInfo")   # an outlined box
            info.setFixedHeight(btn_h)
            row.addWidget(info, 1)
            if st is main:
                mt = _label("Main track", "SubMain")            # squared like the buttons beside it
                mt.setAlignment(Qt.AlignmentFlag.AlignCenter)
                mt.setFixedSize(main_w, btn_h)
                mt.setToolTip("subtitle_1 in the manifest, the player's default")
                row.addWidget(mt)
            else:
                mk = QPushButton("Make main")
                mk.setObjectName("SubBtn")
                mk.setFixedWidth(main_w)
                mk.setToolTip("Make this the main track (subtitle_1 in the manifest, the player's default)")
                mk.setEnabled(editable)
                mk.clicked.connect(lambda _=False, i=idx: self._sub_set(job, i, {"main": True}))
                row.addWidget(mk)
            rm = QPushButton("×")
            rm.setObjectName("SubRemove")
            rm.setToolTip("Remove this subtitle track")
            rm.setEnabled(editable)
            rm.clicked.connect(lambda _=False, i=idx: self._sub_remove(job, i))
            row.addWidget(rm)
            w.subs_lay.addLayout(row)
        add = QPushButton("＋  Add subtitle")
        add.setObjectName("SubAdd")
        add.setProperty("menu", True)
        add.setEnabled(editable)
        am = QMenu(add)
        pv = an.build_preview(job.analysis, self.settings, job.preset_name, job.overrides, job.video_streams,
                              job.sub_streams)
        for st in pv.unused_subs:
            name = ff.LANG_NAMES.get(str(st.get("language", "")).lower(), st.get("label") or "Unknown")
            where = f"track #{st['index']}" if st.get("source") == "embedded" else "file next to movie"
            am.addAction(f"{name}  ·  {an.sub_format(st)}  ·  {where}" + ("  ·  forced" if st.get("forced") else ""),
                         lambda st=st: self._sub_add(job, {"key": an.sub_key(st), "edits": {}}))
        if not am.isEmpty():
            am.addSeparator()
        am.addAction("From a subtitle file…", lambda: self._sub_add_file(job))
        am.addAction("Download from OpenSubtitles…", lambda: self._sub_add_download(job))
        add.setMenu(am)
        w.subs_lay.addSpacing(8)                              # a little room under the last track
        bottom = QHBoxLayout()
        bottom.addWidget(add)
        bottom.addStretch(1)
        done = QPushButton("Done")
        done.setObjectName("SubDone")
        done.clicked.connect(self._close_subs)
        bottom.addWidget(done)
        w.subs_lay.addLayout(bottom)
        w.subs_box.show()
        w.subs_box.adjustSize()
        h = JobItem.ROW_HEIGHT + w.subs_lay.sizeHint().height() + 6
        w.setFixedHeight(h)
        item.setSizeHint(QSize(100, h))
        QTimer.singleShot(0, lambda: self.list.scrollToItem(item))

    def _sub_set(self, job: Job, idx: int, vals: dict):
        streams = self._sub_streams_of(job)
        if not (0 <= idx < len(streams)):
            return
        if vals.get("main") is True:                 # only one main track
            for st in streams:
                st.get("edits", {}).pop("main", None)
        streams[idx].setdefault("edits", {}).update(vals)
        self._subs_edited(job)

    def _sub_remove(self, job: Job, idx: int):
        streams = self._sub_streams_of(job)
        if 0 <= idx < len(streams):
            streams.pop(idx)
            self._subs_edited(job)

    def _sub_add(self, job: Job, stream: dict):
        self._sub_streams_of(job).append(stream)
        self._subs_edited(job)

    def _sub_add_file(self, job: Job):
        path, _ = QFileDialog.getOpenFileName(self, "Add a subtitle file", str(Path(job.path).parent),
                                              "Subtitles (*.srt *.ass *.ssa *.vtt *.sup *.idx);;All files (*)")
        if path:
            self._sub_add(job, an.file_sub_stream(path))

    def _sub_add_download(self, job: Job):
        from . import opensubs
        if not opensubs.configured(self.settings):
            self.remind_credentials("OpenSubtitles")
            return
        from .subs_dialog import OpenSubsDialog
        meta = (job.analysis.meta if job.analysis else None) or {}
        langs = [x.strip() for x in (self.settings.get("opensubtitles_languages") or "eng").split(",") if x.strip()]
        have = {ff.norm_lang(st.get("language")) for st in an.resolve_sub_streams(job.analysis, job.sub_streams)}
        lang = next((x for x in langs if ff.norm_lang(x) not in have), langs[0] if langs else "eng")
        dlg = OpenSubsDialog(self, self.settings, job.path, meta, lang,
                             an.subtitle_video(job.analysis, job.path, self.settings))
        if dlg.exec() and dlg.picked and job in self.jobs:
            path, res = dlg.picked
            self._sub_add(job, an.file_sub_stream(str(path), res.language, "OpenSubtitles", res.hearing_impaired,
                                                  res.foreign_parts_only, (res.release or "")[:48]))

    def _selection_changed(self, row: int):
        item = self.list.item(row) if row >= 0 else None
        if item is not None and item is self._line_item:
            return                                # the queue line: keep showing the last movie
        job = self._job_of(item)
        if self._subs_open is not None and self._subs_open is not job:
            self._close_subs()                    # another movie selected: its open subtitle tracks fold up
        self._update_counts()
        self.preview.show_job(job)
        self.log_view.clear()
        self.log_view.setPlainText("\n".join(job.log if job else self.app_log))
        self.log_view.verticalScrollBar().setValue(self.log_view.verticalScrollBar().maximum())

    def _queue_range(self) -> list[Job]:
        """The movies the running queue may still pick: from the one it continues from down to the
        queue line (call with self._lock held)."""
        stop = self._line_at if self._line_at is not None else len(self.jobs)
        if self._anchor in self.jobs:
            start = self.jobs.index(self._anchor)
        else:
            start = min(self._anchor_pos, len(self.jobs))
        return self.jobs[start:stop]

    def _next_job(self) -> Job | None:
        """Called by the worker thread: the next Ready movie below the current one and above the
        queue line (cards and the line can be dragged meanwhile)."""
        while True:
            with self._lock:
                rng = self._queue_range()
                for j in rng:
                    if j.state == READY:
                        j.state = RUNNING
                        j.status = "Starting"
                        j.progress = 0.0
                        j.error = None
                        self._anchor, self._anchor_pos = j, self.jobs.index(j)
                        return j
                waiting = any(j.state == ANALYZING for j in rng)
            if not waiting or (self.worker and self.worker.stop_after_current):
                return None
            time.sleep(0.3)

    # ------------------------------------------------------------------ queue line + order
    def _job_of(self, item) -> Job | None:
        if item is None:
            return None
        entry = self._items.get(item.data(Qt.ItemDataRole.UserRole))
        return entry[1].job if entry else None

    def _row_of(self, job: Job) -> int:
        entry = self._items.get(id(job))
        return self.list.row(entry[0]) if entry else -1

    def _current_job(self) -> Job | None:
        return self._job_of(self.list.currentItem())

    def _on_reordered(self):
        self._sync_order()
        # the finished (green) line moved somewhere else: it's an ordinary queue line again
        if self.list.last_moved is self._line_item and self._line is not None and self._line.state == "done":
            self._line.set_state("idle")

    def _sync_order(self):
        """The list (after a drag, add or remove) is the truth: rebuild the queue order and the
        line's position from it."""
        order, line_at = [], None
        for r in range(self.list.count()):
            it = self.list.item(r)
            if it is self._line_item:
                line_at = len(order)
                continue
            j = self._job_of(it)
            if j is not None:
                order.append(j)
        with self._lock:
            self.jobs[:] = order
            self._line_at = line_at
        self._update_encode_badge()

    def _place_line(self, after: Job | None):
        """Put the queue line under ``after`` (or at the bottom)."""
        if self._line_item is None:
            self._line = theme.QueueLine("encode")
            self._line_item = QListWidgetItem()
            self._line_item.setData(Qt.ItemDataRole.UserRole, theme.LINE_KEY)
            self._line_item.setSizeHint(QSize(100, theme.QueueLine.HEIGHT))
            self.list.addItem(self._line_item)
            self.list.setItemWidget(self._line_item, self._line)
        src = self.list.row(self._line_item)
        dest = self._row_of(after) + 1 if after is not None else self.list.count()
        self.list.move_row(src, dest)
        self._sync_order()

    def _set_line_state(self, state: str):
        if self._line is not None:
            self._line.set_state(state)

    def delete_job_output(self, job: Job):
        """A finished card's trash can: delete the encoded movie (the Upload tab's confirmation), then clear the card."""
        folder = (job.result or {}).get("folder")
        if job.state != DONE or not folder:
            return
        self.library.reload_local()
        pkg = next((p for p in self.library.packages if Path(p.folder).resolve() == Path(folder).resolve()), None)
        if pkg is not None:
            self.library.delete_packages([pkg])
        if not Path(folder).exists():
            self._remove([job])

    def start_single(self, job: Job | None = None):
        """▶ Encode: the selected movie now; the queue line moves under it."""
        job = job if isinstance(job, Job) else self._current_job()
        if self.thread is not None or job is None:
            return
        if job.state in (FAILED, CANCELLED, DONE):        # encode it (again)
            job.result = None if job.state == DONE else job.result
            job.state, job.status, job.progress, job.error = READY, "Ready", 0.0, None
            self._refresh_job(job)
        if job.state not in (READY, ANALYZING):
            return
        self._place_line(job)
        with self._lock:
            self._anchor, self._anchor_pos = job, self.jobs.index(job)
        if job.state == READY:
            self._check_duplicates([job])
        if job.state in (READY, ANALYZING):
            self._start_worker()

    def start(self):
        """☰▶ Encode Queue: every Ready movie from the top; the queue line moves to the bottom."""
        if self.thread is not None or not any(j.state in (READY, ANALYZING) for j in self.jobs):
            return
        self._place_line(None)
        for j in [j for j in self.jobs if j.state == DONE]:   # finished movies stay below the line
            self.list.move_row(self._row_of(j), self.list.count())
        self._sync_order()
        with self._lock:
            self._anchor, self._anchor_pos = None, 0
        self._check_duplicates([j for j in self.jobs if j.state == READY])
        if not any(j.state in (READY, ANALYZING) for j in self.jobs):
            self._set_line_state("idle")         # everything skipped (e.g. "already encoded"): nothing ran
            return
        self._start_worker()

    def _start_worker(self):
        self._close_subs()                      # no editing a card's subtitles while the queue runs
        self._stopping = False
        self._set_line_state("running")
        self.thread = QThread()
        self.worker = Worker(self._next_job, lambda: dict(self.settings))
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.log.connect(self.log_job)
        self.worker.stage.connect(self._on_stage)
        self.worker.job_done.connect(self._on_done)
        self.worker.job_failed.connect(self._on_failed)
        self.worker.finished.connect(self._on_worker_finished)
        self._run_jobs = []
        self.thread.start()
        self._update_encode_badge()
        self.log_app("Queue started.")
        self._update_counts()

    def _pause_encoding(self, on: bool):
        if on:
            ff.ENCODE_PAUSE.pause()
            self.log_app("Encoding paused.")
        else:
            ff.ENCODE_PAUSE.resume()
            self.log_app("Encoding resumed.")
        for job in self.jobs:                 # time left: hidden while paused, measured afresh after
            if job.state == RUNNING:
                if getattr(job, "eta", None) is not None:
                    job.eta.reset()
                entry = self._items.get(id(job))
                if entry:
                    entry[1].refresh()

    def stop(self):
        self._stopping = True
        if self.pause_btn.paused:                      # stopping ends the pause too
            self.pause_btn.set_paused(False)
            ff.ENCODE_PAUSE.resume()
        if self.worker:
            self.worker.stop_after_current = True
            self.worker.cancel.set()
            self.log_app("Stopping…")

    def cancel_job(self, job: Job):
        """The card's X: cancel this encode but let the queue carry on to the next movie."""
        if self.worker and job.state == RUNNING:
            self.worker.cancel.set()          # not stop_after_current: the loop picks the next job
            if ff.ENCODE_PAUSE.paused:        # frozen ffmpeg: end it (the next movie waits, paused)
                ff.ENCODE_PAUSE.kill_tracked()
            self.log_job(job, "Cancelling this movie; moving on to the next in the queue…")

    def _on_stage(self, job: Job, status: str, p: float):
        job.status, job.progress = status, p
        self._update_encode_badge()
        if job.state != RUNNING or getattr(job, "eta", None) is None:
            job.eta = Eta()                   # time left: measured afresh for every encode
        if not ff.ENCODE_PAUSE.paused:
            job.eta.feed(p)
        if job.state != RUNNING:
            job.state = RUNNING
            self._refresh_job(job)
        else:
            entry = self._items.get(id(job))
            if entry:
                entry[1].refresh()
            if self.preview.job is job and entry:
                step_pct = entry[1].bar.segment_progress()[1] * 100
                left = job_eta_text(job)
                self.preview.h_pills_lay.itemAt(0).widget().setText(
                    f"{status} · {step_pct:.0f}%" + (f" · {left}" if left else ""))

    def _on_done(self, job: Job, result: dict):
        job.state, job.status, job.progress, job.result = DONE, "Done", 1.0, result
        self.log_job(job, f"✔ {result['title']} ({result['year']}) encoded → {result['folder']}. "
                          f"Upload it from the Upload tab.")
        self.library.reload_local()
        self._refresh_job(job)
        if self.pages.currentIndex() != 0:          # finished while you were on another tab
            self._unseen_done.add(id(job))
        self._retire(job)
        self._update_encode_badge()

    def _pulse_unseen(self, i: int):
        """Back on a tab: pulse the cards that finished while you were away from it."""
        if i == 0:
            seen = [j for j in self.jobs if id(j) in self._unseen_done]
            self._unseen_done.clear()
            if seen:
                QTimer.singleShot(120, lambda s=seen: self._pulse_jobs(s, scroll=True))
        elif i == 1:
            QTimer.singleShot(120, self.library.pulse_unseen)

    def _pulse_jobs(self, jobs: list, scroll: bool = False):
        """Pulse these movies' queue cards (neutral), scrolling the first into view."""
        first = True
        for j in jobs:
            entry = self._items.get(id(j))
            if entry is None:
                continue
            if scroll and first:
                self.list.scrollToItem(entry[0])
                first = False
            theme.pulse(entry[1], theme.NEUTRAL_PULSE)

    def _retire(self, job: Job):
        """A finished movie goes to the bottom of the queue, below the queue line, out of the way of
        what's still to encode. The running queue carries on from the slot it left."""
        with self._lock:
            if job not in self.jobs:
                return
            idx = self.jobs.index(job)
            if self._anchor is job:              # the queue continues at that slot, now the next movie
                self._anchor, self._anchor_pos = None, idx
        src = self._row_of(job)
        if src < 0 or src == self.list.count() - 1:
            return
        self.list.move_row(src, self.list.count())
        self._sync_order()

    def _on_failed(self, job: Job, err: str):
        job.state = CANCELLED if err == "Cancelled" else FAILED
        job.status, job.error = ("Cancelled" if err == "Cancelled" else "Failed"), err
        self.log_job(job, f"✘ {err}")
        self._refresh_job(job)
        self._update_encode_badge()

    def _on_worker_finished(self):
        if self.thread:
            self.thread.quit()
            self.thread.wait()
        self.thread = None
        self.worker = None
        # Reached the queue line: it turns green until the next start, but only if something was
        # actually encoded. (Stopped, or everything skipped / cancelled / failed: back to grey.)
        encoded = any(j.state == DONE for j in self._run_jobs if j in self.jobs)
        self._set_line_state("done" if encoded and not self._stopping else "idle")
        self.log_app("Queue stopped." if self._stopping else "Queue finished.")
        run = [j for j in self._run_jobs if j in self.jobs]
        if run:
            failed = sum(1 for j in run if j.state == FAILED)
            done = sum(1 for j in run if j.state == DONE)
            self._badge_finished(0, failed, f"{done} of {len(run)} encoded" + (f", {failed} failed" if failed else ""))
        else:
            self._clear_badges(0)
        self._update_counts()
        for j in self.jobs:
            if self.preview.job is j:
                self.preview.refresh()

    def _selected_jobs(self) -> list[Job]:
        items = sorted(self.list.selectedItems(), key=self.list.row)
        return [j for j in (self._job_of(i) for i in items) if j is not None]

    def _remove(self, jobs: list[Job]):
        for j in jobs:
            if j.state == RUNNING:
                continue
            item, _w = self._items.pop(id(j))
            self.list.takeItem(self.list.row(item))
        self._sync_order()
        self._selection_changed(self.list.currentRow())
        self._update_counts()

    def remove_selected(self):
        self._remove(self._selected_jobs())

    def clear_finished(self):
        self._remove([j for j in self.jobs if j.state in (DONE, FAILED, CANCELLED, BAD)])

    def _speed_changed(self, speed: str):
        self.settings["encode_speed"] = speed
        self.settings["slow_encoding"] = speed == "slow"
        save_settings(self.settings)

    def _check_duplicates(self, jobs: list[Job]) -> None:
        """Movies whose output folder already holds an encoded movie, or that another movie in the
        queue will also write to: ask Cancel (skip it) / Overwrite / Make a copy ("Title Year (2)")."""
        from .naming_dialogs import CANCEL, COPY, ask_duplicate, next_copy
        from .pipeline import output_folder
        from .library import PACKAGE_FILE
        s = self.settings
        root = Path(s.get("output_dir") or ".")
        on_disk = {d.name.lower() for d in root.iterdir() if d.is_dir()} if root.is_dir() else set()
        claimed = {output_folder(j, s).name.lower(): j for j in self.jobs
                   if j not in jobs and j.state in (RUNNING, READY, ANALYZING)}

        def conflict(j) -> str:
            f = output_folder(j, s)
            key = f.name.lower()
            if key in claimed and claimed[key] is not j:
                return "queue"
            if (f / PACKAGE_FILE).exists() and getattr(j, "dup_ok", None) != str(f).lower():
                return "disk"
            return ""

        todo = [j for j in jobs if conflict(j)]
        pref = s.get("duplicate_encode", "ask")          # Settings -> General (or an "Always" tick)
        auto = pref if pref in ("cancel", "overwrite", "copy") else None   # asked, then applied after 30 s
        remembered = None
        for j in jobs:
            why = conflict(j)
            if why:
                f = output_folder(j, s)
                left = sum(1 for x in todo[todo.index(j) + 1:]) if j in todo else 0
                copy_n = next_copy(on_disk | set(claimed), lambda n, j=j: self._folder_with_copy(j, n))
                if remembered is None:
                    where = ("Another movie in the queue is also saved as" if why == "queue" else
                             "An encoded movie is already saved as")
                    from .pipeline import job_names
                    from .library import base_name
                    old, j.copy_n = j.copy_n, copy_n
                    j_copy = base_name(job_names(j, s))
                    j.copy_n = old
                    choice, for_all, always = ask_duplicate(
                        self, f"{j.search_title or Path(j.path).name} is already encoded",
                        f"{where} <b>{f.name}</b> in {f.parent}.<br>Overwrite replaces it when this movie "
                        f"is encoded. Cancel leaves this movie out of the queue.",
                        j_copy, left, auto)
                    if for_all:
                        remembered = choice
                    if always:                   # "Always" ticked: from now on, without asking
                        s["duplicate_encode"] = always
                        save_settings(s)
                        self.dup_pref_changed("duplicate_encode", always)
                        remembered = always
                        self.log_app(f"Already-encoded movies will be handled automatically: {always} "
                                     "(change it in Settings → General)")
                else:
                    choice = remembered
                if choice == CANCEL:
                    j.state, j.status = CANCELLED, "Skipped: already encoded"
                    self.log_job(j, f"Skipped: {f.name} already exists (Retry failed puts it back)")
                    self._refresh_job(j)
                    continue
                if choice == COPY:
                    j.copy_n = copy_n
                    self.log_job(j, f"Will be saved as a copy: {output_folder(j, s).name}")
                    self._refresh_job(j)
                else:
                    j.dup_ok = str(output_folder(j, s)).lower()
                    self.log_job(j, f"Will overwrite {f.name}")
            claimed[output_folder(j, s).name.lower()] = j

    def _folder_with_copy(self, job: Job, n: int) -> str:
        from .pipeline import output_folder
        old = job.copy_n
        job.copy_n = n
        try:
            return output_folder(job, self.settings).name.lower()
        finally:
            job.copy_n = old

    def retry_failed(self):
        for j in self.jobs:
            if j.state in (FAILED, CANCELLED):
                j.state, j.status, j.progress, j.error = READY, "Ready", 0.0, None
                self._refresh_job(j)

    def _open_item(self, item: QListWidgetItem):
        job = self._job_of(item)
        if job is None:
            return
        folder = job.result["folder"] if job.result else str(Path(job.path).parent)
        from .desktop import open_path
        open_path(folder)

    # ------------------------------------------------------------------ settings
    def settings_changed(self):
        """Something outside the Settings dialog (e.g. a Library login switch) changed settings."""
        self._update_tool_pills()
        self.check_bunny()

    # ------------------------------------------------------------------ settings page
    def _settings_key(self) -> str:
        import json
        return json.dumps(self.settings, sort_keys=True, default=str)

    def _build_settings_page(self, clicked: bool = False):
        """Building the page takes a moment (well under a second, longer on a slow PC). It's built in
        steps; between them the window handles its timers (not clicks or keys). Once the Settings tab
        has been clicked (``clicked``, or pressed while a hover started the build), it turns process
        yellow until the page is ready; a build started by hovering alone shows nothing."""
        if self._settings_building:
            return
        self._settings_building = True
        old = self.settings_page
        tab = self.nav_settings

        def loading(on: bool):
            if bool(tab.property("loading")) != on:
                tab.setProperty("loading", on)
                tab.style().unpolish(tab)
                tab.style().polish(tab)
                tab.repaint()

        def pressed() -> bool:           # the tab is being clicked (the click itself waits for the build)
            from PySide6.QtGui import QCursor
            return bool(QApplication.mouseButtons() & Qt.MouseButton.LeftButton) and \
                tab.rect().contains(tab.mapFromGlobal(QCursor.pos()))

        def tick():
            if clicked or pressed():
                loading(True)
            QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        try:
            page = SettingsPage(self.settings, self.settings_host, tick)
        finally:
            self._settings_building = False
            loading(False)
        page._source = self._settings_key()       # what it was built from: reused while this holds
        page.saved.connect(self._settings_saved)
        page.discarded.connect(self._settings_discarded)
        page.key_checked.connect(self._update_tool_pills)
        if old is not None:
            tab = old.tabs.currentIndex()
            old.hide()
            old.deleteLater()
            page.tabs.setCurrentIndex(tab)
        self.settings_lay.addWidget(page)
        self.settings_page = page
        page.set_section_states(self._tool_states, self._bunny_shield)
        page.update_check.connect(lambda: self.check_for_updates(manual=True))
        page.import_key.connect(lambda: self.import_key())
        page.export_key.connect(self.export_key)
        page.install_packages.connect(self.install_packages)
        page.clear_data.connect(self.clear_local_data)
        page.set_credentials_status(self.credentials_status())
        page.update_install.connect(self.install_update)
        self._show_update_state()

    def _ensure_settings_page(self, clicked: bool = False):
        """Build the Settings page once and keep it. It's rebuilt only when the saved settings were
        changed somewhere else since (and it has no unsaved edits of its own)."""
        page = self.settings_page
        if page is None or (getattr(page, "_source", None) != self._settings_key() and not page.is_dirty()):
            self._build_settings_page(clicked)

    def _leave_settings(self) -> bool:
        """Leaving the Settings page: unsaved changes? Save / Discard / Stay. True = may leave."""
        page = self.settings_page
        if page is None or not page.is_dirty():
            return True
        box = QMessageBox(QMessageBox.Icon.Question, "Settings", "Save the changes to your settings?", parent=self)
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Stay here", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is save:
            page._save()
            return True
        if box.clickedButton() is discard:
            self._build_settings_page()
            return True
        return False

    def _settings_discarded(self):
        self._build_settings_page()
        self.settings_page.status.setText("Changes discarded")

    # Settings that are changed outside the Settings page (toggles on the Encode / Library tabs, the
    # preset picked in a preview): a Settings page built earlier mustn't put back its older copy.
    LIVE_KEYS = ("shrink_filename_upload", "slow_encoding", "encode_speed", "active_preset",
                 "update_pending", "preview_width")

    def _settings_saved(self, new: dict):
        new = dict(new)
        names = {p.get("name") for p in new.get("presets", [])}
        for k in self.LIVE_KEYS:
            if k in self.settings and (k != "active_preset" or self.settings[k] in names):
                new[k] = self.settings[k]
        was_on = self.settings.get("notify_updates", True)
        self._apply_settings(new)
        if self.preview.job is not None:
            self.preview.refresh()                 # "Saved as" follows Settings → Encrypt Filename
        if self.settings_page is not None:
            self.settings_page.mark_saved()
            self.settings_page._source = self._settings_key()
        self._show_update_state()                  # the badge toggle may have changed
        if self.settings.get("notify_updates", True) and not was_on:
            self.check_for_updates(manual=False)

    def open_settings(self, tab: str | None = None):
        """Show the Settings tab (optionally at one section, e.g. from a status pill)."""
        self.show_page(2)
        if tab and self.pages.currentIndex() == 2 and self.settings_page is not None:
            self.settings_page.show_tab(tab)

    def _apply_settings(self, new: dict):
        if True:
            bunny_keys = ("bunny_storage_zone", "bunny_storage_password", "bunny_region",
                          "bunny_cdn_hostname", "bunny_base_path")
            old_bunny = [self.settings.get(k) for k in bunny_keys]
            old_look = (theme.full_palette(self.settings.get("theme_palette")), self.settings.get("ui_scale") or 1.0)
            self.settings = copy.deepcopy(new)
            from .vault import set_live_secrets, settings_secrets
            set_live_secrets(settings_secrets(self.settings))   # crash handler scrubs the current keys
            new_look = (theme.full_palette(self.settings.get("theme_palette")), self.settings.get("ui_scale") or 1.0)
            self._update_robert()
            if new_look != old_look:
                QTimer.singleShot(0, lambda: self._look_changed(old_look, new_look))
            save_settings(self.settings)
            self._reload_presets()
            self._update_tool_pills()
            self.library.reload_local()          # the output folder may have changed
            if [self.settings.get(k) for k in bunny_keys] != old_bunny:
                self.library._folder_changed()   # another login or folder: list that one instead
                self.check_bunny()               # (the status dot)
            else:
                self.library.update_folder_label()
                self.library.reload_profiles()
            names = {p["name"] for p in self.settings["presets"]}
            for j in self.jobs:
                if j.state in EDITABLE | {ANALYZING, BAD}:
                    if j.preset_name not in names:
                        j.preset_name = self.settings["active_preset"]
                        j.overrides = an.default_overrides(self.settings, j.preset_name)
                    if j.state != ANALYZING:        # settings can change what analysis finds
                        j.state, j.status = ANALYZING, "Analyzing"
                        self._refresh_job(j)
                        self._analyze(j)
            if self.preview.job:
                self.preview.show_job(self.preview.job)
            self.log_app("Settings saved.")

    def _look_changed(self, old, new):
        """Settings → Theme was changed: switch colours now, and offer a restart for the rest."""
        colours, scale = new[0] != old[0], abs(float(new[1]) - float(old[1])) > 0.01
        if colours:
            theme.apply(QApplication.instance(), self.settings.get("theme_palette") or {})
            self.overlay.restyle()
            if self.robert is not None:
                self.robert.restyle()
            self.titlebar.restyle()
            theme.go_icons(self.encode_btn, theme.play_icon, soft=True)
            theme.go_icons(self.start_btn, theme.queue_icon, soft=False)
            theme.go_icons(self.library.upload_btn, theme.play_icon, soft=True)
            theme.go_icons(self.library.upload_new_btn, theme.queue_icon, soft=False)
            self._update_tool_pills()
            self._update_counts()
            if self.preview.job is not None:
                self.preview.refresh()
            for j in self.jobs:
                entry = self._items.get(id(j))
                if entry:
                    entry[1].refresh()
            self.library.reload_local()
            for wdg in QApplication.allWidgets():
                wdg.update()
        why = ("The new UI scale applies after a restart" if scale and not colours else
               "The new colours are in place; a few parts (and the UI scale) finish switching after a restart"
               if scale else "The new colours are in place; a few parts finish switching after a restart")
        box = QMessageBox(QMessageBox.Icon.Question, "Theme", why + ". Restart now?", parent=self)
        now = box.addButton("Restart now", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is now:
            self.restart()

    def restart(self):
        """Close (asking first if work is running) and start the app again."""
        from PySide6.QtCore import QProcess
        if self.close():
            frozen = getattr(sys, "frozen", False)
            QProcess.startDetached(sys.executable, [] if frozen else [os.path.abspath(sys.argv[0])])
            QApplication.instance().quit()

    # ------------------------------------------------------------------ updates
    # Never a popup unless you asked: a quiet check (at start and every few hours, only while the
    # badge is switched on) just sets the up-arrow badge on Settings and on Settings → Updates.
    UPDATE_EVERY_MS = 6 * 3600 * 1000

    def _init_updates(self):
        self._update_info = None              # the last check's result (this session)
        self._update_checked_at = ""
        self._update_checking = False
        self._updating = False                # installing / restarting: closing mustn't ask anything
        self._update_installed = True         # is the remembered pending update already in this copy?
        self._update_sig = _UpdateSignals()
        self._update_sig.checked.connect(self._update_checked)
        self._update_sig.installed.connect(self._update_installed_done)
        self._update_sig.pending.connect(self._pending_known)
        pend = self.settings.get("update_pending") or {}
        if pend.get("sha"):                   # remembered from an earlier check: still waiting?
            def known():
                from . import updater
                self._update_sig.pending.emit(updater.is_installed(pend["sha"]))
            threading.Thread(target=known, daemon=True, name="update-pending").start()
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(self.UPDATE_EVERY_MS)
        self._update_timer.timeout.connect(lambda: self.check_for_updates(manual=False))
        self._update_timer.start()
        # On startup: once the window is up and idle (git runs on a background thread, so nothing
        # waits on the network). The result shows in Settings → Updates; the badge only if it's on.
        QTimer.singleShot(1500, lambda: self.check_for_updates(manual=False, startup=True))

    def _pending_known(self, installed: bool):
        self._update_installed = installed
        if installed and (self.settings.get("update_pending") or {}).get("sha"):
            self.settings["update_pending"] = {}          # it's in: the badge goes for good
            save_settings(self.settings)
        self._show_update_state()

    def update_waiting(self) -> dict:
        """The update found on GitHub and not installed yet ({"sha", "version"}), else {}."""
        pend = self.settings.get("update_pending") or {}
        return pend if pend.get("sha") and not self._update_installed else {}

    def _show_update_state(self):
        pend = self.update_waiting()
        on = bool(pend) and self.settings.get("notify_updates", True)
        v = pend.get("version") or ""
        tip = f"Update{(' to ' + v) if v else ''} available: Settings → Updates"
        if on:
            self.update_badge.set_update(tip)
        else:
            self.update_badge.clear()
        page = self.settings_page
        if page is not None:
            page.set_update_badge(on, tip)
            if not self._update_checking and not self._updating:
                page.show_update(self._update_info, self._update_checked_at, pend)

    def check_for_updates(self, manual: bool = False, startup: bool = False):
        """``manual``: the Check button (shows the result, offers to install). Otherwise a quiet
        background check (at startup always, later only while the badge is on); it never shows
        anything but the badge and the status in Settings → Updates."""
        if self._update_checking or self._updating:
            return
        if not manual and not startup and not self.settings.get("notify_updates", True):
            return
        self._update_checking = True
        if manual and self.settings_page is not None:
            self.settings_page.set_update_busy("Checking for updates…")
        self._startup_check = startup

        def work():
            from . import updater
            self._update_sig.checked.emit(updater.check(fetch=True), manual)
        threading.Thread(target=work, daemon=True, name="update-check").start()

    def _update_checked(self, info, manual: bool):
        from datetime import datetime
        self._update_checking = False
        if manual or info.available or not info.error:
            self._update_info = info
            self._update_checked_at = datetime.now().strftime("%H:%M")
        if info.supported and not info.error:
            new = {"sha": info.remote_sha, "version": info.remote_version} if info.available else {}
            if new != (self.settings.get("update_pending") or {}):
                self.settings["update_pending"] = new
                save_settings(self.settings)
            self._update_installed = not info.available
        self._show_update_state()
        if manual and info.available:
            self.install_update()                 # you asked: offer it right away
        elif getattr(self, "_startup_check", False) and info.available and self._may_update_on_launch():
            self._auto_update(info)
        self._startup_check = False

    # Update on launch (Settings → Updates, on by default): a new version found by the startup check
    # is installed straight away, but only while the app is idle (nothing queued, running or
    # unsaved), and never twice in a row. No questions, no popups: a throbber on the Settings tab.
    def _idle_for_update(self) -> bool:
        return not self.jobs and not self._busy_work()

    def _may_update_on_launch(self) -> bool:
        return (self.settings.get("update_on_launch", True) and os.environ.get("V4C_JUST_UPDATED") != "1"
                and self._idle_for_update())

    def _auto_update(self, info):
        self._updating = self._auto_updating = True
        v = info.remote_version or "the new version"
        self.update_badge.set_busy(0, 0.0)
        self.update_badge.setToolTip(f"Updating to {v}…")
        if self.settings_page is not None:
            self.settings_page.set_update_busy(f"Updating to {v}…")
        self.log_app(f"Update on launch: installing {v}…")

        def work():
            from . import updater
            try:
                self._update_sig.installed.emit(updater.apply(info=info), "")
            except Exception as e:
                self._update_sig.installed.emit("", str(e))
        threading.Thread(target=work, daemon=True, name="update-on-launch").start()

    def _busy_work(self) -> list[str]:
        """What an update restart would interrupt."""
        out = []
        running = sum(1 for j in self.jobs if j.state == RUNNING)
        if self.thread is not None:
            out.append(f"the encode queue ({running or 1} movie{'s' if running > 1 else ''} encoding)")
        if any(j.state == ANALYZING for j in self.jobs):
            out.append("movies still being analyzed")
        if self.library._uploading():
            out.append("the upload queue")
        if getattr(self.library, "_deleting", None):
            out.append("removing movies from the server")
        if self.settings_page is not None and self.settings_page.is_dirty():
            out.append("unsaved changes in Settings (they'd be lost)")
        return out

    def install_update(self):
        """Ask (with what it would interrupt), then download, install and restart."""
        from html import escape
        info = self._update_info
        if self._updating or info is None or not info.available:
            return
        v = info.remote_version
        heading = f"Update to version {escape(v)} and restart?" if v and v != __version__ else \
            "Install the update and restart?"
        text = (f"<b>{heading}</b><br><br>{info.behind} change{'s' if info.behind != 1 else ''} since this "
                "copy. The changelog is in Settings → Updates.")
        busy = self._busy_work()
        if busy:
            text += ("<br><br><span style='color:%s'>⚠ Restarting will stop:</span><br>" % theme.PILLS["warn"][0]
                     + "<br>".join(f"&nbsp;&nbsp;• {escape(b)}" for b in busy)
                     + "<br><br>Stopped encodes start over next time; finished movies are kept.")
        box = QMessageBox(QMessageBox.Icon.Question if not busy else QMessageBox.Icon.Warning, "Update", text,
                          parent=self)
        box.setTextFormat(Qt.TextFormat.RichText)
        go = box.addButton("Update and restart" if not busy else "Stop and update", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(go if not busy else None)
        box.exec()
        if box.clickedButton() is not go:
            return
        self._updating = True
        if self.settings_page is not None:
            self.settings_page.set_update_busy("Installing the update…")
        self.log_app("Installing the update…")

        def work():
            from . import updater
            try:
                ver = updater.apply(log=lambda m: None, info=info)
                self._update_sig.installed.emit(ver, "")
            except Exception as e:
                self._update_sig.installed.emit("", str(e))
        threading.Thread(target=work, daemon=True, name="update-install").start()

    def _update_installed_done(self, version: str, error: str):
        from . import updater
        auto = getattr(self, "_auto_updating", False)
        self._auto_updating = False
        if error:
            self._updating = False
            self.log_app(f"✘ Update failed: {error}")
            self._show_update_state()
            if self.settings_page is not None:
                self.settings_page.update_status.setText(f"The update couldn't be installed: {error}")
            if not auto:                           # you pressed the button: say so; on launch: log only
                QMessageBox.warning(self, "Update", f"The update couldn't be installed.\n\n{error}")
            return
        if auto and not self._idle_for_update():
            # you started working while it downloaded: don't restart under you
            self._updating = False
            self._show_update_state()
            msg = (f"Version {version} is installed and starts next time you open the app."
                   if updater.mode() == "git" else
                   f"Version {version} is ready: press Update and restart in Settings → Updates when it suits you.")
            self.log_app(msg)
            if self.settings_page is not None:
                self.settings_page.update_status.setText(msg)
            return
        self.log_app(f"Updated to {version}. Restarting…")
        env = dict(os.environ)
        if _SCALE_FROM_SETTINGS:
            env.pop("QT_SCALE_FACTOR", None)      # the new copy reads the UI scale from Settings again
        try:
            updater.restart(env)
        except Exception as e:
            self._updating = False
            QMessageBox.warning(self, "Update", f"Version {version} is installed, but the app couldn't "
                                f"restart itself ({e}). Close it and open it again.")
            return
        self.close()

    def closeEvent(self, e):
        if getattr(self, "_updating", False):     # update installed: stop everything, no questions
            self.library.stop_uploads()
            if self.thread is not None:
                self.stop()
                self.thread.quit()
                self.thread.wait(5000)
            self.pool.shutdown(wait=False, cancel_futures=True)
            e.accept()
            return
        if self.pages.currentIndex() == 2 and not self._leave_settings():
            e.ignore()
            return
        if self.pages.currentIndex() != 2 and self.settings_page is not None and self.settings_page.is_dirty():
            self.show_page(2)
            if not self._leave_settings():
                e.ignore()
                return
        busy = [what for what, on in (("an encode", self.thread is not None),
                                      ("an upload", self.library._uploading())) if on]
        if busy:
            if QMessageBox.question(self, APP_NAME, f"{' and '.join(busy).capitalize()} is running. "
                                    "Stop and quit?") != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            self.library.stop_uploads()
        if self.thread is not None:
            self.stop()
            self.thread.quit()
            self.thread.wait(5000)
        self.pool.shutdown(wait=False, cancel_futures=True)
        e.accept()


_CRASH_LOG = None                 # kept open for faulthandler (see main)
_SCALE_FROM_SETTINGS = False      # main() set QT_SCALE_FACTOR itself (a restart mustn't inherit it)


def _minutes(secs: float) -> str:
    """45 → "45 s", 400 → "7 min", 4000 → "1 h 07 min"."""
    if secs < 60:
        return f"{max(5, round(secs / 5) * 5):.0f} s"
    m = round(secs / 60)
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60:02d} min"


class _SyncSignals(QObject):
    progress = Signal(object, str, float)   # job, "Downloading" / "Checking", 0..1
    done = Signal(object, object, str)      # job, lipsync.SyncResult | None (stopped), error
    log = Signal(object, str)


class _UpdateSignals(QObject):
    checked = Signal(object, bool)        # UpdateInfo, manual
    installed = Signal(str, str)          # new version, error
    pending = Signal(bool)                # the remembered update is already installed


def main():
    from . import desktop
    desktop.set_app_identity()            # Windows: group under the app's own taskbar button
    startup = load_settings()             # also encrypts any plain passwords left by older versions
    from . import vault
    vault.set_live_secrets(vault.settings_secrets(startup))
    vault.install_excepthook()            # keep secrets out of any unhandled-crash traceback
    try:                                  # a hard (native) crash leaves where it happened in crash.log
        import faulthandler                # (code locations only: no settings or secrets)
        from .config import app_data_dir
        global _CRASH_LOG
        crash = app_data_dir() / "crash.log"
        if crash.is_file() and crash.stat().st_size > 512 * 1024:   # keep it small: only recent crashes
            crash.unlink()
        _CRASH_LOG = open(crash, "a", encoding="utf-8")
        faulthandler.enable(_CRASH_LOG, all_threads=True)
    except Exception:
        pass
    try:
        from .profiles import encrypt_plain_files
        encrypt_plain_files()             # login presets saved in plain text by older versions
    except Exception:
        pass
    # Settings → Theme → UI scale on top of Windows' own display scale, rounded so the total is a clean
    # value (an odd total makes text look uneven); "100 %" is Windows' scale exactly
    scale = theme.qt_scale_factor(startup.get("ui_scale") or 1.0, theme.windows_scale())
    global _SCALE_FROM_SETTINGS
    if abs(scale - 1.0) > 0.001 and "QT_SCALE_FACTOR" not in os.environ:
        os.environ["QT_SCALE_FACTOR"] = f"{scale:g}"     # Settings → Theme → UI scale (needs a restart)
        _SCALE_FROM_SETTINGS = True
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    desktop.set_app_identity(app)         # Linux: the desktop-file id docks match the window by
    from .icon import app_icon
    icon = app_icon()
    if icon is not None:
        app.setWindowIcon(icon)          # title bar, taskbar, Alt-Tab and every dialog
    theme.apply(app, startup.get("theme_palette") or {})
    w = MainWindow()
    w.show()
    if sys.platform == "win32":
        try:
            import ctypes
            hwnd = int(w.winId())   # dark title bar on Windows 10 20H1+ / 11
            val = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass
    args = [a for a in sys.argv[1:] if Path(a).exists()]
    if args:
        w.add_files(args)
    sys.exit(app.exec())
