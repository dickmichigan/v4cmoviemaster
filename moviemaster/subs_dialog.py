"""Pick a subtitle from OpenSubtitles for one movie (preview → + Add subtitle stream → OpenSubtitles)."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from . import ffmpeg_tools as ff
from . import opensubs
from .theme import Spinner

LANGS = sorted({ff.norm_lang(c): n for c, n in ff.LANG_NAMES.items()}.items(), key=lambda t: t[1])


class _Sig(QObject):
    found = Signal(int, object, object)      # request id, results, error
    fetched = Signal(object, object, object)  # path, result, error


class OpenSubsDialog(QDialog):
    """Lists the best matches for a language; Download adds the chosen one. ``self.stream`` is the
    finished file_sub_stream-style result (path, Result) once accepted."""

    def __init__(self, parent, settings: dict, movie_path: str, meta: dict, language: str = "eng", video=None):
        super().__init__(parent)
        self.setWindowTitle("Subtitles from OpenSubtitles")
        self.resize(720, 520)
        self.settings, self.path, self.meta, self.video = dict(settings), movie_path, meta or {}, video
        self.picked: tuple[Path, opensubs.Result] | None = None
        self._req = 0
        self.sig = _Sig()
        self.sig.found.connect(self._on_found)
        self.sig.fetched.connect(self._on_fetched)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)
        title = self.meta.get("title") or Path(movie_path).stem
        year = self.meta.get("year")
        head = QLabel(f"<b>{title}</b>" + (f" ({year})" if year else "") +
                      (f"  ·  {self.meta['imdb_id']}" if self.meta.get("imdb_id") else ""))
        lay.addWidget(head)

        row = QHBoxLayout()
        row.addWidget(QLabel("Language"))
        self.lang = QComboBox()
        for code, name in LANGS:
            if code != "und":
                self.lang.addItem(f"{name}  ({code})", code)
        i = self.lang.findData(ff.norm_lang(language))
        self.lang.setCurrentIndex(max(0, i))
        self.lang.currentIndexChanged.connect(lambda _i: self.search())
        row.addWidget(self.lang, 1)
        self.spin = Spinner(18)
        row.addWidget(self.spin)
        lay.addLayout(row)

        self.list = QListWidget()
        self.list.setObjectName("Plain")
        self.list.itemDoubleClicked.connect(lambda _i: self.download())
        self.list.currentRowChanged.connect(lambda _r: self._update())
        lay.addWidget(self.list, 1)
        self.status = QLabel("")
        self.status.setObjectName("Muted")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.dl = QPushButton("Download and add")
        self.dl.setObjectName("Primary")
        self.dl.clicked.connect(self.download)
        btns.addWidget(cancel)
        btns.addWidget(self.dl)
        lay.addLayout(btns)
        self._results: list[opensubs.Result] = []
        self._busy = False
        self.search()

    def _update(self):
        self.dl.setEnabled(not self._busy and self.list.currentRow() >= 0 and bool(self._results))

    def search(self):
        self._req += 1
        req, lang = self._req, self.lang.currentData()
        self.list.clear()
        self._results = []
        self.status.setText(f"Searching OpenSubtitles for {ff.LANG_NAMES.get(lang, lang)} subtitles…")
        self.spin.start()
        self._update()
        m, s, p, v = self.meta, self.settings, self.path, self.video

        def work():
            try:
                res = opensubs.search(s, lang, m.get("imdb_id"), m.get("title") or Path(p).stem, m.get("year"), p, v)
                self.sig.found.emit(req, res, None)
            except Exception as e:
                self.sig.found.emit(req, None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_found(self, req: int, res, err):
        if req != self._req:
            return
        self.spin.stop()
        if err:
            self.status.setText(err)
            return
        self._results = res[:25]
        for r in self._results:
            tags = [f"{r.downloads:,} downloads"]
            if r.hash_match:
                tags.insert(0, "✔ exact match for this file")
            elif self.video is not None and r.release_fit >= 1.5:
                tags.insert(0, "same kind of release")
            if self.video is not None and not r.same_cut:
                tags.append("another cut?")
            if r.hearing_impaired:
                tags.append("SDH")
            if r.foreign_parts_only:
                tags.append("forced / foreign parts only")
            if r.machine_translated:
                tags.append("machine translated")
            if r.trusted:
                tags.append("trusted uploader")
            if r.fps:
                tags.append(f"{r.fps:g} fps" + (" (this movie: other)" if r.fps_fit == 0 else ""))
            if r.uploaded:
                tags.append(r.uploaded)
            it = QListWidgetItem(f"{r.release or r.file_name}\n" + "  ·  ".join(tags))
            it.setToolTip(r.file_name)
            self.list.addItem(it)
        if self._results:
            self.list.setCurrentRow(0)
            self.status.setText(f"{len(res)} found. The best match is first: exact file matches, then complete "
                                f"human-made subtitles for the same cut and frame rate, then similar releases "
                                f"and the most downloaded. Downloads are synced to the movie's audio.")
        else:
            self.status.setText("Nothing found for this movie in that language.")
        self._update()

    def download(self):
        row = self.list.currentRow()
        if self._busy or row < 0 or row >= len(self._results):
            return
        res = self._results[row]
        self._busy = True
        self._update()
        self.spin.start()
        self.status.setText(f"Downloading {res.release or res.file_name}…")
        s, p, v = self.settings, self.path, self.video

        def work():
            try:
                path = opensubs.download(s, res, opensubs.cache_dir(Path(p).stem))
                path, res.note, _fits = opensubs.synced(s, path, v)
                self.sig.fetched.emit(path, res, None)
            except Exception as e:
                self.sig.fetched.emit(None, res, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_fetched(self, path, res, err):
        self._busy = False
        self.spin.stop()
        if err:
            self.status.setText(err)
            self._update()
            return
        self.picked = (path, res)
        self.accept()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.download()
            return
        super().keyPressEvent(e)
