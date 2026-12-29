"""The Library page (the app's one page): the queue and the encoded movies on this PC (left), and the
movies on the Bunny.net server (right)."""

from __future__ import annotations

import re
import threading
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QPushButton, QSizePolicy, QSplitter, QStackedWidget, QVBoxLayout,
    QWidget,
)

from . import ffmpeg_tools as ff
from . import library as lib
from . import profiles
from .bunny import UPLOAD_PAUSE, BunnyStorage
from .config import save_settings
from . import theme
from .eta import Eta
from .pipeline import ENCODE_SHARE, combine_segments, encode_segments
from .theme import CardRow, Pill, Spinner


def _label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    lb.setWordWrap(wrap)
    return lb


def _clear(lay):
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w:
            w.hide()            # hidden now, deleted shortly (never re-parented to a top-level window)
            w.deleteLater()


def _size(n: float) -> str:
    return f"{n / 2**30:.2f} GiB" if n >= 2**30 else f"{n / 2**20:.0f} MiB"


def _date(iso: str) -> str:
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%d %b %Y %H:%M")
    except ValueError:
        return iso[:16]


def _open_folder(path: str | Path):
    from .desktop import open_path
    open_path(path)


def _empty_state(title: str, text: str) -> QFrame:
    f = QFrame()
    f.setStyleSheet(f"QFrame {{ border: 2px dashed {theme.BORDER_HI}; border-radius: {theme.RADIUS_CARD}px;"
                    f" background: {theme.PANEL_HI}; }} QLabel {{ border: none; }}")
    lay = QVBoxLayout(f)
    lay.addStretch(1)
    t = _label(title, "H2")
    t.setAlignment(Qt.AlignmentFlag.AlignCenter)
    d = _label(text, "Muted", wrap=True)
    d.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lay.addWidget(t)
    lay.addWidget(d)
    lay.addStretch(2)
    f.desc = d  # type: ignore[attr-defined]
    f.title = t  # type: ignore[attr-defined]
    return f


def upload_segments(pkg: lib.Package) -> list[tuple[str, float]]:
    """One segment per video file (sized by bytes), then one for all subtitles plus the manifest,
    matching how upload_package() reports progress (files in order, manifest last)."""
    vids = {v["filename"] for v in pkg.data.get("videos", [])}
    files = [(f.name, f.stat().st_size) for f in pkg.files() if f.is_file()]
    total = sum(sz for _, sz in files) or 1
    segs = [(name, 0.98 * sz / total) for name, sz in files if name in vids]
    subs = sum(sz for name, sz in files if name not in vids)
    return segs + [("Subtitles & manifest", 0.98 * subs / total + 0.02)]


def failed_upload_text(pkg: lib.Package, failed: list[str]) -> str:
    """ "1080p Upload Failed", "Subs Upload Failed", "Manifest Upload Failed", or "2 Files Failed Upload"."""
    if len(failed) != 1:
        return f"{len(failed)} Files Failed Upload"
    name = failed[0]
    if name == "manifest":
        return "Manifest Upload Failed"
    label = next((v.get("label") for v in pkg.data.get("videos", []) if v.get("filename") == name), None)
    return f"{label or ('Subs' if name.lower().endswith('.vtt') else name)} Upload Failed"


def package_segments(pkg: lib.Package) -> list[tuple[str, float]]:
    """The whole run on one bar: the encode's steps (done: green), then the upload's, the same bar
    its queue card had while encoding."""
    versions = [{"label": v.get("label")} for v in pkg.data.get("videos", [])]
    return combine_segments(encode_segments(versions), upload_segments(pkg))


def upload_bar(p: float) -> float:
    """Where an upload's progress ``p`` (0..1) sits on the whole run's bar."""
    return ENCODE_SHARE + (1.0 - ENCODE_SHARE) * max(0.0, min(1.0, p))


# ============================================================================ list rows
class _Row(CardRow):
    HEIGHT = 125

    def __init__(self):
        super().__init__()
        self.setFixedHeight(self.HEIGHT)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 15)     # even room between the rows (as the Encode cards)
        lay.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = theme.EditableTitle(name="CardTitle")     # double-click to rename (see set_editable)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.title, 1)
        self.spinner = Spinner(14)
        top.addWidget(self.spinner)
        self.top_lay = top
        self.state = QHBoxLayout()
        top.addLayout(self.state)
        # right of the status: a plug when this card and one in the other list are the same movie
        self.plug = QLabel()
        self.plug.setFixedSize(16, 16)
        self.plug.hide()
        top.addWidget(self.plug)
        lay.addLayout(top)
        lay.addSpacing(1)
        self.sub = theme.ElideLabel(name="CardFile")
        self.sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sub_row = QHBoxLayout()
        sub_row.setSpacing(5)
        self.copy_mark = theme.CopyMark()        # left of the file name: a copy ("Title Year (2)")
        self.copy_mark.hide()
        sub_row.addWidget(self.copy_mark)
        sub_row.addWidget(self.sub, 1)
        lay.addLayout(sub_row)
        self.pills = QHBoxLayout()
        self.pills.setSpacing(4)
        self.pills.setContentsMargins(0, 4, 0, 0)
        lay.addLayout(self.pills)
        lay.addStretch(1)
        self.bar = theme.ProgressBubble(10)
        self.bar.bar.pause_key = "upload"        # no sweep while uploads are paused
        sp = self.bar.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.bar.setSizePolicy(sp)
        self.bar.hide()
        bar_box = QHBoxLayout()
        bar_box.setContentsMargins(0, 7, 2, 0)   # as much room above the icons as between the other rows
        bar_box.setSpacing(6)
        self.icons = QHBoxLayout()              # bottom-left: the trash can (and download) buttons
        self.icons.setSpacing(6)
        bar_box.addLayout(self.icons)
        bar_box.addSpacing(4)
        bar_box.addWidget(self.bar, 1)
        self.bar_box = bar_box
        lay.addLayout(bar_box)

    def set_linked(self, on: bool, tip: str = ""):
        """(Cards are no longer linked to each other: the plug never shows.)"""
        self.plug.hide()

    def set_state(self, text: str, kind: str, tip: str = "", on_click=None) -> Pill:
        """The status pill on the right. With ``on_click`` it is clickable (and calls it)."""
        self.set_done(kind == "copy")          # "Uploaded" / "Live": finished, so the card turns green
        self.set_failed(kind == "error")       # "Upload failed" / "Files missing": red
        self.set_running(kind == "running")    # uploading: the in-progress colour
        cur = getattr(self, "_state_pill", None)
        if cur is not None and getattr(self, "_state_key", None) == (kind, tip) and on_click is None:
            if cur.text() != text:             # same pill, new text (upload progress): no rebuild, no flicker
                cur.setText(text)
            return cur
        _clear(self.state)
        pill = Pill(text, kind, small=True)
        if on_click is not None:               # (a plain hover look and tip: not the stream-edit wording)
            pill._clickable = True
            pill.setAttribute(Qt.WidgetAttribute.WA_Hover)
            pill.setCursor(Qt.CursorShape.PointingHandCursor)
            pill.clicked.connect(on_click)
        if tip:
            pill.setToolTip(tip)
        self._state_pill, self._state_key = pill, (kind, tip)
        self.state.addWidget(pill)
        return pill

    def set_pills(self, pills):
        _clear(self.pills)
        for kind, text, *cloud in pills:        # faint: information only, nothing to click
            faint = kind if kind.endswith("_faint") else kind + "_faint"
            pill = Pill(text, faint if faint in theme.PILLS else kind, small=True)
            if cloud and cloud[0]:                 # some subtitles came from OpenSubtitles
                pill.set_cloud()
                pill.setToolTip("Includes subtitles downloaded from OpenSubtitles")
            self.pills.addWidget(pill)
        self.pills.addStretch(1)


def package_has_opensubs(p) -> bool:
    """Any of the package's subtitles downloaded from OpenSubtitles. Newer packages record it; for older
    ones it's worked out once from the OpenSubtitles download cache and written into package.json."""
    subs = p.data.get("subtitles") or []
    if any(st.get("source") == "OpenSubtitles" for st in subs):
        return True
    if not subs or p.data.get("opensubs_checked") or getattr(p, "_os_checked", False):
        return False
    p._os_checked = True
    try:
        _backfill_opensubs(p, subs)
    except Exception:
        pass
    return any(st.get("source") == "OpenSubtitles" for st in subs)


def _backfill_opensubs(p, subs: list) -> None:
    """Older packages didn't record where their subtitles came from: if the source movie's OpenSubtitles
    download folder holds a subtitle in the same language, mark that track and save package.json."""
    from .config import app_data_dir
    stem = Path((p.data.get("source") or {}).get("filename") or "").stem
    if not stem:
        return
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .") or "movie"
    folder = app_data_dir() / "downloaded_subtitles" / safe
    if not folder.is_dir():
        return
    langs = set()
    for f in folder.glob("os*.srt"):
        parts = f.name.split(".")
        if len(parts) >= 3 and f.stat().st_size > 0:
            langs.add(ff.norm_lang(parts[1]))
    for st in subs:
        if "source" not in st and ff.norm_lang(st.get("language", "")) in langs:
            st["source"] = "OpenSubtitles"
    p.data["opensubs_checked"] = True
    try:
        p.save()
    except OSError:
        pass


class PackageRow(_Row):
    compress_upload = True          # Settings → General → Encrypt Filename (set by LibraryPage)
    on_trash = None                 # set by LibraryPage: called with the package (Delete…)
    on_cancel = None                # set by LibraryPage: cancel this package's running upload
    queue_busy = False              # an upload queue is running: no single uploads
    uploading_name = None           # the package being uploaded right now (its trash becomes an X)
    run_done = False                # uploaded in this run: its bar stays full until it goes to the Trash
    upload_errors: dict = {}        # package name -> why its last upload failed (kept until it's tried again)
    on_retry = None                 # set by LibraryPage: called with the package (its red "Retry?" pill)
    on_rename = None                # set by LibraryPage: called with (package, new title)

    def __init__(self, pkg: lib.Package):
        super().__init__()
        self.spinner.pause_key = "upload"        # (only spins while uploading) a pause sign while paused
        self.title.renamed.connect(lambda t: PackageRow.on_rename and PackageRow.on_rename(self.pkg, t))
        self.trash = theme.TrashButton("Delete this encoded movie from this PC (the server isn't touched)")
        self.trash.set_kind("cancel", "Delete this encoded movie from this PC (the server isn't touched)")
        self.trash.clicked.connect(self._trash_clicked)
        self.icons.addWidget(self.trash)        # bottom-left corner, as on the queue cards
        self.pkg = pkg
        self.upload_progress: float | None = None
        self.refresh(None)

    def _active(self) -> bool:
        """This package's upload is the one running right now."""
        return self.upload_progress is not None and self.pkg.name == PackageRow.uploading_name

    def _trash_clicked(self):
        if self._active():
            PackageRow.on_cancel and PackageRow.on_cancel(self.pkg)
        else:
            PackageRow.on_trash and PackageRow.on_trash(self.pkg)

    def refresh(self, server: "ServerState | None"):
        p = self.pkg
        self.title.setText(p.display)
        if self._active():
            self.title.set_editable(False, why_not="Can't rename while it's uploading")
        else:
            self.title.set_editable(True, p.title)
        self.sub.setText(f"{p.name}  ·  encoded {_date(p.data.get('encoded_at', ''))}")
        self.copy_mark.setVisible(lib.is_copy(p))
        if getattr(self, "compress_upload", False) and not p.upload and not lib.names_compressed(p):
            self.sub.setText(self.sub.text() + f"  ·  uploads as {lib.base_name(lib.upload_names(p, True))}")
        self.setToolTip(str(p.folder))
        pills = [("neutral", p.data.get("runtime_hms", ""))]
        for v in p.data.get("videos", []):
            pills.append(("encode", f"{v.get('label')} {_size(v.get('size_bytes') or 0)}"))
        n = len(p.data.get("subtitles", []))
        if n:
            pills.append(("ready_faint", f"{n} sub{'s' if n > 1 else ''}", package_has_opensubs(p)))
        self.set_pills(pills)
        part = p.data.get("upload_partial") if not p.upload else None
        if part and part.get("failed") and not self._active():   # some files didn't upload: offer a retry
            retry = Pill(failed_upload_text(p, part["failed"]) + " - Retry?", "error", small=True, clickable=True)
            retry.setToolTip("These didn't upload: " + ", ".join(part["failed"]) +
                             (f"\n{part['error']}" if part.get("error") else "") +
                             "\nClick to upload them again (the files that made it stay on the server).")
            retry.clicked.connect(lambda pkg=p: PackageRow.on_retry and PackageRow.on_retry(pkg))
            self.pills.insertWidget(self.pills.count() - 1, retry)       # before the stretch

        up = p.upload
        missing = p.missing_files() if not p.data.get("local_files_removed") else []
        busy = self.upload_progress is not None
        if self._active():                       # the trash can becomes an X: cancel this upload
            self.trash.set_kind("cancel", "Cancel this upload (the queue moves on to the next movie)")
            self.trash.setEnabled(True)
        else:
            self.trash.set_kind("cancel", "Delete this encoded movie from this PC (you confirm first; the "
                                          "server isn't touched)")
            self.trash.setEnabled(not busy)
        if self.upload_progress is not None:
            self.set_linked(False)
        if self.upload_progress == 0.0:          # waiting for its turn in the upload queue
            self.set_state("Queued for upload", "neutral")
            self.spinner.stop()
            self.bar.show()
            self.bar.set_progress(upload_bar(0.0))   # the encode's part of the bar: done
            return
        if self.upload_progress is not None:
            self.bar.set_progress(upload_bar(self.upload_progress))
            step, frac = self.bar.segment_progress()
            self.set_state(f"{step} · {frac * 100:.0f}%", "running")
            self.spinner.start()
            self.bar.show()
            return
        self.spinner.stop()
        if self.run_done:                        # uploaded this run: the full bar until it goes to the Trash
            self.bar.set_segments(package_segments(p))
            self.bar.set_split(ENCODE_SHARE)
            self.bar.set_progress(1.0)
            self.bar.show()
        else:
            self.bar.hide()
        linked = False
        listed = server is not None
        up_remote = (up or {}).get("remote_folder", "")
        up_parent = up_remote.rsplit("/", 1)[0] if "/" in up_remote else ""
        on_server = listed and p.name in server.names
        if missing:
            self.set_state("Files missing", "error", "Missing: " + ", ".join(missing))
        elif up and listed and up_parent != server.base:
            self.set_state("Uploaded to another folder", "info", f"Uploaded to /{up_remote} "
                                                                 f"on {_date(up.get('uploaded_at', ''))}")
        elif up and listed and up_remote not in server.remotes:
            self.set_state("Gone from server", "warn", f"Uploaded {_date(up.get('uploaded_at', ''))}, "
                                                       "but the server no longer has this folder")
        elif up and listed and up_remote in server.problems:
            self.set_state("Incomplete on server", "warn", f"Uploaded {_date(up.get('uploaded_at', ''))}, but the "
                           "server copy has a problem (see its card on the right). Uploading again fixes it.")
        elif up:
            self.set_state(f"Uploaded {_date(up.get('uploaded_at', ''))}", "copy", up.get("manifest_url", ""))
        elif on_server:
            self.set_state("On server (not from here)", "info",
                           "A folder with this name exists on the server, but this package wasn't uploaded "
                           "from this PC. Uploading replaces the files.")
        elif p.name in PackageRow.upload_errors or (p.data.get("upload_partial") or {}).get("failed"):
            why = PackageRow.upload_errors.get(p.name) or p.data["upload_partial"].get("error") or ""
            self.set_state("Upload failed", "error", why + "\nClick Retry? on the card, or run the queue, "
                                                         "to try again.")
        else:
            self.set_state("Ready", "neutral", "Encoded and ready: running the queue uploads it")
        if not linked:
            self.set_linked(False)


class ServerRow(_Row):
    on_trash = None                 # set by LibraryPage: called with the entry (Remove from server…)
    on_rename = None                # set by LibraryPage: called with (entry, new title)
    on_download = None              # set by LibraryPage: called with the entry (download it)
    on_cancel_download = None       # set by LibraryPage: cancel the entry's running download
    on_make_json = None             # set by LibraryPage: write a manifest for a folder that has none
    FOLDER_ALPHA = 0.05             # the big folder drawn behind a folder card (not a movie)

    def __init__(self, entry: lib.ServerEntry, in_library: bool, opensubs: bool = False):
        super().__init__()
        self.entry = entry
        self.title.renamed.connect(lambda t: ServerRow.on_rename and ServerRow.on_rename(self.entry, t))
        self.trash = theme.TrashButton("Remove this movie from the server")
        self.trash.clicked.connect(lambda: ServerRow.on_trash and ServerRow.on_trash(self.entry))
        self.icons.addWidget(self.trash)
        self.down = theme.DownloadButton("Download this movie to this PC")
        self.down.clicked.connect(self._down_clicked)
        self.icons.addWidget(self.down)
        self.downloading = False
        self.pending = False             # a placeholder for a movie on its way (set_pending)
        self.is_folder = entry.is_folder
        e = entry
        if self.is_folder:
            self._as_folder(e)
            return
        self.title.setText(f"{e.title} ({e.year})" if e.year else e.title)
        bare = re.sub(r"\s*\(\d{4}\)\s*$", "", e.title) or e.title
        if e.manifest and e.manifest_url:
            self.title.set_editable(True, bare)
        else:
            self.title.set_editable(False, why_not="No manifest here, so there's no title to change")
        self.sub.setText(f"{e.remote}/" + (f"  ·  changed {_date(e.last_changed)}" if e.last_changed else ""))
        self.setToolTip(e.manifest_url or e.remote)
        pills = [("neutral", f"{len(e.files)} file{'s' if len(e.files) != 1 else ''}"), ("neutral", _size(e.size_bytes))]
        mp4 = sum(1 for f in e.files if str(f.get("ObjectName", "")).lower().endswith(".mp4"))
        vtt = sum(1 for f in e.files if str(f.get("ObjectName", "")).lower().endswith(".vtt"))
        if mp4:
            pills.append(("encode", f"{mp4} video{'s' if mp4 > 1 else ''}"))
        if vtt:
            pills.append(("ready_faint", f"{vtt} sub{'s' if vtt > 1 else ''}", opensubs))
        self.set_pills(pills)
        if e.manifest_url:
            cp = QPushButton(self)                 # bottom-right corner, large: the card's main action
            cp.setObjectName("IconBtn")
            cp.setIcon(theme.copy_icon())
            cp.setIconSize(QSize(self.COPY, self.COPY))
            side = self.COPY + 6
            cp.setStyleSheet(f"QPushButton#IconBtn {{ min-width: {side}px; max-width: {side}px; "
                             f"min-height: {side}px; max-height: {side}px; }}")
            cp.setFixedSize(side, side)
            cp.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            cp.setToolTip(f"Copy the JSON link\n{e.manifest_url}")
            cp.clicked.connect(lambda _=False, b=cp: self._copy(b))
            self.copy_btn = cp
            self._place_copy()
        missing = self._missing_files(e)
        healthy = not (e.error or e.is_empty or e.manifest is None or not mp4 or missing)
        self.down.setEnabled(healthy and not in_library)
        self.down.setToolTip("Download this movie to this PC (into the output folder), linking it with this "
                             "server copy" if healthy and not in_library else
                             "Already on this PC: its card on the left has a plug" if in_library else
                             "Only a complete movie (manifest, videos, all its files) can be downloaded")
        if e.error:
            self.set_state("Error", "error", e.error)
        elif e.is_empty:
            self.set_state("Empty folder", "warn", "Nothing in this folder (e.g. a cancelled upload).\n"
                           "The trash can removes it.")
        elif e.manifest is None and mp4:
            # videos (and subtitles) but no manifest: one click writes it (handy after copying files
            # in from another storage zone, or uploading them by hand)
            self.set_state("No JSON!", "warn", "No JSON manifest in this folder.\nClick to create one that links "
                           f"its {mp4} video{'s' if mp4 > 1 else ''}" + (f" and {vtt} subtitle{'s' if vtt > 1 else ''}"
                                                                     if vtt else "") + " through your pull zone",
                           on_click=lambda: ServerRow.on_make_json and ServerRow.on_make_json(self.entry)
                           ).set_paper()
        elif e.manifest is None:                 # subtitles / .json files, but no videos and no manifest
            self.set_state("No JSON!", "warn", "No JSON manifest (and no .mp4 videos) in this folder").set_paper()
        elif not mp4:
            self.set_state("No videos", "warn", "The manifest is there, but the folder has no .mp4 files")
        elif missing:
            self.set_state("Files missing", "warn", "The manifest links to files that aren't in this folder:\n"
                           + "\n".join(missing[:8]))
        else:                                    # healthy, live on the server
            self.set_state("Ready", "copy", f"{e.manifest_url}\nLive on the server" +
                           ("" if in_library else ". The arrow downloads it to this PC"))

    def _as_folder(self, e: lib.ServerEntry):
        """A folder to open (none of a movie's files in it): no status, a big faint folder behind it;
        double-clicking it lists what's inside."""
        self.title.setText(e.folder)
        self.title.set_editable(False, why_not="A folder, not a movie: double-click the card to open it")
        self.sub.setText(f"{e.remote}/" + (f"  ·  changed {_date(e.last_changed)}" if e.last_changed else ""))
        self.setToolTip(f"/{e.remote}\nDouble-click to open this folder")
        pills = []
        if e.subdirs:
            pills.append(("neutral", f"{e.subdirs} folder{'s' if e.subdirs != 1 else ''}"))
        if e.files:
            pills += [("neutral", f"{len(e.files)} file{'s' if len(e.files) != 1 else ''}"),
                      ("neutral", _size(e.size_bytes))]
        if not pills:
            pills.append(("neutral", "Empty"))
        self._folder_pills = pills
        self.set_pills(pills)
        self.down.hide()
        if e.app_folder or e.app_root:
            self.trash.setToolTip("Delete this folder and everything in it from the server… ("
                                  + ("made with New folder)" if e.app_folder else f"inside /{e.app_root}, made with "
                                                                                   "New folder)"))
        elif e.is_empty:
            self.trash.setToolTip("Remove this empty folder from the server")
        else:
            self.trash.setEnabled(False)
            self.trash.setToolTip("Locked: this folder wasn't made with New folder, so the app never deletes it")

    def set_movie_count(self, n: int):
        """A folder card: a green pill with how many of its subfolders hold a movie (none: no pill)."""
        if not self.is_folder:
            return
        pills = list(getattr(self, "_folder_pills", []))
        if n:
            pills.insert(0, ("copy", f"{n} movie{'s' if n != 1 else ''}"))
        self.set_pills(pills)
        lim = lib.FOLDER_SCAN_LIMIT
        self.setToolTip(f"/{self.entry.remote}\n" + (f"{n} movie folder{'s' if n != 1 else ''} inside"
                        + (f" (of the first {lim} subfolders)" if self.entry.subdirs > lim else "") + "\n"
                        if n else "") + "Double-click to open this folder")

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if not self.is_folder:
            return
        from PySide6.QtCore import QPointF, QRectF
        from PySide6.QtGui import QColor, QPainter
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height() * 0.62                 # big, right of the middle: a thick outline, not filled
        w = h * 1.3
        pen_w = max(4.0, h * 0.07)
        r = QRectF(self.width() * 0.70 - w / 2, (self.height() - h) / 2, w, h)
        r = r.adjusted(pen_w / 2, pen_w / 2, -pen_w / 2, -pen_w / 2)
        c = QColor(theme.TEXT)
        c.setAlphaF(self.FOLDER_ALPHA)
        from PySide6.QtGui import QPen
        p.setPen(QPen(c, pen_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(theme.folder_path(r))
        if not self.entry.deletable_folder:      # locked: a padlock inside the folder, same faint ink
            s = r.height() * 0.42
            cx, cy = r.center().x(), r.center().y() + r.height() * 0.08
            lw = max(2.5, pen_w * 0.6)
            p.setPen(QPen(c, lw, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            body = QRectF(cx - s * 0.5, cy - s * 0.12, s, s * 0.72)
            p.drawRoundedRect(body, s * 0.12, s * 0.12)
            shackle = QRectF(cx - s * 0.3, cy - s * 0.58, s * 0.6, s * 0.92)
            p.drawArc(shackle, 0, 180 * 16)
            p.drawLine(QPointF(shackle.left(), cy - s * 0.12 - 0.5), QPointF(shackle.left(), shackle.center().y()))
            p.drawLine(QPointF(shackle.right(), cy - s * 0.12 - 0.5), QPointF(shackle.right(), shackle.center().y()))
            p.setBrush(c)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(cx, cy + s * 0.2), s * 0.07, s * 0.07)
        p.end()

    def _down_clicked(self):
        if self.downloading:
            ServerRow.on_cancel_download and ServerRow.on_cancel_download(self.entry)
        else:
            ServerRow.on_download and ServerRow.on_download(self.entry)

    def set_downloading(self, frac: float):
        """Being downloaded to this PC: the in-progress colour with a percentage; the arrow becomes an X."""
        self.downloading = True
        self.set_state(f"Downloading · {frac * 100:.0f}%", "running", "Downloading this movie to this PC")
        self.set_linked(False)
        self.spinner._fixed = None
        self.spinner.start()
        self.down.set_kind("cancel", "Cancel the download (nothing is kept)")
        self.down.setEnabled(True)
        self.trash.setEnabled(False)
        self.title.set_editable(False, why_not="Being downloaded")

    def set_uploading(self):
        """This folder is being uploaded right now (its manifest comes last): not "No manifest"."""
        self.set_state("Uploading…", "running", "This movie is being uploaded; its manifest is sent last")
        self.set_linked(False)
        self.spinner._fixed = None
        self.spinner.start()

    def set_pending(self, title: str, stage: str):
        """A movie the running queue is about to upload here: an empty folder, yellow with a throbber,
        from the moment its encode starts until its real folder is listed."""
        self.pending = True
        self.title.setText(title)
        self.title.set_editable(False, why_not="Being uploaded")
        self.set_pills([("neutral", stage)])
        self.set_state("Uploading…", "running", f"{title} is on its way: its files are uploaded here once "
                       "it's encoded, the manifest last")
        self.set_linked(False)
        self.spinner._fixed = None
        self.spinner.start()
        self.down.hide()
        self.trash.setEnabled(False)
        self.trash.setToolTip("Being uploaded")
        self.setToolTip(f"/{self.entry.remote}\nBeing uploaded")

    def set_deleting(self):
        """Being removed from the server: red, with a throbber, until the list is checked again."""
        self.set_state("Deleting…", "error", "Removing this movie's files from the server")
        self.set_linked(False)
        self.spinner._fixed = theme.PILLS["error"][0]
        self.spinner.start()
        self.trash.setEnabled(False)
        self.title.set_editable(False, why_not="Being removed from the server")

    def set_making_json(self):
        """A manifest is being written for this folder: the in-progress colour, with a throbber."""
        self.set_state("Writing JSON…", "running", "Creating this folder's manifest")
        self.spinner._fixed = None
        self.spinner.start()
        self.trash.setEnabled(False)

    def set_renaming(self, title: str = ""):
        """Its manifest is being rewritten with a new title: the in-progress colour, with a throbber
        (and the new title already showing)."""
        if title:
            self.title.setText(title)
        self.set_state("Renaming…", "running", "Rewriting this movie's manifest with the new title")
        self.spinner._fixed = None
        self.spinner.start()
        self.trash.setEnabled(False)
        self.title.set_editable(False, why_not="Being renamed on the server")

    @staticmethod
    def _missing_files(e: lib.ServerEntry) -> list[str]:
        """Files the manifest links to (in this folder) that the folder doesn't have."""
        from urllib.parse import unquote, urlparse
        have = {str(f.get("ObjectName", "")) for f in e.files}
        folder = "/" + e.remote.strip("/") + "/"
        out = []

        def walk(v):
            if isinstance(v, dict):
                for x in v.values():
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
            elif isinstance(v, str) and v.startswith(("http://", "https://")):
                path = unquote(urlparse(v).path)
                if path.startswith(folder):
                    name = path[len(folder):]
                    if name and "/" not in name and name not in have and name not in out:
                        out.append(name)
        walk(e.manifest or {})
        return out


    COPY = 30                       # copy icon size (px)

    def _place_copy(self):
        b = getattr(self, "copy_btn", None)
        if b is not None:      # inside the card's own padding (right 14, bottom 16), like the trash can
            b.move(self.width() - 14 - b.width() + 3, self.height() - 16 - b.height() + 4)
            b.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_copy()

    def _copy(self, button: QPushButton):
        QGuiApplication.clipboard().setText(self.entry.manifest_url)
        from PySide6.QtWidgets import QToolTip
        QToolTip.showText(button.mapToGlobal(button.rect().bottomLeft()), "JSON link copied", button)


def server_issue(e: lib.ServerEntry) -> str:
    """Why a server folder isn't a complete movie ("" when it is)."""
    if e.error:
        return "error"
    if e.is_folder:                          # a folder to open (or an empty one), not a movie
        return ""
    if e.is_empty:
        return "empty folder"
    if e.manifest is None:
        return "no JSON"
    if not any(str(f.get("ObjectName", "")).lower().endswith(".mp4") for f in e.files):
        return "no videos"
    if ServerRow._missing_files(e):
        return "files missing"
    return ""


class ServerState:
    """What the last server listing saw: the folder it listed and the movies in it."""

    def __init__(self, base: str, entries: list[lib.ServerEntry]):
        self.base = base
        self.names = {e.folder for e in entries}
        self.remotes = {e.remote for e in entries}
        # folders that are on the server but not complete (what the server cards flag)
        self.problems = {e.remote for e in entries if server_issue(e)}


# ============================================================================ server browser
class ServerBrowser(QDialog):
    """Navigate the storage zone's folders, see which hold movies, and pick the library folder."""

    class _Sig(QObject):
        listed = Signal(int, str, object, object)       # request id, path, entries, error
        scanned = Signal(int, str, object)              # request id, subfolder, info dict

    def __init__(self, parent, settings: dict):
        super().__init__(parent)
        self.setWindowTitle("Choose the server folder")
        self.resize(720, 560)
        self.settings = settings
        self.chosen: str | None = None
        self.path = settings.get("bunny_base_path", "").strip("/")
        self._req = 0
        self.sig = self._Sig()
        self.sig.listed.connect(self._on_listed)
        self.sig.scanned.connect(self._on_scanned)
        self._rows: dict[str, _Row] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(8)
        zone = settings.get("bunny_storage_zone", "")
        top = QHBoxLayout()
        self.up_btn = QPushButton("↑ Up")
        self.up_btn.clicked.connect(self._up)
        top.addWidget(self.up_btn)
        top.addWidget(_label(f"<b>{zone}</b> :", ""))
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("/  (root of the storage zone)")
        self.path_edit.returnPressed.connect(lambda: self.open_path(self.path_edit.text()))
        top.addWidget(self.path_edit, 1)
        go = QPushButton("Go")
        go.clicked.connect(lambda: self.open_path(self.path_edit.text()))
        top.addWidget(go)
        rescan = QPushButton("Rescan")
        rescan.clicked.connect(lambda: self.open_path(self.path))
        top.addWidget(rescan)
        new = QPushButton("New folder…")
        new.setToolTip("Make a new, empty folder here (folders made this way can be deleted again)")
        new.clicked.connect(self._new_folder)
        top.addWidget(new)
        lay.addLayout(top)
        srow = QHBoxLayout()
        self.spin = Spinner(16)
        srow.addWidget(self.spin)
        self.summary = _label("", "Muted", wrap=True)
        srow.addWidget(self.summary, 1)
        lay.addLayout(srow)
        self.list = QListWidget()
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        theme.install_card_list(self.list)
        self.list.itemDoubleClicked.connect(self._enter)
        lay.addWidget(self.list, 1)
        hint = _label("Double-click a folder to open it. A folder holding movie folders (each with videos and a "
                      "JSON manifest) is a good library folder. A folder that doesn't exist yet is created by "
                      "the first upload: type its path above and press Go.", "Faint", wrap=True)
        lay.addWidget(hint)
        bb = QHBoxLayout()
        bb.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.use_btn = QPushButton("Use this folder")
        self.use_btn.setObjectName("Primary")
        self.use_btn.clicked.connect(self._use)
        bb.addWidget(cancel)
        bb.addWidget(self.use_btn)
        lay.addLayout(bb)
        self.open_path(self.path)

    def open_path(self, path: str):
        self.path = "/".join(p for p in path.strip().strip("/").split("/") if p and p != ".")
        self.path_edit.setText("/" + self.path)
        self.up_btn.setEnabled(bool(self.path))
        self.use_btn.setText(f"Use /{self.path}" if self.path else "Use the zone root")
        self.list.clear()
        self._rows.clear()
        self.summary.setText("Listing…")
        self.spin.start()
        self._req += 1
        req, path, settings = self._req, self.path, self.settings

        def work():
            try:
                entries = BunnyStorage(settings).list_dir(path)
                self.sig.listed.emit(req, path, entries, None)
            except Exception as e:
                self.sig.listed.emit(req, path, None, str(e))
        threading.Thread(target=work, daemon=True, name="browse").start()

    def _on_listed(self, req: int, path: str, entries, err):
        if req != self._req:
            return
        if err:
            self.spin.stop()
            self.summary.setText(f"Couldn't list /{path}: {err}")
            return
        dirs = sorted((e["ObjectName"] for e in entries if e.get("IsDirectory")), key=str.lower)
        files = [e for e in entries if not e.get("IsDirectory")]
        self._counts = {"movies": 0, "folders": len(dirs), "scanned": 0}
        here_movie = any(str(f.get("ObjectName", "")).lower().endswith(".mp4") for f in files)
        self.summary.setText(f"/{path}: {len(dirs)} folder{'s' if len(dirs) != 1 else ''}, "
                             f"{len(files)} file{'s' if len(files) != 1 else ''}" +
                             (" (this looks like a single movie's folder; its parent is "
                              "probably the library folder)" if here_movie else "") +
                             ("  ·  scanning for movies…" if dirs else ""))
        if not dirs:
            self.spin.stop()
            empty = QListWidgetItem("No subfolders here.")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(empty)
        for d in dirs:
            row = _Row()
            row.title.setText(d)
            row.sub.setText("/" + "/".join(p for p in (path, d) if p))
            row.spinner.start()
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, d)
            item.setSizeHint(QSize(100, _Row.HEIGHT))
            self.list.addItem(item)
            self.list.setItemWidget(item, row)
            self._rows[d] = row
        settings = dict(self.settings)
        sem = threading.Semaphore(6)

        def scan(d: str):
            with sem:
                if req != self._req:
                    return
                remote = "/".join(p for p in (path, d) if p)
                try:
                    items = BunnyStorage(settings).list_dir(remote)
                except Exception as e:
                    self.sig.scanned.emit(req, d, {"error": str(e)})
                    return
                names = [str(i.get("ObjectName", "")) for i in items if not i.get("IsDirectory")]
                self.sig.scanned.emit(req, d, {
                    "mp4": sum(n.lower().endswith(".mp4") for n in names),
                    "vtt": sum(n.lower().endswith(".vtt") for n in names),
                    "json": sum(n.lower().endswith(".json") for n in names),
                    "dirs": sum(1 for i in items if i.get("IsDirectory")),
                    "size": sum(int(i.get("Length") or 0) for i in items if not i.get("IsDirectory")),
                })
        for d in dirs[:300]:
            threading.Thread(target=scan, args=(d,), daemon=True).start()

    def _on_scanned(self, req: int, d: str, info: dict):
        if req != self._req or d not in self._rows:
            return
        row = self._rows[d]
        row.spinner.stop()
        self._counts["scanned"] += 1
        if "error" in info:
            row.set_state("Error", "error", info["error"])
        elif info["mp4"] and info["json"]:
            self._counts["movies"] += 1
            row.set_state("Movie", "copy")
            pills = [("encode", f"{info['mp4']} video{'s' if info['mp4'] > 1 else ''}")]
            if info["vtt"]:
                pills.append(("ready_faint", f"{info['vtt']} sub{'s' if info['vtt'] > 1 else ''}"))
            pills.append(("neutral", _size(info["size"])))
            row.set_pills(pills)
        elif info["dirs"]:
            row.set_state(f"{info['dirs']} folder{'s' if info['dirs'] > 1 else ''}", "neutral")
        elif info["mp4"]:
            row.set_state("Videos, No JSON!", "warn").set_paper()
        else:
            row.set_state("Empty" if not info["size"] else "Other files", "neutral")
        c = self._counts
        if c["scanned"] >= min(c["folders"], 300):
            self.spin.stop()
            txt = self.summary.text().replace("  ·  scanning for movies…", "")
            self.summary.setText(txt + f"  ·  {c['movies']} movie folder{'s' if c['movies'] != 1 else ''} found")

    def _new_folder(self):
        page = self.parent()
        if hasattr(page, "new_server_folder") and page.new_server_folder(self.path):
            self.open_path(self.path)

    def _enter(self, item: QListWidgetItem):
        d = item.data(Qt.ItemDataRole.UserRole)
        if d:
            self.open_path("/".join(p for p in (self.path, d) if p))

    def _up(self):
        self.open_path(self.path.rsplit("/", 1)[0] if "/" in self.path else "")

    def _use(self):
        self.chosen = self.path
        self.accept()


# ============================================================================ worker bridge
class MakeJsonDialog(QDialog):
    """Title and year for a manifest written for a server folder that has none."""

    def __init__(self, parent, entry: lib.ServerEntry, title: str, year):
        super().__init__(parent)
        self.setWindowTitle("Create JSON")
        names = [str(f.get("ObjectName", "")) for f in entry.files]
        mp4 = [n for n in names if n.lower().endswith(".mp4")]
        vtt = [n for n in names if n.lower().endswith(".vtt")]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        head = QLabel(f"<b>Create a JSON manifest in /{escape(entry.remote)}/</b><br><br>It links the "
                      f"{len(mp4)} video{'s' if len(mp4) != 1 else ''}"
                      + (f" and {len(vtt)} subtitle{'s' if len(vtt) != 1 else ''}" if vtt else "")
                      + " in this folder through your pull zone, using your manifest template. Nothing "
                        "else in the folder changes.")
        head.setWordWrap(True)
        head.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(head)
        files = QLabel("<br>".join(escape(n) for n in (mp4 + vtt)[:12]) + ("<br>…" if len(mp4 + vtt) > 12 else ""))
        files.setObjectName("Muted")
        files.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(files)
        form = QFormLayout()
        self.title = QLineEdit(title)
        self.title.setPlaceholderText("Movie title")
        self.year = QLineEdit(str(year or ""))
        self.year.setPlaceholderText("e.g. 1968")
        self.year.setMaxLength(4)
        form.addRow("Title:", self.title)
        form.addRow("Year:", self.year)
        lay.addLayout(form)
        hint = QLabel("The title and year go into the manifest (and OMDb fills in the rest when it finds the "
                      "movie). Check them: a shrunk folder name can't be turned back into the full title.")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.go = QPushButton("Create JSON")
        self.go.setObjectName("Primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        btns.addWidget(cancel)
        btns.addWidget(self.go)
        lay.addLayout(btns)
        self.title.textChanged.connect(self._check)
        self.year.textChanged.connect(self._check)
        self._check()
        self.resize(520, self.sizeHint().height())

    def _check(self):
        y = self.year.text().strip()
        self.go.setEnabled(bool(self.title.text().strip()) and (not y or bool(re.fullmatch(r"(18|19|20)\d\d", y))))

    def values(self) -> tuple[str, object]:
        y = self.year.text().strip()
        return self.title.text().strip(), int(y) if y else None


class _Signals(QObject):
    log = Signal(str)
    progress = Signal(str, float)            # package folder name, 0..1
    uploaded = Signal(str, object)           # package folder name, upload record
    upload_checked = Signal(str, object)     # package folder name, its server folder (ServerEntry) or None
    failed = Signal(str, str)
    uploads_finished = Signal()
    server_listed = Signal(object, object)   # entries | None, error | None
    folder_counted = Signal(str, object, bool)   # remote folder, {movie remote: bytes} | None, complete
    removed = Signal(object, object)         # removed remote paths, errors
    renamed = Signal(str, str, str)          # remote folder, new manifest URL ("" on failure), error
    made_json = Signal(str, str, str)        # remote folder, new manifest URL ("" on failure), error
    download_progress = Signal(str, float)   # remote folder, 0..1
    downloaded = Signal(str, str)            # remote folder, error ("" when done, "cancelled")


class TrashCacheButton(QPushButton):
    """A box button: a trash can, "Trash Cache", and how full it is ("- 2/3 Items"). Its parts sit as one
    centred group with even gaps; the box is sized once for its longest message, so it never resizes,
    and a hidden "!" keeps its place so the text doesn't shift when it appears."""

    GAP = 7
    PAD = 12
    LONGEST = ("Trash Cleared!", "- 888.88 GiB freed!")       # what the box must always fit

    def __init__(self):
        super().__init__()
        self.setObjectName("TrashCache")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(self.PAD, 0, self.PAD, 0)
        lay.setSpacing(self.GAP)
        self.icon_lbl = QLabel()
        self.text_lbl = QLabel("Trash Cache")
        self.count_lbl = QLabel()
        self.count_lbl.setTextFormat(Qt.TextFormat.RichText)
        lay.addStretch(1)
        for w in (self.icon_lbl, self.text_lbl, self.count_lbl):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(w)
        lay.addStretch(1)
        self.setMinimumHeight(32)
        fm = self.text_lbl.fontMetrics()
        widest = max(fm.horizontalAdvance(self.LONGEST[0]) + self.GAP + fm.horizontalAdvance(self.LONGEST[1]),
                     fm.horizontalAdvance("Trash Cache") + self.GAP + fm.horizontalAdvance("- 88/99 Items !"))
        self.setFixedWidth(2 * self.PAD + 18 + self.GAP + widest + 4)
        self._glow = 0.0                     # 0..1: the text's pulse towards white
        self._cleared = QTimer(self)
        self._cleared.setSingleShot(True)
        self._cleared.timeout.connect(self._end_cleared)
        self.n, self.auto_at, self._near = 0, 0, False
        self.set_count(0)

    # ---- colours: normal, dimmed when empty, and the pulse's glow towards white
    @staticmethod
    def _mix(color: str, a: float) -> str:
        from PySide6.QtGui import QColor
        c, w = QColor(color), QColor("#ffffff")
        return QColor(round(c.red() + (w.red() - c.red()) * a), round(c.green() + (w.green() - c.green()) * a),
                      round(c.blue() + (w.blue() - c.blue()) * a)).name()

    def _paint_text(self):
        on = self.isEnabled()
        title = self._mix(theme.TEXT if on else theme.FAINT, self._glow)
        faint = self._mix(theme.FAINT, self._glow)
        icon = self._mix(theme.MUTED if on else theme.FAINT, self._glow)
        self.icon_lbl.setPixmap(theme.trash_icon(icon, 36).pixmap(18, 18))
        self.text_lbl.setStyleSheet(f"background: transparent; color: {title};")
        self.count_lbl.setStyleSheet(f"background: transparent; color: {faint};")
        self.count_lbl.setText(self._count_html())

    def _count_html(self) -> str:
        from html import escape
        text = getattr(self, "_count_text", "")
        bang = "" if self._cleared.isActive() else (
            " !" if self._near else " <span style='color: rgba(0,0,0,0)'>!</span>")   # keeps its place
        return escape(text) + bang

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.EnabledChange:
            self._paint_text()

    def pulse(self, times: int = 2, ms: int = 500):
        """The box's neutral pulse, with its text and icon glowing white in step."""
        import math
        from PySide6.QtCore import QEasingCurve, QVariantAnimation
        theme.pulse(self, theme.NEUTRAL_PULSE, times=times, ms=ms)
        old = getattr(self, "_glow_anim", None)
        if old is not None:
            old.stop()
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(float(times))
        anim.setDuration(ms * times)
        anim.setEasingCurve(QEasingCurve.Type.Linear)

        def step(v):
            self._glow = abs(math.sin(math.pi * float(v)))
            self._paint_text()

        def end():
            self._glow = 0.0
            self._paint_text()
        anim.valueChanged.connect(step)
        anim.finished.connect(end)
        self._glow_anim = anim
        anim.start()

    # ---- content
    def set_count(self, n: int, auto_at: int = 0):
        """``auto_at``: the auto-clear threshold (0 = off); one more movie than that clears it."""
        self.n, self.auto_at = n, auto_at
        if self._cleared.isActive():         # "Trash Cleared!" is showing: update when it ends
            return
        self._near = bool(auto_at) and n >= auto_at
        shown = f"{n}/{auto_at}" if auto_at else f"{n}"            # 2/3: how full it is
        self._count_text = f"- {shown} Item{'s' if (n != 1 or auto_at) else ''}"
        # a fixed width for this many digits (as wide as 8s), so 1/3 -> 2/3 never nudges the text
        eights = "8" * len(str(n))
        fm = self.count_lbl.fontMetrics()
        self.count_lbl.setFixedWidth(fm.horizontalAdvance(f"- {eights}{'/' + str(auto_at) if auto_at else ''} Items !") + 1)
        self.text_lbl.setText("Trash Cache")
        self.setEnabled(n > 0)
        self._paint_text()
        tip = ("Finished movies (encoded and uploaded) leave the list and wait here, their files still "
               "on this PC.\nClick to delete their files from this PC. Nothing is deleted from the server."
               if n else "Empty. Finished movies (encoded and uploaded) leave the list and wait here.")
        if self._near:
            tip = ("⚠ About to be auto-cleared: the next finished movie deletes the Trash Cache's files from this "
                   f"PC (more than {auto_at} in it; Settings → General).\n\n" + tip)
        elif auto_at and n:
            tip += f"\nIt's cleared automatically when it holds more than {auto_at} (Settings → General)."
        self.setToolTip(tip)

    def show_cleared(self, freed: str = "", ms: int = 3000):
        """Auto-cleared: "Trash Cleared! - 12.67 GiB freed!" in the box for a moment, with the pulse."""
        self._cleared.start(ms)
        self.text_lbl.setText("Trash Cleared!")
        self._near = False
        self._count_text = f"- {freed} freed!" if freed else ""
        self.count_lbl.setFixedWidth(self.count_lbl.fontMetrics().horizontalAdvance(self._count_text) + 1)
        self.setToolTip(f"The Trash Cache was cleared automatically: {freed} freed on this PC" if freed else "")
        self.setEnabled(True)                # (drawn normally while the message shows)
        self._paint_text()
        self.pulse(times=2, ms=600)

    def _end_cleared(self):
        self.set_count(self.n, self.auto_at)


class LibraryPage(QWidget):
    count_changed = Signal(int)
    activity = Signal(int, float)             # packages left to upload, overall progress 0..1
    activity_finished = Signal(int, int)      # failed uploads, packages in the run

    def __init__(self, window):
        super().__init__()
        self.win = window
        self.packages: list[lib.Package] = []
        self.server: list[lib.ServerEntry] | None = None     # None = never checked
        self.server_checked_at: datetime | None = None
        self._rows: dict[str, tuple[QListWidgetItem, PackageRow]] = {}
        self._downloads: dict[str, dict] = {}       # remote folder -> {"cancel": Event, "progress": 0..1}
        self._upload_queue: list[lib.Package] = []
        self._run = {"total": 0, "done": 0, "errors": 0}
        self._upload_thread: threading.Thread | None = None
        # upload queue: custom card order (package names + the line), and the running queue's state
        self._order: list[str] = []
        self._line_state = "idle"
        self._line_item = None
        self._up_active = False          # an upload queue is running
        self._up_anchor = None           # package name the queue continues from
        self._up_first = None            # the movie a single Upload was started on (uploaded or not)
        self._up_explicit = None         # a fixed list of names (older callers / tests)
        self._up_tried: set = set()
        self._up_opts: dict = {}
        self._up_stopped = False
        self._unseen: set[str] = set()              # packages uploaded while another tab was shown
        self._speed_hist: dict[str, list] = {}      # upload speed: recent (time, progress) per package
        self._last_speed: dict[str, float] = {}
        self._speed_shown: dict[str, tuple] = {}     # the speed text on a card and when it last changed
        self._speed_total: dict[str, int] = {}
        self._cancel = threading.Event()
        self._listing = False
        self._relist = False
        self.sig = _Signals()
        self.sig.log.connect(self.log)
        self.sig.progress.connect(self._on_progress)
        self.sig.uploaded.connect(self._on_uploaded)
        self.sig.upload_checked.connect(self._on_upload_checked)
        self.sig.failed.connect(self._on_failed)
        self.sig.uploads_finished.connect(self._on_uploads_finished)
        self.sig.server_listed.connect(self._on_server_listed)
        self.sig.folder_counted.connect(self._on_folder_counted)
        self._folder_counted_at: dict[str, float] = {}   # remote -> when its subfolders were last looked into
        self._counting: set[str] = set()
        self._catalog: lib.ServerCatalog | None = None
        self.sig.removed.connect(self._on_removed)
        self.sig.renamed.connect(self._on_server_renamed)
        self.sig.made_json.connect(self._on_made_json)
        self.sig.download_progress.connect(self._on_download_progress)
        self.sig.downloaded.connect(self._on_downloaded)
        self.server_base = ""                 # base path of the last listing
        self._just_uploaded: set[str] = set()  # remote folders uploaded since the last listing
        self._finished: set[str] = set()        # packages just uploaded (going to the Trash Cache)
        self._pending: dict = {}               # placeholder folders on the server list: key -> folder, title, stage
        self._waiting: set[str] = set()         # encoded this run, waiting for their upload ("Queued for upload")
        self._etas: dict[str, Eta] = {}       # package name -> time left of its running upload

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 12, 0, 12)
        outer.setSpacing(12)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(10)
        split.setChildrenCollapsible(False)
        outer.addWidget(split, 1)

        # ---------------------------------------------------------- local: the queue and the encoded movies
        # One list: movies waiting to be encoded (queue cards, from MainWindow) and encoded packages, with
        # one queue line. Running the queue encodes each movie above the line and uploads it straight after.
        left = QFrame()
        left.setObjectName("Panel")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 12, 12, 12)
        ll.setSpacing(8)
        lh = QHBoxLayout()
        lh.addWidget(_label("On this PC", "H2"))
        self.local_count = _label("", "Badge")
        self.local_count.hide()
        lh.addWidget(self.local_count)
        lh.addStretch(1)
        self.del_sel_btn = QPushButton("Delete selection")       # only while several cards are selected
        self.del_sel_btn.setObjectName("DeleteSel")
        self.del_sel_btn.setToolTip("Clear the selected movies from the queue, and delete the selected encoded "
                                    "movies from this PC (not from the server; you confirm first)")
        self.del_sel_btn.clicked.connect(self.delete_selected)
        self.del_sel_btn.hide()
        lh.addWidget(self.del_sel_btn)
        add_btn = QPushButton("Add files…")
        add_btn.setObjectName("Flat")
        add_btn.clicked.connect(lambda: self.win.browse())
        lh.addWidget(add_btn)
        rescan = QPushButton("Rescan")
        rescan.setObjectName("Flat")
        rescan.setToolTip("Re-read the output folder")
        rescan.clicked.connect(self.reload_local)
        lh.addWidget(rescan)
        open_out = QPushButton("Open folder")
        open_out.setObjectName("Flat")
        open_out.clicked.connect(lambda: self._open_output())
        lh.addWidget(open_out)
        ll.addLayout(lh)
        self.local_stack = QStackedWidget()
        self.local_empty = self._drop_here()
        self.local_stack.addWidget(self.local_empty)
        self.local_list = theme.ReorderList()      # cards and the queue line can be dragged
        self.local_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.local_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.local_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.local_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        theme.install_card_list(self.local_list)
        self.local_list.itemSelectionChanged.connect(self._update_buttons)
        self.local_list.itemDoubleClicked.connect(self._local_double_clicked)
        self.local_list.reordered.connect(self._on_local_reordered)
        self.local_list.currentRowChanged.connect(lambda _r: self._update_buttons())
        self.local_stack.addWidget(self.local_list)
        ll.addWidget(self.local_stack, 1)
        lb = QHBoxLayout()
        lb.setSpacing(6)
        PackageRow.compress_upload = bool(self._settings().get("shrink_filename_upload", True))
        PackageRow.on_trash = lambda p: self.delete_packages([p])
        PackageRow.on_retry = self.upload_one         # a red "… Upload Failed - Retry?" pill
        PackageRow.on_cancel = lambda p: self.cancel_current_upload()
        ServerRow.on_trash = self._trash_server
        ServerRow.on_rename = self.rename_server_movie
        ServerRow.on_download = self.download_server_movie
        ServerRow.on_make_json = self.make_server_json
        ServerRow.on_cancel_download = lambda e: (self._downloads.get(e.remote) or {}).get("cancel", threading.Event()).set()
        PackageRow.on_rename = self.rename_package
        # Finished movies (encoded and uploaded) leave the list for the Trash Cache: their files stay on
        # this PC until it's cleared (the server is never touched).
        self.trash_btn = TrashCacheButton()
        self.trash_btn.clicked.connect(self.clear_trash_cache)
        lb.addWidget(self.trash_btn)
        lb.addStretch(0)
        lb.addSpacing(8)
        # encoding preset (Settings → Encoding presets): every queue card still waiting, and movies
        # added after, use the one picked here
        self.preset_box = theme.ElideDropUpCombo()
        self.preset_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset_box.setMinimumContentsLength(14)
        self.preset_box.setMinimumWidth(250)
        self.preset_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.preset_box.setMaximumWidth(420)
        self.preset_box.view().setMinimumWidth(380)          # the list shows the presets' full names
        self.preset_box.currentIndexChanged.connect(self._preset_picked)
        self.reload_presets()
        lb.addWidget(self.preset_box)
        lb.addSpacing(6)
        # encode speed: a list that opens upwards (it sits at the bottom of the window)
        from . import encoding as enc
        self.speed_box = theme.DropUpCombo()
        for key, label in enc.ENCODE_SPEEDS:              # a turtle, a rabbit and a rocket
            self.speed_box.addItem(theme.SPEED_ICONS[key](theme.MUTED, 18), label, key)
        self.speed_box.setIconSize(QSize(18, 18))
        self.speed_box.setItemDelegate(theme.ColumnsDelegate(self.speed_box))   # the (…) parts line up
        # one fixed width that fits the longest choice (icon, text, arrow), growing out to the left
        fm = self.speed_box.fontMetrics()
        longest = max(fm.horizontalAdvance(self.speed_box.itemText(i)) for i in range(self.speed_box.count()))
        self.speed_box.setFixedWidth(longest + 18 + 8 + 24 + 40)
        self.speed_box.setToolTip("Slow (default): x264's \"slower\" preset, two passes: the best quality.\n"
                                  "Fast: the \"medium\" preset, about twice as fast, a slightly softer picture for the\n"
                                  "same file size. Turbo: the \"fast\" preset, one pass per video stream: quickest, and the\n"
                                  "bitrate is spent less evenly (busy scenes get worse). With GPU Acceleration on\n"
                                  "(Settings → General) and an NVIDIA GPU, Fast and Turbo encode with NVENC: much faster.\n"
                                  "Applies to movies that start encoding after you change it.")
        self.speed_box.setCurrentIndex(max(0, self.speed_box.findData(enc.encode_speed(self._settings()))))
        self.speed_box.currentIndexChanged.connect(lambda _i: self.win._speed_changed(self.speed_box.currentData()))
        lb.addWidget(self.speed_box)
        ll.addLayout(lb)
        ub = QHBoxLayout()
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("Danger")
        self.stop_btn.setIcon(theme.stop_icon())
        self.stop_btn.setIconSize(QSize(15, 15))
        self.stop_btn.setMinimumHeight(34)
        self.stop_btn.setToolTip("Stop the queue: the encode and the upload running now are cancelled")
        self.stop_btn.clicked.connect(lambda: self.win.stop_all())
        self.pause_btn = theme.PauseButton("the queue")
        self.pause_btn.toggled_pause.connect(lambda on: self.win.pause_all(on))
        self.pause_btn.setEnabled(False)
        self.upload_btn = QPushButton("Start")
        self.upload_btn.setObjectName("GoSoft")
        theme.go_icons(self.upload_btn, theme.play_icon, soft=True)
        self.upload_btn.setIconSize(QSize(16, 16))
        self.upload_btn.setMinimumHeight(34)
        self.upload_btn.setToolTip("Encode and upload the selected movie (an encoded one is just uploaded).\n"
                                   "The queue line moves under it.")
        self.upload_btn.clicked.connect(lambda: self.win.start_selected())
        self.upload_new_btn = QPushButton("Run Queue")
        self.upload_new_btn.setObjectName("Go")
        theme.go_icons(self.upload_new_btn, theme.queue_icon, soft=False)
        self.upload_new_btn.setIconSize(QSize(18, 18))
        self.upload_new_btn.setMinimumHeight(34)
        self.upload_new_btn.setToolTip("Encode every movie above the queue line from the top, uploading each one as "
                                       "soon as it's encoded\n(encoded movies that aren't on the server yet are "
                                       "uploaded too). The queue line moves to the bottom.")
        self.upload_new_btn.clicked.connect(lambda: self.win.run_queue())
        ub.setSpacing(lb.spacing())
        # Stop and Pause share the Trash Cache button's width, so Pause ends flush under its right edge
        half_l = (self.trash_btn.width() - ub.spacing()) // 2
        self.stop_btn.setFixedWidth(half_l)
        self.pause_btn.setFixedWidth(self.trash_btn.width() - ub.spacing() - half_l)
        ub.addWidget(self.stop_btn)
        ub.addWidget(self.pause_btn)
        ub.addWidget(self.upload_btn)
        ub.addWidget(self.upload_new_btn, 1)               # takes what's left
        self.upload_btn.setMinimumWidth(self.upload_btn.sizeHint().width() + 56)   # wider: easy to hit
        ll.addLayout(ub)
        split.addWidget(left)

        # ---------------------------------------------------------- server
        right = QFrame()
        right.setObjectName("Panel")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 12, 12, 12)
        rl.setSpacing(8)
        rh = QHBoxLayout()
        rh.addWidget(_label("On the server", "H2"))
        self.server_count = _label("", "Badge")
        self.server_count.hide()
        rh.addWidget(self.server_count)
        rh.addStretch(1)
        self.srv_del_sel_btn = QPushButton("Delete selection")   # only while several cards are selected
        self.srv_del_sel_btn.setObjectName("DeleteSel")
        self.srv_del_sel_btn.setToolTip("Remove the selected movies from the server (only the files the app "
                                        "uploaded; you confirm first)")
        self.srv_del_sel_btn.clicked.connect(lambda: self.remove_from_server())
        self.srv_del_sel_btn.hide()
        rh.addWidget(self.srv_del_sel_btn)
        self.check_spin = Spinner(14)
        rh.addWidget(self.check_spin)
        self.checked_lbl = _label("Not checked yet", "Faint")
        rh.addWidget(self.checked_lbl)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self._refresh_clicked)
        rh.addWidget(self.refresh_btn)
        rl.addLayout(rh)
        fb = QFrame()
        fb.setObjectName("SubCard")
        # one compact row: ↑  zone : /path  ............  [login] [Browse…]
        fl = QHBoxLayout(fb)
        fl.setContentsMargins(10, 5, 5, 5)
        # tall enough for a path that wraps onto a second line, so the row never changes height
        fb.setMinimumHeight(2 * fb.fontMetrics().lineSpacing() + 10 + 6)
        fl.setSpacing(8)
        self.up_btn = QPushButton()               # to the parent folder (double-click a folder card to open it)
        self.up_btn.setObjectName("IconBtn")
        self.up_btn.setIcon(theme.up_icon(theme.MUTED, 16))
        self.up_btn.setIconSize(QSize(16, 16))
        self.up_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.up_btn.clicked.connect(self.server_up)
        fl.addWidget(self.up_btn)
        self.folder_lbl = QLabel()
        self.folder_lbl.setObjectName("ServerFolder")   # darker grey, as the log below
        self.folder_lbl.setWordWrap(True)           # always show the whole path
        self.folder_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fl.addWidget(self.folder_lbl, 1)
        self.profile_combo = QComboBox()
        self.profile_combo.setToolTip("Switch between saved Bunny.net logins (Settings → Bunny.net → Saved logins)")
        self.profile_combo.setMinimumWidth(150)
        self.profile_combo.activated.connect(self._profile_picked)
        fl.addWidget(self.profile_combo)
        self.new_folder_btn = QPushButton("New folder…")
        self.new_folder_btn.setToolTip("Make a new, empty folder here. Folders made this way can be deleted "
                                       "again (with everything in them); other folders are locked.")
        self.new_folder_btn.clicked.connect(lambda: self.new_server_folder())
        fl.addWidget(self.new_folder_btn)
        self.browse_btn = QPushButton("Browse…")
        self.browse_btn.setToolTip("Browse the storage zone and choose the folder that holds your movies")
        self.browse_btn.clicked.connect(self.browse_server)
        fl.addWidget(self.browse_btn)
        rl.addWidget(fb)
        self.server_stack = QStackedWidget()
        self.server_empty = _empty_state("Server not checked",
                                         "Press Refresh to list the movies on your Bunny.net storage zone. "
                                         "The list also refreshes after every upload.")
        self.server_stack.addWidget(self.server_empty)
        self.server_list = QListWidget()
        self.server_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.server_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.server_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.server_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        # Server cards can't be dragged, so they don't need room for the drop line between them:
        # tighter gaps, with the padding and scroll bar margins adjusted so every edge stays at 8 px
        theme.install_card_list(self.server_list, spacing=6)
        self.server_list.setStyleSheet(
            "QListWidget#CardList { padding: 8px 5px 8px 5px; }"
            "QListWidget#CardList QScrollBar:vertical { width: 14px; margin: 0 3px 0 5px; }")
        self.server_list.itemSelectionChanged.connect(self._update_buttons)
        self.server_list.itemDoubleClicked.connect(self._server_double_clicked)
        self.server_stack.addWidget(self.server_list)
        scanning = QWidget()                        # page 2: listing, nothing to show yet
        sl = QVBoxLayout(scanning)
        sl.addStretch(1)
        self.big_spin = Spinner(64)
        sl.addWidget(self.big_spin, 0, Qt.AlignmentFlag.AlignHCenter)
        sl.addSpacing(14)
        lbl = _label("Scanning the server…", "Muted")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sl.addWidget(lbl)
        sl.addStretch(1)
        self.server_stack.addWidget(scanning)
        rl.addWidget(self.server_stack, 1)
        # Delete removes the selected server movies (as their trash cans do); a card's copy icon
        # copies its JSON link and double-clicking it opens the manifest
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.local_list, activated=self.delete_selected,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.server_list,
                  activated=lambda: self.remove_from_server(),
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

        # ---------------------------------------------------------- activity log (kept, not shown: the
        # server list takes the whole panel; the window's app log and each movie's log still keep the lines)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setFixedHeight(88)
        self.log_view.setObjectName("Log")
        self.log_view.setProperty("dim", True)      # darker grey text, as the server folder above
        self.log_view.setPlaceholderText("Upload activity appears here")
        f = self.log_view.font()
        f.setFamily("Consolas")
        self.log_view.setFont(f)
        self.log_view.hide()
        split.addWidget(right)
        split.setSizes([720, 560])                 # the queue a little wider: room for its buttons

        self.reload_local()
        self.reload_profiles()
        self.update_folder_label()

    # ------------------------------------------------------------------ helpers
    def log(self, msg: str):
        from .vault import redact, settings_secrets
        msg = redact(msg, settings_secrets(self._settings()))
        ts = datetime.now().strftime("%H:%M:%S")
        for line in msg.splitlines() or [""]:
            self.log_view.appendPlainText(f"[{ts}] {line}")

    def _settings(self) -> dict:
        return self.win.settings

    def _open_output(self):
        out = Path(self._settings().get("output_dir") or ".")
        out.mkdir(parents=True, exist_ok=True)
        _open_folder(out)

    def _row_pkg(self, item: QListWidgetItem) -> lib.Package | None:
        w = self.local_list.itemWidget(item) if item is not None else None
        return getattr(w, "pkg", None)

    def _selected_packages(self) -> list[lib.Package]:
        items = sorted(self.local_list.selectedItems(), key=self.local_list.row)
        return [p for p in (self._row_pkg(i) for i in items) if p is not None]

    def _selected_server(self) -> lib.ServerEntry | None:
        items = self.server_list.selectedItems()
        return self.server_list.itemWidget(items[0]).entry if items else None

    def _selected_server_all(self) -> list[lib.ServerEntry]:
        return [self.server_list.itemWidget(i).entry for i in self.server_list.selectedItems()]

    def _server_state(self) -> ServerState | None:
        if self.server is None:
            return None
        st = ServerState(self.server_base, self.server)
        st.remotes |= self._just_uploaded            # (until the listing after the upload sees them)
        st.names |= {r.rsplit("/", 1)[-1] for r in self._just_uploaded}
        return st

    def _server_names(self) -> set[str] | None:
        return {e.folder for e in self.server} if self.server is not None else None

    def _uploading(self) -> bool:
        return self._up_active or self._upload_thread is not None

    def _update_buttons(self):
        self.del_sel_btn.setVisible(len(self.local_list.selectedItems()) > 1)
        self.srv_del_sel_btn.setVisible(len(self._selected_server_all()) > 1 and not self._listing
                                        and not getattr(self, "_deleting", None))
        busy = self._uploading()
        if PackageRow.queue_busy != busy:          # cards' circling arrows follow the queue
            PackageRow.queue_busy = busy
            self._refresh_rows()
        if hasattr(self.win, "update_run_buttons"):  # Start / Run Queue / Stop / Pause: encodes and uploads
            self.win.update_run_buttons()
        self.refresh_btn.setEnabled(not self._listing)
        self.browse_btn.setEnabled(self._configured())
        self.new_folder_btn.setEnabled(self._configured())
        self._update_up_btn()

    # ------------------------------------------------------------------ local packages
    def reload_local(self, at: dict | None = None):
        """Read the output folder again and bring the package cards up to date, in place: queue cards
        (movies still to encode, see MainWindow) share this list and are left alone. New packages come
        in at the top, or at the row given in ``at`` ({package folder: row}: a movie just encoded takes
        its queue card's place)."""
        # The output folder's packages, and the Trash folder's (finished: uploaded and verified). The Trash
        # ones come first, so a newer package of the same name in the output folder wins name lookups.
        self.packages = lib.scan(self.trash_dir()) + lib.scan(self._settings().get("output_dir", ""))
        lst = self.local_list
        state = self._server_state()
        by_name = {p.name: p for p in self.packages if not self.is_trashed(p)}
        for r in range(lst.count() - 1, -1, -1):          # cards of packages that are gone
            key = lst.item(r).data(Qt.ItemDataRole.UserRole)
            if isinstance(key, str) and key != theme.LINE_KEY and key not in by_name:
                self._rows.pop(key, None)
                lst.takeItem(r)
        at = {str(Path(k).resolve()).lower(): v for k, v in (at or {}).items()}
        for p in self.packages:
            if self.is_trashed(p):
                continue
            entry = self._rows.get(p.name)
            if entry is not None:
                entry[1].pkg = p
                entry[1].refresh(state)
                continue
            row = PackageRow(p)
            row.refresh(state)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, p.name)
            item.setSizeHint(QSize(100, _Row.HEIGHT))
            pos = at.get(str(Path(p.folder).resolve()).lower(), 0)
            lst.insertItem(max(0, min(pos, lst.count())), item)
            lst.setItemWidget(item, row)
            self._rows[p.name] = (item, row)
        self._ensure_line()
        lst._sync_cards()
        self._sync_local_order()
        self.update_counts()
        self.count_changed.emit(sum(1 for p in self.packages if not p.upload))
        self._update_buttons()

    def _queue_jobs(self) -> list:
        return list(getattr(self.win, "jobs", []))

    def update_counts(self):
        """The badge over the list, the empty state, and the queue line hidden while there's nothing."""
        jobs = self._queue_jobs()
        shown = [p for p in self.packages if not self.is_trashed(p)]
        n = len(shown)
        total = sum(p.size_bytes() for p in shown)
        self.trash_btn.set_count(len(self.trash_packages()), self._auto_clear_at())
        parts = ([f"{len(jobs)} to encode"] if jobs else []) + \
                ([f"{n} encoded · {_size(total)}"] if n else [])
        self.local_count.setText(" · ".join(parts))
        self.local_count.setVisible(bool(parts))
        any_cards = bool(jobs or n)
        self.local_stack.setCurrentIndex(1 if any_cards else 0)
        if self._line_item is not None:
            # Nothing queued: hide the queue line (and reset it) rather than removing its row. Taking the
            # list's last row out crashed PySide6 (removing the last movie closed the app).
            row = self.local_list.row(self._line_item)
            if not any_cards and not self.local_list.isRowHidden(row):
                self.local_list.setRowHidden(row, True)
                self._set_line_state("idle")
            elif any_cards and self.local_list.isRowHidden(row):
                self.local_list.setRowHidden(row, False)

    # ------------------------------------------------------------------ trash cache
    # Encoded movies stay in the output folder until they're uploaded and the server listing has verified
    # them; then they're moved into its Trash folder (the Trash Cache), out of the list. Clearing the
    # Trash Cache deletes them from this PC; the server is never touched.
    def trash_dir(self) -> Path:
        return Path(self._settings().get("output_dir") or ".") / "Trash"

    def is_trashed(self, p: lib.Package) -> bool:
        try:
            return Path(p.folder).parent.resolve() == self.trash_dir().resolve()
        except OSError:
            return False

    def trash_packages(self) -> list:
        return [p for p in self.packages if self.is_trashed(p)]

    def open_trash_folder(self):
        d = self.trash_dir()
        d.mkdir(parents=True, exist_ok=True)
        _open_folder(d)

    def _verify_finished(self):
        """After a server listing: movies just uploaded whose server copy is there and complete are
        verified, and go to the Trash Cache. (One with a problem stays, its card says what.)"""
        if not self._finished or self.server is None:
            return
        live = {e.remote: e for e in self.server}
        by_name = {p.name: p for p in self.packages if not self.is_trashed(p)}
        for name in list(self._finished):
            p = by_name.get(name)
            remote = ((p.upload or {}).get("remote_folder") if p else "") or ""
            if p is None:
                self._finished.discard(name)
            elif remote in live:
                self._finished.discard(name)
                if not server_issue(live[remote]):
                    self.finish_to_trash(name)
                else:
                    self._run_done(name, False)

    def _run_done(self, name: str, on: bool):
        entry = self._rows.get(name)
        if entry is not None:
            entry[1].run_done = on
            entry[1].refresh(self._server_state())

    def _check_uploaded(self, name: str, remote: str):
        """Just uploaded: look at its server folder straight away (one small listing, not the whole
        server), so a good upload goes to the Trash Cache the moment it's done."""
        settings, local = dict(self._settings()), list(self.packages)

        def work():
            try:
                e = lib.check_folder(settings, remote, local)
            except Exception:
                e = None                         # the server listing decides instead
            self.sig.upload_checked.emit(name, e)
        threading.Thread(target=work, daemon=True, name="upload-check").start()

    def _on_upload_checked(self, name: str, e):
        if name not in self._finished or e is None:
            return
        if not server_issue(e):
            self._finished.discard(name)
            self.finish_to_trash(name)

    def finish_to_trash(self, name: str):
        """A movie finished the queue (encoded and uploaded): its card pulses green for a second, then
        slides down and fades out into the Trash Cache, whose button pulses."""
        entry = self._rows.get(name)
        if entry is None:
            self._into_trash(name)
            return
        theme.pulse(entry[1], theme.PILLS["copy"][1], times=2, ms=500)
        QTimer.singleShot(1000, lambda: self._slide_out(name))

    SLIDE_MS = 480
    SLIDE_PX = 46

    def _slide_out(self, name: str):
        from PySide6.QtCore import QEasingCurve, QVariantAnimation
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        entry = self._rows.get(name)
        if entry is None:
            self._into_trash(name)
            return
        row = entry[1]
        try:
            eff = QGraphicsOpacityEffect(row)
            row.setGraphicsEffect(eff)
            start = row.pos()
        except RuntimeError:
            self._into_trash(name)
            return
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(self.SLIDE_MS)
        anim.setEasingCurve(QEasingCurve.Type.InOutCubic)

        def step(v, row=row, eff=eff, start=start):
            try:
                row.move(start.x(), start.y() + int(self.SLIDE_PX * float(v)))
                eff.setOpacity(1.0 - float(v))
            except RuntimeError:
                anim.stop()

        anim.valueChanged.connect(step)
        anim.finished.connect(lambda: self._collapse(name))
        self._slides = getattr(self, "_slides", [])
        self._slides.append(anim)
        anim.finished.connect(lambda a=anim: a in self._slides and self._slides.remove(a))
        anim.start()

    def _collapse(self, name: str):
        """After the slide: the card's row closes up smoothly (the cards below glide up), then it goes."""
        from PySide6.QtCore import QEasingCurve, QVariantAnimation
        entry = self._rows.get(name)
        if entry is None:
            self._into_trash(name)
            return
        item = entry[0]
        try:
            entry[1].hide()
            h0 = item.sizeHint().height()
        except RuntimeError:
            self._into_trash(name)
            return
        anim = QVariantAnimation(self)
        anim.setStartValue(float(h0))
        anim.setEndValue(0.0)
        anim.setDuration(220)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def step(v, item=item):
            try:
                item.setSizeHint(QSize(100, int(float(v))))
            except RuntimeError:
                anim.stop()

        anim.valueChanged.connect(step)
        anim.finished.connect(lambda: self._into_trash(name))
        self._slides.append(anim)
        anim.finished.connect(lambda a=anim: a in self._slides and self._slides.remove(a))
        anim.start()

    def _into_trash(self, name: str):
        """Move the package's folder into the Trash folder (out of the list), and pulse the button."""
        import shutil
        p = next((x for x in self.packages if x.name == name and not self.is_trashed(x)), None)
        if p is None:
            return
        entry = self._rows.pop(name, None)
        if entry is not None:
            r = self.local_list.row(entry[0])
            if r >= 0:
                self.local_list.takeItem(r)
        d = self.trash_dir()
        try:
            d.mkdir(parents=True, exist_ok=True)
            dest, n = d / p.name, 2
            while dest.exists():                 # an older copy of the same movie is in there already
                dest, n = d / f"{p.name} ({n})", n + 1
            shutil.move(str(p.folder), str(dest))
            self.log(f"Finished: {p.display} moved to the Trash Cache ({dest})")
        except OSError as e:
            self.log(f"Couldn't move {p.folder} to the Trash folder: {e}")
        self.reload_local()
        self._render_server()
        at = self._auto_clear_at()
        if at and len(self.trash_packages()) > at:    # over the threshold: clear it (this PC only)
            self.log(f"The Trash Cache held more than {at} movies: clearing it automatically")
            freed = sum(f.stat().st_size for p in self.trash_packages()      # everything in their folders
                        for f in p.folder.rglob("*") if f.is_file())
            self.delete_trash()
            self.trash_btn.show_cleared(_size(freed))
        else:
            self.trash_btn.pulse(times=2, ms=500)

    def _auto_clear_at(self) -> int:
        try:
            return max(0, int(self._settings().get("trash_auto_clear", 3)))
        except (TypeError, ValueError):
            return 3

    def _trash_box(self, parent, title: str, html: str, buttons: list) -> str:
        """A warning about the Trash Cache with an Open Trash folder button (which doesn't close it).
        ``buttons``: (text, role) pairs; returns the text of the one clicked ("" if closed)."""
        while True:
            box = QMessageBox(QMessageBox.Icon.Warning, title, html, parent=parent)
            made = [box.addButton(t, r) for t, r in buttons]
            opener = box.addButton("Open Trash folder", QMessageBox.ButtonRole.ActionRole)
            box.setDefaultButton(made[-1])
            box.exec()
            hit = box.clickedButton()
            if hit is opener:
                self.open_trash_folder()
                continue
            return hit.text() if hit in made else ""

    def trash_summary(self) -> str:
        from html import escape
        pkgs = self.trash_packages()
        size = sum(p.size_bytes() for p in pkgs)
        n = len(pkgs)
        names = "<br>".join(f"• {escape(p.display)}" for p in pkgs[:12]) + ("<br>…" if n > 12 else "")
        return (f"<b>The Trash Cache holds {n} finished movie{'s' if n != 1 else ''}</b> ({_size(size)} on "
                f"this PC, in {escape(str(self.trash_dir()))}).<br><br>{names}")

    def clear_trash_cache(self):
        """The Trash Cache button: delete the finished movies' files from this PC (you confirm first).
        Their copies on the server are never touched."""
        if not self.trash_packages():
            return
        hit = self._trash_box(self, "Clear the Trash Cache", self.trash_summary() +
                              "<br><br>Clear it? Only the files on this PC are deleted. <b>Nothing is deleted "
                              "from the server</b>: these movies stay online, and can be downloaded again from "
                              "their server cards.",
                              [("Delete from this PC", QMessageBox.ButtonRole.DestructiveRole),
                               ("Cancel", QMessageBox.ButtonRole.RejectRole)])
        if hit == "Delete from this PC":
            self.delete_trash()

    def delete_trash(self):
        """Delete the Trash Cache's movies from this PC (no questions: the caller asked). The server
        copies are never touched."""
        for p in self.trash_packages():
            try:
                lib.delete_package(p)
                self.log(f"Deleted {p.folder} (Trash Cache; the server copy stays)")
            except OSError as e:
                self.log(f"Couldn't delete {p.folder}: {e}")
        self.reload_local()
        self._render_server()

    def _drop_here(self) -> QFrame:
        """The empty list: drop movies anywhere (or browse for them)."""
        empty = QFrame()
        empty.setStyleSheet(f"QFrame {{ border: 2px dashed {theme.BORDER_HI}; border-radius: {theme.RADIUS_CARD}px;"
                            f" background: {theme.PANEL_HI}; }} QLabel {{ border: none; }}")
        el = QVBoxLayout(empty)
        el.addStretch(1)
        for text, name in (("Drop movies anywhere", "H2"),
                           ("mkv · mp4 · m2ts · avi · mov · vob · or whole folders", "Muted")):
            lb = _label(text, name, wrap=True)
            lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            el.addWidget(lb)
        browse = QPushButton("Browse…")
        browse.clicked.connect(lambda: self.win.browse())
        bl = QHBoxLayout()
        bl.addStretch(1)
        bl.addWidget(browse)
        bl.addStretch(1)
        el.addSpacing(6)
        el.addLayout(bl)
        el.addStretch(2)
        return empty

    def _local_double_clicked(self, item: QListWidgetItem):
        p = self._row_pkg(item)
        if p is not None:
            _open_folder(p.folder)
        elif hasattr(self.win, "_open_item"):
            self.win._open_item(item)

    def _refresh_rows(self):
        state = self._server_state()
        for _item, row in self._rows.values():
            row.refresh(state)

    def _show_selected_folder(self):
        sel = self._selected_packages()
        if len(sel) == 1:
            _open_folder(sel[0].folder)

    def delete_selected(self):
        """Delete selection / the Delete key: queue cards are cleared from the list (no files touched),
        encoded movies are deleted from this PC (you confirm first)."""
        jobs = self.win._selected_jobs() if hasattr(self.win, "_selected_jobs") else []
        if jobs:
            self.win._remove(jobs)
        self.delete_packages(self._selected_packages())

    def delete_packages(self, sel: list):
        """Delete packages from this PC (the Delete… button, or a card's trash can)."""
        sel = [p for p in sel if not (self._rows.get(p.name) and self._rows[p.name][1].upload_progress is not None)]
        if not sel:
            return
        names = "\n".join(f"• {p.display}" for p in sel[:12]) + ("\n…" if len(sel) > 12 else "")
        if QMessageBox.question(
                self, "Delete packages",
                f"Delete {len(sel)} package folder{'s' if len(sel) > 1 else ''} from this PC?\n\n{names}\n\n"
                "This removes the encoded videos, subtitles and metadata. Files already on the server "
                "are not touched.") != QMessageBox.StandardButton.Yes:
            return
        for p in sel:
            try:
                lib.delete_package(p)
                self.log(f"Deleted {p.folder}")
            except OSError as e:
                self.log(f"Couldn't delete {p.folder}: {e}")
        self.reload_local()
        self._render_server()

    # ------------------------------------------------------------------ uploading
    # ------------------------------------------------------------------ upload queue + line
    def _ensure_line(self):
        """The one queue line (for encoding and uploading alike), at the bottom when first made."""
        if self._line_item is not None:
            return
        self._line_item = QListWidgetItem()
        self._line_item.setData(Qt.ItemDataRole.UserRole, theme.LINE_KEY)
        self._line_item.setSizeHint(QSize(100, theme.QueueLine.HEIGHT))
        self.local_list.addItem(self._line_item)
        self.line = theme.QueueLine("queue")
        self.line.set_state(self._line_state)
        self.local_list.setItemWidget(self._line_item, self.line)

    def _set_line_state(self, state: str):
        self._line_state = state
        if self._line_item is not None:
            self.line.set_state(state)

    def _on_local_reordered(self):
        moved_line = self.local_list.last_moved is self._line_item
        self._sync_local_order()
        if hasattr(self.win, "_sync_order"):
            self.win._sync_order()               # the queue cards' order (and where the line is)
        if moved_line and self._line_state == "done":   # the finished (green) line moved: neutral again
            self._set_line_state("idle")
        self._update_buttons()                  # Run Queue counts what's above the line

    def _sync_local_order(self):
        """The list is the order (queue cards, packages and the queue line)."""
        self._order = self._list_keys()

    def _list_keys(self) -> list:
        lst = self.local_list
        return [lst.item(r).data(Qt.ItemDataRole.UserRole) for r in range(lst.count())]

    def place_line_under(self, item: QListWidgetItem | None):
        """Put the queue line under this card (or at the bottom)."""
        self._ensure_line()
        lst = self.local_list
        src = lst.row(self._line_item)
        dest = lst.row(item) + 1 if item is not None and lst.row(item) >= 0 else lst.count()
        lst.move_row(src, dest)
        self._sync_local_order()
        if hasattr(self.win, "_sync_order"):
            self.win._sync_order()

    def _place_line(self, after: str | None):
        """Put the queue line under the package ``after`` (or at the bottom)."""
        entry = self._rows.get(after) if after else None
        self.place_line_under(entry[0] if entry else None)

    def _upload_range(self) -> list[str]:
        """Package names the running queue may still take: from the card it continues from (a package,
        or the queue card of a movie still being encoded) down to the queue line (or a fixed list
        given by an older caller)."""
        if self._up_explicit is not None:
            return list(self._up_explicit)
        keys = self._list_keys()
        stop = keys.index(theme.LINE_KEY) if theme.LINE_KEY in keys else len(keys)
        start = keys.index(self._up_anchor) if self._up_anchor in keys[:stop] else 0
        return [k for k in keys[start:stop] if isinstance(k, str) and k in self._rows]

    def _eligible(self, p: lib.Package) -> bool:
        if p.data.get("local_files_removed") or p.missing_files():
            return False
        return p.name == self._up_first or self._up_explicit is not None or not p.upload

    def upload_selected(self):
        """▶ Upload: the selected movie now; the queue line moves under it."""
        self.upload_one(self._row_pkg(self.local_list.currentItem()) or next(iter(self._selected_packages()), None))

    def upload_one(self, p: lib.Package | None):
        """Upload this movie now (▶ Start on an encoded movie, or a card's circling arrows); the line
        moves under it."""
        if p is None or self._uploading():
            return
        self._place_line(p.name)
        self._up_anchor, self._up_first, self._up_explicit = p.name, p.name, None
        self._start_uploads()

    def upload_new(self):
        """Every movie not uploaded yet, from the top; the line moves to the bottom."""
        if self._uploading():
            return
        self._place_line(None)
        self._up_anchor, self._up_first, self._up_explicit = None, None, None
        self._start_uploads()

    def begin_pipeline(self, anchor=None) -> bool:
        """Running the queue (MainWindow): upload what's above the line that isn't on the server yet, and
        each movie the running encode finishes, as soon as it's there. ``anchor``: the card the run
        starts at (a package name, or a queue card's key), None for the top. Without Bunny.net set up
        nothing is uploaded: encoded movies stay Ready."""
        if self._uploading():
            return True
        if not self._configured():
            self.log("Bunny.net isn't set up (Settings → Bunny.net): movies are encoded and stay Ready.")
            return False
        self._up_anchor, self._up_first, self._up_explicit = anchor, None, None
        return self._start_uploads(wait=True)

    def package_encoded(self, job_key, name: str):
        """A queue card became this package (its movie was just encoded): the run carries on from it,
        and uploads it now if nothing else is uploading."""
        self._pending_rekey(job_key, name)
        self._pending_update(name, stage="Queued")
        if self._up_anchor == job_key:
            self._up_anchor = name
            if self._up_first is None and self._up_explicit is None:
                self._up_first = name
        p = next((x for x in self.packages if x.name == name), None)
        if self._up_active and p is not None and self._eligible(p) and PackageRow.uploading_name != name:
            self._waiting.add(name)                 # its bar: the encode's part done, the upload's to come
            self._set_progress(name, 0.0)
        self.kick()

    def kick(self):
        """The encodes moved on: take the next upload if none is running (or finish the run)."""
        if self._up_active and self._upload_thread is None:
            self._upload_next()

    # -- encoding preset ----------------------------------------------------------------------------
    def reload_presets(self):
        """Fill the preset list from Settings → Encoding presets, on the active preset."""
        s = self._settings()
        names = [p.get("name", "") for p in s.get("presets", [])]
        box = self.preset_box
        box.blockSignals(True)
        box.clear()
        for n in names:
            box.addItem(n, n)
            box.setItemData(box.count() - 1, n, Qt.ItemDataRole.ToolTipRole)
        box.setCurrentIndex(max(0, box.findData(s.get("active_preset"))))
        box.blockSignals(False)
        box.setToolTip(f"Encoding preset: {box.currentText()}\nEvery movie waiting in the queue, and movies you add, "
                       "use this preset (its streams and bitrates, or Constant Quality). Edit presets in "
                       "Settings → Encoding presets. Movies already encoding or encoded keep theirs.")

    def _preset_picked(self, _i: int):
        name = self.preset_box.currentData()
        if name and hasattr(self.win, "use_preset"):
            self.win.use_preset(name)
        self.reload_presets()                       # (the tooltip names it)

    # -- placeholders: the server folder of a movie on its way ------------------------------------
    def pending_folder(self, key, folder: str, title: str, stage: str = "Encoding"):
        """Running the queue (uploads on): show ``folder`` on the server list as an empty folder,
        yellow with a throbber, until the upload puts the real one there."""
        if not self._up_active or not folder:
            return
        base = self._settings().get("bunny_base_path", "").strip("/")
        self._pending[key] = {"remote": "/".join(p for p in (base, folder) if p), "folder": folder,
                              "title": title, "stage": stage, "done": False}
        self._redraw_pending()

    def _pending_update(self, key, **kw):
        if key in self._pending:
            self._pending[key].update(kw)
            self._redraw_pending()

    def _pending_rekey(self, old, new):
        if old in self._pending:
            self._pending[new] = self._pending.pop(old)

    def pending_drop(self, key):
        if self._pending.pop(key, None) is not None:
            self._redraw_pending()

    def _redraw_pending(self):
        if self.server is not None and not self._listing:
            self._render_server()

    def _with_pending(self, entries: list) -> tuple[list, dict]:
        """The listing with the placeholders in their places (by title, as listed). A placeholder
        whose folder is listed now is done with (uploaded: dropped; still going: the real card shows
        it uploading)."""
        have = {e.remote for e in entries}
        for k in [k for k, v in self._pending.items() if v["done"] and v["remote"] in have]:
            del self._pending[k]
        out, pend = list(entries), {}
        for v in self._pending.values():
            parent = v["remote"].rsplit("/", 1)[0] if "/" in v["remote"] else ""
            if v["remote"] in have or parent != (self.server_base or "").strip("/"):
                continue
            have.add(v["remote"])
            e = lib.ServerEntry(folder=v["folder"], remote=v["remote"], local_title=v["title"])
            pend[id(e)] = (v["title"], v["stage"])
            out.append(e)
        if pend:
            out.sort(key=lambda e: e.title.lower())
        return out, pend

    def _encoding(self) -> bool:
        enc = getattr(self.win, "encoding", None)
        return bool(enc and enc())

    def _enqueue(self, pkgs: list[lib.Package]):
        """Upload exactly these packages, in this order (kept for scripts and older callers)."""
        if not pkgs or self._uploading():
            return
        self._up_anchor, self._up_first, self._up_explicit = None, None, [p.name for p in pkgs]
        self._start_uploads()

    def _start_uploads(self, wait: bool = False) -> bool:
        """Start the upload run. ``wait``: the queue is also encoding, so the run waits for each movie
        it encodes rather than ending when nothing is left to upload yet."""
        s = self._settings()
        if not all(s.get(k) for k in ("bunny_storage_zone", "bunny_storage_password", "bunny_cdn_hostname")):
            if hasattr(self.win, "remind_credentials"):
                self.win.remind_credentials("Bunny.net")        # the bubble by the status dot
            else:
                QMessageBox.warning(self, "Bunny.net", "Set the storage zone, password and CDN hostname in "
                                    "Settings → Bunny.net first.")
            return False
        by_name = {p.name: p for p in self.packages}
        todo = [by_name[n] for n in self._upload_range() if n in by_name and self._eligible(by_name[n])]
        if not todo and not (wait and self._encoding()):
            if not wait:
                self.log("Nothing to upload between here and the queue line.")
            return False
        self._up_active, self._up_stopped = True, False
        self._up_tried, self._up_opts = set(), {}
        self._cancel.clear()
        self._run = {"total": len(todo), "done": 0, "errors": 0}
        if todo:
            self.activity.emit(len(todo), 0.0)
            self.log(f"Uploading {len(todo)} package{'s' if len(todo) > 1 else ''}…")
        self._set_line_state("running")
        self._update_buttons()
        self._upload_next()
        return True

    def _upload_next(self):
        """Start the next package between the current one and the queue line (asked about
        duplicates when its turn comes), or finish."""
        if not self._up_active:
            return
        if self._cancel.is_set():
            self._finish_uploads()
            return
        by_name = {p.name: p for p in self.packages}
        s = dict(self._settings())
        for name in self._upload_range():
            p = by_name.get(name)
            if p is None or name in self._up_tried or not self._eligible(p):
                continue
            self._up_tried.add(name)
            part = p.data.get("upload_partial")
            if part and not p.upload:       # a retry: same folder and names, no "already on the server?"
                opts = {name: (bool(part.get("compress")), int(part.get("copy") or 0), bool(part.get("replacing")))}
            else:
                opts = self._resolve_upload_duplicates([p], s)
            if name not in opts:               # cancelled at the duplicate question
                self.pending_drop(name)
                self._run_step()
                continue
            if self._up_explicit is None:
                self._up_anchor = name
            if self._run["done"] + 1 > self._run["total"]:
                self._run["total"] = self._run["done"] + 1      # a card dragged into the queue
            self._upload_queue = [p]
            self._waiting.discard(p.name)
            PackageRow.upload_errors.pop(p.name, None)   # trying again
            PackageRow.uploading_name = p.name       # its card's trash can becomes an X (cancel)
            self._set_progress(p.name, 0.0)
            settings = dict(s)
            o = opts[name]
            self._pending.pop(name, None)
            self.pending_folder(name, self.upload_folder(p, bool(o[0]), int(o[1] or 0), s), p.display,
                                "Uploading")

            def work(p=p, o=o, settings=settings):
                try:
                    rec = lib.upload_package(p, settings, self.sig.log.emit,
                                             lambda v, n=p.name: self.sig.progress.emit(n, v), self._cancel, *o)
                    self.sig.uploaded.emit(p.name, rec)
                except ff.Cancelled:
                    self.sig.failed.emit(p.name, "Cancelled")
                except Exception as e:
                    self.sig.failed.emit(p.name, str(e))
                self.sig.uploads_finished.emit()

            self._upload_thread = threading.Thread(target=work, daemon=True, name="upload")
            self._upload_thread.start()
            self._update_buttons()
            return
        if self._encoding() and not self._cancel.is_set() and not self._up_stopped:
            self._update_buttons()               # the next one is still being encoded: wait for it
            return
        self._finish_uploads()

    def _finish_uploads(self):
        stopped = self._cancel.is_set() or self._up_stopped
        self._up_active = False
        for name in self._waiting:                  # never got their turn (stopped): Ready again
            self._set_progress(name, None)
        self._waiting.clear()
        for k in [k for k, v in self._pending.items() if not v["done"]]:
            del self._pending[k]                    # (uploaded ones go once their folder is listed)
        self._redraw_pending()
        self._up_explicit = None
        if self._run["total"]:
            self.activity_finished.emit(self._run["errors"], self._run["total"])
        self._run = {"total": 0, "done": 0, "errors": 0}
        # Reached the queue line: it turns green until the next start (stopped: grey again). While
        # movies are still being encoded the line stays as it is (MainWindow sets it when they're done).
        if not self._encoding():
            self._set_line_state("idle" if stopped else "done")
        self._update_buttons()
        self.log("Uploads stopped." if stopped else "Uploads finished.")

    @staticmethod
    def upload_folder(p: lib.Package, compress: bool, copy: int, s: dict) -> str:
        """The server folder name an upload of ``p`` with these name options would use."""
        names = lib.upload_names(p, compress, copy)
        if names is p.data.get("names"):
            return p.name
        return lib.fmt_names(s.get("folder_template") or "{slug}", names) or p.name

    def _resolve_upload_duplicates(self, pkgs: list[lib.Package], s: dict) -> dict:
        """Packages whose server folder already exists (or that another package in this batch uploads
        to): ask Cancel (leave it out) / Overwrite / Make a copy ("Title Year (2)").
        Returns {package name: (max_len, copy)} for the packages to upload."""
        from .naming_dialogs import CANCEL, COPY, ask_duplicate, next_copy
        server = self._server_names()
        if server is None:                      # not listed yet: one quick look at the folder names
            try:
                from .bunny import BunnyStorage
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                base = s.get("bunny_base_path", "").strip("/")
                server = {o["ObjectName"] for o in BunnyStorage(s).list_dir(base) if o.get("IsDirectory")}
            except Exception as e:
                self.log(f"Couldn't check the server for existing folders ({e}); uploading anyway.")
                server = set()
            finally:
                QApplication.restoreOverrideCursor()
        claimed: set[str] = set()
        out: dict = {}
        pref = s.get("duplicate_upload", "ask")           # Settings -> General (or an "Always" tick)
        auto = pref if pref in ("cancel", "overwrite", "copy") else None   # asked, then applied after 30 s
        remembered = None
        targets = {p.name: self.upload_folder(p, self._compress(p), 0, s) for p in pkgs}
        dups = [p for p in pkgs if targets[p.name] in server]
        for p in pkgs:
            comp, copy = self._compress(p), 0
            target = targets[p.name]
            if target in server or target in claimed:
                taken = server | claimed
                n = next_copy(taken, lambda k, p=p, comp=comp: self.upload_folder(p, comp, k, s))
                if remembered is None:
                    mine = p.upload and p.upload.get("remote_folder", "").rsplit("/", 1)[-1] == target
                    left = len(dups[dups.index(p) + 1:]) if p in dups else 0
                    choice, for_all, always = ask_duplicate(
                        self, f"{p.display} is already on the server",
                        (f"You uploaded it to <b>{target}</b> before. " if mine else
                         f"The folder <b>{target}</b> already exists in the server folder. ") +
                        "Overwrite replaces its files. Cancel leaves this movie out of the upload.",
                        lib.base_name(lib.upload_names(p, comp, n)), left, auto)
                    if for_all:
                        remembered = choice
                    if always:                   # "Always" ticked: from now on, without asking
                        from .config import save_settings
                        live = self._settings()
                        live["duplicate_upload"] = always
                        save_settings(live)
                        win = self.window()
                        if hasattr(win, "dup_pref_changed"):
                            win.dup_pref_changed("duplicate_upload", always)
                        remembered = always
                        self.log(f"Movies already on the server will be handled automatically: {always} "
                                 "(change it in Settings → General)")
                else:
                    choice = remembered
                if choice == CANCEL:
                    self.log(f"Skipped {p.display}: {target} is already on the server")
                    continue
                if choice == COPY:
                    copy, target = n, self.upload_folder(p, comp, n, s)
                    self.log(f"{p.display} will be uploaded as a copy: {target}")
            claimed.add(target)
            out[p.name] = (comp, copy, target in server)     # replacing a folder: clear its CDN cache after
        return out

    def _compress(self, p: lib.Package) -> bool:
        """Upload this package under compressed names? (Settings → General → Encrypt Filename.)"""
        return bool(self._settings().get("shrink_filename_upload", True))

    def pulse_unseen(self):
        """Back on the Library tab: pulse the cards uploaded while you were away (neutral)."""
        names, self._unseen = self._unseen, set()
        first = True
        for name in names:
            entry = self._rows.get(name)
            if entry is None:
                continue
            if first:
                self.local_list.scrollToItem(entry[0])
                first = False
            theme.pulse(entry[1], theme.NEUTRAL_PULSE)

    def cancel_current_upload(self):
        """A card's X: cancel the upload that's running and move on to the next in the queue
        (Stop ends the whole queue instead)."""
        if self._uploading():
            self._cancel.set()                # _up_stopped stays False, so the queue continues
            self.log(f"Cancelling the upload of {PackageRow.uploading_name}; moving on to the next…")

    def _pause_uploads(self, on: bool):
        if on:
            UPLOAD_PAUSE.pause()
            self.log("Uploading paused.")
        else:
            UPLOAD_PAUSE.resume()
            self.log("Uploading resumed.")
        name = PackageRow.uploading_name
        for d in (self._speed_hist, self._last_speed, self._speed_shown):
            d.pop(name, None)                  # the speed starts over (paused time isn't averaged in)
        if name in self._etas:
            self._etas[name].reset()           # time left too
        entry = self._rows.get(name) if name else None
        if on and entry and entry[1].upload_progress:
            self._on_progress(name, entry[1].upload_progress)   # shows 0.0 straight away

    def stop_uploads(self):
        self._up_stopped = True
        if self.pause_btn.paused:                      # stopping ends the pause too
            self.pause_btn.set_paused(False)
            UPLOAD_PAUSE.resume()
        if self._uploading():
            self._cancel.set()
            self.log("Stopping upload…")

    def _set_progress(self, name: str, p: float | None):
        if p is None:
            self._etas.pop(name, None)             # finished / failed / cancelled: time left starts over
        entry = self._rows.get(name)
        if entry:
            if p is not None:
                entry[1].bar.set_segments(package_segments(entry[1].pkg))
                entry[1].bar.set_split(ENCODE_SHARE)
            entry[1].upload_progress = p
            entry[1].refresh(self._server_state())

    def _speed(self, name: str, p: float) -> float | None:
        """Upload speed in bytes per second, from the progress of ``name`` (a fraction of its total
        size) over the last few seconds; None until there's enough to tell."""
        import time
        now = time.monotonic()
        hist = self._speed_hist.setdefault(name, [])
        if hist and p < hist[-1][1]:                # restarted
            hist.clear()
        hist.append((now, p))
        while len(hist) > 2 and now - hist[0][0] > self.SPEED_WINDOW:
            hist.pop(0)
        t0, p0 = hist[0]
        if now - t0 < 0.8:
            return self._last_speed.get(name)
        total = self._speed_total.get(name)
        if total is None:
            pkg = next((x for x in self.packages if x.name == name), None)
            total = self._speed_total[name] = sum(f.stat().st_size for f in pkg.files() if f.exists()) if pkg else 0
        speed = (p - p0) * total / (now - t0)
        self._last_speed[name] = speed
        return speed

    SPEED_WINDOW = 4.0               # seconds the upload speed is averaged over

    SPEED_HOLD = 2.5                 # seconds a shown speed stays before it may change

    def _speed_text(self, bps: float | None, name: str = "") -> str:
        """The speed, rounded coarsely (whole numbers from 10 up, halves below, tenths under 1) and
        changed at most every SPEED_HOLD seconds, so it reads steadily instead of flicking 3.1/3.2."""
        import time
        if bps is None or bps <= 0:
            return ""
        mb = self._settings().get("speed_in_megabytes", False)
        v = bps / 1e6 if mb else bps * 8 / 1e6
        if v >= 10:
            shown = f"{round(v):.0f}"
        elif v >= 1:
            shown = f"{round(v * 2) / 2:.1f}".replace(".0", "")
        else:
            shown = f"{v:.1f}"
        text = f"{shown} {'MB/s' if mb else 'Mbps'}"
        now = time.monotonic()
        held = self._speed_shown.get(name)
        if held and held[0] != text and now - held[1] < self.SPEED_HOLD:
            return held[0]
        if not held or held[0] != text:
            self._speed_shown[name] = (text, now)
        return text

    def _on_progress(self, name: str, p: float):
        entry = self._rows.get(name)
        if entry:
            row = entry[1]
            eta = self._etas.setdefault(name, Eta())
            if UPLOAD_PAUSE.paused:            # nothing is moving: 0, not the last speed
                speed = "0.0 " + ("MB/s" if self._settings().get("speed_in_megabytes", False) else "Mbps")
                left = ""
            else:
                speed = self._speed_text(self._speed(name, p), name)
                eta.feed(p)
                left = eta.text()
            row.upload_progress = p
            r = self._run
            if r["total"]:
                self.activity.emit(r["total"] - r["done"], (r["done"] + p) / r["total"])
            row.bar.set_progress(upload_bar(p))
            row.bar.show()
            row.spinner.start()
            step, frac = row.bar.segment_progress()
            text = f"{step} · {frac * 100:.0f}%" if step else f"Uploading {p * 100:.0f}%"
            row.set_state(text + (f" · {speed}" if speed else "") + (f" · {left}" if left else ""), "running")

    def _on_uploaded(self, name: str, rec: dict):
        self.log(f"✔ {name} is uploaded and linked: {rec.get('manifest_url')}")
        if rec.get("remote_folder"):
            self._just_uploaded.add(rec["remote_folder"])
        self._pending_update(name, done=True, stage="Uploaded")   # goes once the listing has its folder
        self._finished.add(name)                 # off to the Trash Cache once its server folder checks out
        self._run_done(name, True)               # the bar stays full until then
        if rec.get("remote_folder"):
            self._check_uploaded(name, rec["remote_folder"])
        if not self.isVisible():                    # finished while you were on another tab
            self._unseen.add(name)
        self._run_step()
        self._upload_queue = [p for p in self._upload_queue if p.name != name]
        self._set_progress(name, None)
        self.reload_local()
        self.refresh_server()             # check the server after every finished package (and verify it)

    def _on_failed(self, name: str, err: str):
        self.log(f"✘ {name}: {err}")
        self.pending_drop(name)
        self._run_step(error=err != "Cancelled")
        self._upload_queue = [p for p in self._upload_queue if p.name != name]
        if err != "Cancelled":
            PackageRow.upload_errors[name] = err      # the card keeps saying so (refreshes included)
        self._set_progress(name, None)

    def _run_step(self, error: bool = False):
        r = self._run
        r["done"] += 1
        r["errors"] += int(error)
        if r["total"]:
            self.activity.emit(max(0, r["total"] - r["done"]), min(1.0, r["done"] / r["total"]))

    def _on_uploads_finished(self):
        """One package's upload thread is done: on to the next one in the queue."""
        self._upload_thread = None
        PackageRow.uploading_name = None
        if not self._up_stopped:
            self._cancel.clear()              # a card's X cancelled just that upload: carry on
        for p in self._upload_queue:     # never started (stopped)
            self._set_progress(p.name, None)
        self._upload_queue = []
        self._upload_next()

    # ------------------------------------------------------------------ server
    def auto_refresh(self):
        """Opening the Library tab: list the server again (Settings → Bunny.net), unless it was
        checked a moment ago or a check is already running."""
        import time
        if self._listing or not self._configured() or time.monotonic() - getattr(self, "_auto_at", -99) < 10:
            return
        self._auto_at = time.monotonic()
        self.refresh_server()

    def _refresh_clicked(self):
        self._folder_counted_at.clear()  # Refresh counts the movies in folders again too
        self.refresh_server()

    def catalog(self) -> "lib.ServerCatalog":
        """The movies remembered for the current storage zone (loaded again when the zone changes)."""
        zone = self._settings().get("bunny_storage_zone") or ""
        if self._catalog is None or self._catalog.zone != zone:
            self._catalog = lib.ServerCatalog(zone)
        return self._catalog

    def _show_total(self):
        """The server header: every movie known in this storage zone, whichever folder is open."""
        n, size = self.catalog().total()
        zone = self._settings().get("bunny_storage_zone") or ""
        self.server_count.setText(f"{n} movie{'s' if n != 1 else ''} · {_size(size)}")
        self.server_count.setToolTip(f"Every movie seen in storage zone '{zone}', in all its folders "
                                     "(remembered between sessions; listings and Refresh keep it up to date)")
        self.server_count.setVisible(bool(zone) and (bool(n) or self.server is not None))

    FOLDER_COUNT_TTL = 600               # seconds a folder card's movie count is reused between listings

    def _count_folders(self):
        """Folder cards: count the movies in their subfolders in the background (one listing per
        subfolder, reused for 10 minutes; Refresh counts again)."""
        import time
        settings = dict(self._settings())
        for e in self.server or []:
            if not (e.is_folder and e.subdir_names) or e.remote in self._counting:
                continue
            at = self._folder_counted_at.get(e.remote)
            if at is not None and time.monotonic() - at < self.FOLDER_COUNT_TTL:
                continue
            self._counting.add(e.remote)

            def work(remote=e.remote, names=list(e.subdir_names)):
                try:
                    movies, complete = lib.count_movies(settings, remote, names)
                except Exception:
                    movies, complete = None, False
                self.sig.folder_counted.emit(remote, movies, complete)
            threading.Thread(target=work, daemon=True, name="folder-count").start()

    def _on_folder_counted(self, remote: str, movies, complete: bool):
        import time
        self._counting.discard(remote)
        if movies is None:
            return
        self._folder_counted_at[remote] = time.monotonic()
        cat = self.catalog()
        cat.seen_folder(remote, movies, complete)
        self._show_total()
        for i in range(self.server_list.count()):
            row = self.server_list.itemWidget(self.server_list.item(i))
            if isinstance(row, ServerRow) and row.is_folder and row.entry.remote == remote:
                row.set_movie_count(cat.movies_in(remote))

    def refresh_server(self):
        if self._listing:
            self._relist = True          # an upload finished mid-listing: list again afterwards
            return
        s = self._settings()
        if not all(s.get(k) for k in ("bunny_storage_zone", "bunny_storage_password", "bunny_cdn_hostname")):
            self.server_empty.title.setText("Server not set up")
            self.server_empty.desc.setText("Bunny.net isn't set up yet. Add your storage zone, password and "
                                           "CDN hostname in Settings → Bunny.net.")
            self.server_stack.setCurrentIndex(0)
            return
        self._listing = True
        self._listing_base = s.get("bunny_base_path", "").strip("/")
        self.check_spin.start()
        if self.server is None or not self.server_list.count():     # nothing to show yet: a big throbber
            self.server_stack.setCurrentIndex(2)
            self.big_spin.start()
        self.checked_lbl.setText("Checking…")
        self._update_buttons()
        settings = dict(s)
        local = list(self.packages)

        def work():
            try:
                self.sig.server_listed.emit(lib.list_server(settings, local), None)
            except Exception as e:
                self.sig.server_listed.emit(None, str(e))
        threading.Thread(target=work, daemon=True, name="server-list").start()

    def _on_server_listed(self, entries, err):
        self._listing = False
        self.check_spin.stop()
        self.big_spin.stop()
        if self.server_stack.currentIndex() == 2:
            self.server_stack.setCurrentIndex(0)
        if err:
            self.checked_lbl.setText("Check failed")
            self.log(f"Server check failed: {err}")
            if self.server is None:
                self.server_empty.title.setText("Server not reached")
                self.server_empty.desc.setText(f"Couldn't reach the server:\n{err}")
        else:
            self.server = entries
            self.server_base = self._listing_base
            self.catalog().seen_listing(self._listing_base, entries)
            self._just_uploaded -= {e.remote for e in entries}   # the listing sees them now
            self.server_checked_at = datetime.now()
            self.checked_lbl.setText(f"Checked {self.server_checked_at:%H:%M:%S}")
            self._render_server()
            self._refresh_rows()
            self._verify_finished()
            self._count_folders()
        self._update_buttons()
        if self._relist:
            self._relist = False
            self.refresh_server()

    def _render_server(self):
        if self.server is None:
            return
        local = {p.name for p in self.packages} | {   # also folders uploaded under shortened / copy names
            p.upload["remote_folder"].rsplit("/", 1)[-1] for p in self.packages
            if p.upload and p.upload.get("remote_folder")}
        with_os = {n for p in self.packages if package_has_opensubs(p)       # (their server folders too)
                   for n in (p.name, ((p.upload or {}).get("remote_folder") or "").rsplit("/", 1)[-1]) if n}
        sel = self._selected_server()
        keep = self.server_list.verticalScrollBar().value()
        self.server_list.clear()
        uploaded = {p.upload["remote_folder"].rsplit("/", 1)[-1]: p for p in self.packages
                    if p.upload and p.upload.get("remote_folder")}
        back_to, self._came_from = getattr(self, "_came_from", None), None   # went up: show where from
        back_item = None
        entries, pend = self._with_pending(self.server)
        for e in entries:
            item = QListWidgetItem()
            item.setSizeHint(QSize(100, _Row.HEIGHT))
            self.server_list.addItem(item)
            row = ServerRow(e, e.folder in local, e.folder in with_os)
            if row.is_folder and self.catalog().movies_in(e.remote):    # remembered from earlier
                row.set_movie_count(self.catalog().movies_in(e.remote))
            row.copy_mark.setVisible(lib.server_is_copy(e, uploaded.get(e.folder)))
            if id(e) in pend:
                row.set_pending(*pend[id(e)])
            self.server_list.setItemWidget(item, row)
            if sel and sel.folder == e.folder:
                item.setSelected(True)
            if back_to and e.folder == back_to:
                back_item = item
        self.server_list._sync_cards()
        self._mark_deleting()                       # still being removed: keep them red
        self._mark_renaming()                       # still being renamed: keep them yellow
        self._mark_making_json()
        self._mark_downloading()
        self._mark_uploading()
        self.server_list.verticalScrollBar().setValue(keep)
        if back_item is not None:
            back_item.setSelected(True)
            self.server_list.scrollToItem(back_item)
        n = len(entries)
        self._show_total()
        if not n:
            self.server_empty.title.setText("Empty folder")
            self.server_empty.desc.setText(
                "This folder is empty." + (" The ↑ button goes back up." if self.server_base else "") +
                " Movies you upload are put here.")
        self.server_stack.setCurrentIndex(1 if n else 0)

    # ------------------------------------------------------------------ folder, presets, browser
    def _configured(self) -> bool:
        s = self._settings()
        return all(s.get(k) for k in ("bunny_storage_zone", "bunny_storage_password", "bunny_cdn_hostname"))

    def update_folder_label(self):
        s = self._settings()
        zone = s.get("bunny_storage_zone") or "not connected"
        base = s.get("bunny_base_path", "").strip("/")
        self.folder_lbl.setText(
            f"<b>{escape(zone)}</b><span style='color:{theme.FAINT}'> : </span>/{escape(base)}")
        self.folder_lbl.setToolTip(f"Storage zone '{zone}', folder /{base}\n"
                                   "Movies are uploaded into this folder and listed from it.")
        self.browse_btn.setEnabled(self._configured())
        self.new_folder_btn.setEnabled(self._configured())
        self._update_up_btn()

    def _update_up_btn(self):
        base = self._settings().get("bunny_base_path", "").strip("/")
        up = base.rsplit("/", 1)[0] if "/" in base else ""
        self.up_btn.setEnabled(self._configured() and bool(base) and not self._uploading())
        self.up_btn.setToolTip("Wait for the uploads to finish to change folders" if base and self._uploading()
                               else f"Up to /{up}" if base else "Already at the top of the storage zone")

    def _server_double_clicked(self, item: QListWidgetItem):
        row = self.server_list.itemWidget(item)
        if isinstance(row, ServerRow) and row.pending:
            return
        if isinstance(row, ServerRow) and row.is_folder:
            self.open_server_folder("/".join(p for p in (self.server_base, row.entry.folder) if p))
        else:
            self._open_manifest()

    def server_up(self):
        base = self._settings().get("bunny_base_path", "").strip("/")
        if base:
            self._came_from = base.rsplit("/", 1)[-1]
            self.open_server_folder(base.rsplit("/", 1)[0] if "/" in base else "")

    def open_server_folder(self, path: str):
        """List another server folder (double-clicking a folder card, the ↑ button): it becomes the
        server folder, as choosing it with Browse… does, so uploads go there too."""
        path = path.strip("/")
        if self._uploading():
            QMessageBox.information(self, "Bunny.net", "Wait for the current upload to finish first.")
            return
        if path == self._settings().get("bunny_base_path", "").strip("/"):
            return
        self.win.settings["bunny_base_path"] = path
        save_settings(self.win.settings)
        self.log(f"Server folder is now /{path}")
        self._folder_changed()

    def reload_profiles(self):
        names = profiles.list_profiles("bunny")
        current = profiles.matching("bunny", self._settings())
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        if not current:
            self.profile_combo.addItem("Current login", None)
        for n in names:
            self.profile_combo.addItem(n, n)
        self.profile_combo.setCurrentIndex(max(0, self.profile_combo.findData(current)) if current else 0)
        self.profile_combo.blockSignals(False)
        self.profile_combo.setVisible(bool(names))

    def _profile_picked(self, _i):
        name = self.profile_combo.currentData()
        if not name or self._uploading():
            self.reload_profiles()
            return
        try:
            self.win.settings.update(profiles.load("bunny", name))
        except (profiles.ProfileError, OSError, ValueError) as e:
            QMessageBox.warning(self, "Bunny.net", str(e))
            return
        save_settings(self.win.settings)
        self.log(f"Switched to Bunny.net login '{name}'")
        self.win.settings_changed()
        self._folder_changed()

    def _folder_changed(self):
        """The storage zone or base folder changed: forget the old listing and list again."""
        self._just_uploaded.clear()
        self.update_folder_label()
        self.reload_profiles()
        self.server = None
        self.server_list.clear()
        self._show_total()
        self.server_stack.setCurrentIndex(0)
        self._refresh_rows()
        if self._listing:
            self._relist = True
        else:
            self.refresh_server()

    def browse_server(self):
        if not self._configured():
            return
        dlg = ServerBrowser(self, dict(self._settings()))
        if dlg.exec() and dlg.chosen is not None:
            if self._uploading():
                QMessageBox.information(self, "Bunny.net", "Wait for the current upload to finish first.")
                return
            self.win.settings["bunny_base_path"] = dlg.chosen
            save_settings(self.win.settings)
            self.log(f"Server folder is now /{dlg.chosen}")
            self._folder_changed()

    # ------------------------------------------------------------------ renaming (double-click a title)
    def rename_package(self, pkg: lib.Package, title: str):
        """A package card's title was renamed: its metadata title changes (and with it the next
        manifest it uploads); the files on this PC keep their names."""
        if pkg.name == PackageRow.uploading_name and self._uploading():
            return
        pkg.data.setdefault("metadata", {})["title"] = title
        pkg.save()
        self.log(f"Renamed {pkg.name} to \"{title}\"" + (
            ". It's on the server too: rename its server card to change the live manifest, or upload it "
            "again." if pkg.upload else ""))
        self.reload_local()

    def rename_server_movie(self, entry, title: str):
        """A server card's title was renamed: rewrite its manifest under a new numbered file name (so
        Bunny's cache never serves the old one at that address) and remove the old one."""
        from html import escape
        settings = dict(self._settings())
        old = entry.manifest_url.rsplit("/", 1)[-1]
        taken = {str(f.get("ObjectName", "")) for f in entry.files}
        from urllib.parse import unquote
        new_name = lib.next_manifest_name(unquote(old), taken)
        box = QMessageBox(QMessageBox.Icon.Question, "Rename on the server",
                          f"<b>Rename to \"{escape(title)}\" on the server?</b><br><br>"
                          f"The manifest is rewritten with the new title as <b>{escape(new_name)}</b>, and the "
                          f"old <b>{escape(unquote(old))}</b> is removed. Videos and subtitles stay as they are."
                          f"<br><br><span style='color:{theme.PILLS['warn'][0]}'>⚠ The JSON link changes: "
                          f"players using the old link need the new one (the copy button gives it).</span>",
                          parent=self)
        box.setTextFormat(Qt.TextFormat.RichText)
        go = box.addButton("Rename", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not go:
            self.refresh_server()           # puts the old title back on the card
            return
        self.log(f"Renaming /{entry.remote} to \"{title}\"…")
        yr = entry.year or (re.search(r"\((\d{4})\)\s*$", entry.title or "") or [None, None])[1]
        shown = f"{title} ({yr})" if yr else title     # (read before the work changes the entry)
        self._renaming = {**getattr(self, "_renaming", {}), entry.remote: shown}
        self._mark_renaming()                       # yellow with a throbber until it's done
        local = list(self.packages)

        def work():
            try:
                url = lib.rename_on_server(entry, title, settings, local, log=self.sig.log.emit)
                self.sig.renamed.emit(entry.remote, url, "")
            except Exception as e:
                self.sig.renamed.emit(entry.remote, "", str(e))
        threading.Thread(target=work, daemon=True, name="server-rename").start()

    def make_server_json(self, entry):
        """A server card's "No JSON!": ask for the title and year, then write a manifest for the
        videos and subtitles in that folder (linked through this pull zone) and upload it there."""
        if entry.remote in getattr(self, "_making_json", {}):
            return
        settings = dict(self._settings())
        title, year = lib.guess_title(entry)
        dlg = MakeJsonDialog(self, entry, title, year)
        if not dlg.exec():
            return
        title, year = dlg.values()
        self.log(f"Writing a manifest for /{entry.remote} (\"{title}\"" + (f", {year}" if year else "") + ")…")
        self._making_json = {**getattr(self, "_making_json", {}), entry.remote: title}
        self._mark_making_json()
        ffprobe = ff.find_tool("ffprobe", settings.get("ffprobe_path", "")) or None

        def work():
            meta = {}
            if settings.get("omdb_api_key", "").strip():       # fill in the details when OMDb knows it
                try:
                    from .analysis import lookup_metadata
                    found, _err = lookup_metadata(settings, title, year)
                    if found and found.get("source") != "filename":
                        meta = {k: v for k, v in found.items() if k not in ("title", "year", "source")}
                except Exception:
                    pass
            try:
                url = lib.create_server_manifest(entry, settings, title, year, meta, ffprobe, log=self.sig.log.emit)
                self.sig.made_json.emit(entry.remote, url, "")
            except Exception as e:
                self.sig.made_json.emit(entry.remote, "", str(e))
        threading.Thread(target=work, daemon=True, name="server-json").start()

    def _mark_making_json(self):
        for i in range(self.server_list.count()):
            row = self.server_list.itemWidget(self.server_list.item(i))
            if isinstance(row, ServerRow) and row.entry.remote in getattr(self, "_making_json", {}):
                row.set_making_json()

    def _on_made_json(self, remote: str, url: str, error: str):
        getattr(self, "_making_json", {}).pop(remote, None)
        if error:
            self.log(f"✘ Couldn't write a manifest for /{remote}: {error}")
            QMessageBox.warning(self, "Create JSON", f"The manifest couldn't be created.\n\n{error}")
        else:
            self.log(f"✔ Manifest created for /{remote}. JSON link: {url}")
        self.refresh_server()

    def _on_server_renamed(self, remote: str, url: str, error: str):
        getattr(self, "_renaming", {}).pop(remote, None)
        if error:
            self.log(f"✘ Couldn't rename /{remote}: {error}")
            QMessageBox.warning(self, "Rename on the server", f"The movie couldn't be renamed.\n\n{error}")
        else:
            self.log(f"✔ Renamed /{remote}. New JSON link: {url}")
        self.reload_local()
        self.refresh_server()

    def download_server_movie(self, entry):
        """A server card's download arrow: after a short bandwidth warning, download the movie into the
        output folder as a package that is linked with this server copy."""
        from html import escape
        if entry.remote in self._downloads:
            return
        settings = dict(self._settings())
        size = sum(int(f.get("Length") or 0) for f in lib.download_media(entry))
        box = QMessageBox(QMessageBox.Icon.Question, "Download from server",
                          f"<b>Download {escape(entry.title)}?</b><br><br>This downloads <b>{_size(size)}</b> "
                          f"from the server and uses its bandwidth.", parent=self)
        box.setTextFormat(Qt.TextFormat.RichText)
        go = box.addButton("Download", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not go:
            return
        cancel = threading.Event()
        self._downloads[entry.remote] = {"cancel": cancel, "progress": 0.0}
        self._mark_downloading()
        self.log(f"Downloading /{entry.remote} ({_size(size)})…")
        ffprobe = ff.find_tool("ffprobe", settings.get("ffprobe_path", ""))
        remote = entry.remote

        def work():
            try:
                lib.download_package(entry, settings, self.sig.log.emit,
                                     lambda p: self.sig.download_progress.emit(remote, p), cancel, ffprobe)
                self.sig.downloaded.emit(remote, "")
            except ff.Cancelled:
                self.sig.downloaded.emit(remote, "cancelled")
            except Exception as e:
                self.sig.downloaded.emit(remote, str(e) or type(e).__name__)
        threading.Thread(target=work, daemon=True, name="server-download").start()

    def _on_download_progress(self, remote: str, frac: float):
        d = self._downloads.get(remote)
        if d is not None and int(frac * 100) != int(d["progress"] * 100):
            d["progress"] = frac
            self._mark_downloading()

    def _mark_downloading(self):
        for i in range(self.server_list.count()):
            row = self.server_list.itemWidget(self.server_list.item(i))
            if isinstance(row, ServerRow) and row.entry.remote in self._downloads:
                row.set_downloading(self._downloads[row.entry.remote]["progress"])

    def _on_downloaded(self, remote: str, error: str):
        self._downloads.pop(remote, None)
        if error == "cancelled":
            self.log(f"Download of /{remote} cancelled (nothing kept)")
        elif error:
            self.log(f"✘ Couldn't download /{remote}: {error}")
            QMessageBox.warning(self, "Download from server", f"The movie couldn't be downloaded.\n\n{error}")
        else:
            self.log(f"✔ Downloaded /{remote}: it's in the library, linked with the server copy")
        self.reload_local()
        self._render_server()

    def _trash_server(self, entry):
        """A card's trash can: that movie, or every selected one when the card is part of the selection."""
        sel = self._selected_server_all()
        self.remove_from_server(sel if any(e.remote == entry.remote for e in sel) else [entry])

    def remove_from_server(self, entries: list | None = None):
        """Delete the selected movies (or ``entries``, from a card's trash can) from the server: only
        the files the app uploaded for them (videos, subtitles, its manifest), file by file. Anything
        else in a folder is left alone and the folder itself goes only once it's empty. See
        library.removal_plan."""
        from html import escape
        entries = self._selected_server_all() if entries is None else entries
        if not entries:
            return
        made = [e for e in entries if e.app_root or (e.is_folder and e.app_folder)]
        if made:                                 # made with New folder (or inside one): one at a time, everything
            if len(entries) > 1:
                QMessageBox.information(self, "Remove from server",
                                        "Folders made with New folder, and everything inside them, are deleted one "
                                        "at a time with all their files. Select just one and press its trash can.")
                return
            self.delete_app_folder(made[0])
            return
        settings = dict(self._settings())
        plans = [lib.removal_plan(e, settings, self.packages) for e in entries]
        doing = [p for p in plans if p.delete or p.empty]
        skipped = [p for p in plans if not (p.delete or p.empty)]
        warn, muted = theme.PILLS["warn"][0], theme.MUTED

        def n_files(n):
            return f"{n} file{'s' if n != 1 else ''}"

        lines = []
        for p in doing:
            what = "empty folder" if p.empty else n_files(len(p.delete))
            line = f"<b>{escape(p.entry.title)}</b> <span style='color:{muted}'>· {what}</span>"
            if p.keep:
                line += (f"<br><span style='color:{warn}'>⚠ keeps {n_files(len(p.keep))} it didn't upload, and "
                         f"the folder with them: check those on the server manually</span>")
            lines.append(line)
        for p in skipped:
            lines.append(f"<span style='color:{warn}'>⚠ <b>{escape(p.entry.title)}</b>: skipped. It holds only "
                         f"files or folders this app didn't upload, and the app has no permission to remove unknown "
                         f"files. Check the folder on the server manually.</span>")
        if not doing:
            QMessageBox.warning(self, "Remove from server",
                                "<b>Nothing to remove.</b><br><br>" + "<br>".join(lines))
            return

        cache = None
        if any(p.delete for p in doing):
            # Will the CDN cache be cleared? Check the key (once per session) before asking.
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                key_state = BunnyStorage(settings).check_api_key()
            except Exception:
                key_state = "unknown"
            finally:
                QApplication.restoreOverrideCursor()
            cache = (key_state, {
                "ok": "✔ CDN cache will be cleared: they stop playing now.",
                "rejected": "✘ API key rejected: the CDN cache won't be cleared (Settings → Bunny.net).",
                "none": "⚠ No API key: cached copies may play until they expire (Settings → Bunny.net).",
                "unknown": "Couldn't verify the API key; the cache will be cleared if it works.",
            }[key_state])
        movies = sum(1 for p in doing if not p.empty)
        empties = len(doing) - movies
        what = " and ".join(x for x in (
            f"{movies} movie{'s' if movies != 1 else ''}" if movies else "",
            f"{empties} empty folder{'s' if empties != 1 else ''}" if empties else "") if x)
        from .naming_dialogs import DeleteDialog
        purge_urls = []                       # no purge permission: the links to purge by hand
        if cache and cache[0] in ("rejected", "none"):
            try:
                b = BunnyStorage(settings)
                purge_urls = [b.public_url(f"{p.entry.remote}/{n}") for p in doing for n in p.delete]
            except Exception:
                purge_urls = []
        dlg = DeleteDialog(self, f"Delete {what} from Bunny.net?", lines, cache,
                           "Copies on this PC are kept." if movies else "", purge_urls)
        dlg.exec()
        if not dlg.confirmed:
            return
        base = settings.get("bunny_base_path", "").strip("/")
        jobs = [(p.entry.remote, list(p.delete), list(p.keep)) for p in doing if not p.empty]
        empty = [p.entry.remote for p in doing if p.empty]
        self._deleting = {r for r, _f, _k in jobs} | set(empty)     # their cards go red with a throbber meanwhile
        self._mark_deleting()
        self._update_buttons()
        self.log(f"Removing {what} from the server…")
        unknown = ("it holds files or folders the app didn't upload, and the app has no permission to remove unknown "
                   "files. Check the folder on the server manually.")

        def work():
            done, errors = [], []
            try:
                b = BunnyStorage(settings)
            except Exception as e:
                self.sig.removed.emit([], [str(e)])
                return
            for remote, files, keep in jobs:
                removed = []
                for name in files:
                    try:
                        b.delete_movie_file(f"{remote}/{name}", base)
                        removed.append(name)
                    except Exception as e:
                        errors.append(f"/{remote}/{name}: {e}")
                if removed:
                    done.append(remote)
                    self.sig.log.emit(f"Deleted {len(removed)} file(s) from /{remote}")
                # Storage deletes don't clear the CDN's cache: purge exactly the deleted files.
                if removed and b.can_purge:
                    for name in removed:
                        try:
                            b.purge(f"{remote}/{name}")
                        except Exception as e:
                            errors.append(f"/{remote}/{name}: deleted, but {e}")
                            break
                    else:
                        self.sig.log.emit(f"Cleared {len(removed)} file(s) from the CDN cache")
                if keep:
                    self.sig.log.emit(f"Kept the folder /{remote} and {len(keep)} file(s) in it ("
                                      + ", ".join(keep[:8]) + f"): {unknown}")
                elif removed and len(removed) == len(files):
                    try:
                        if b.delete_empty_folder(remote, base):
                            self.sig.log.emit(f"Removed the empty folder /{remote}")
                        else:
                            self.sig.log.emit(f"Kept the folder /{remote}: {unknown}")
                    except Exception as e:
                        errors.append(f"/{remote}: files deleted, folder kept ({e})")
            for remote in empty:         # checked again right before deleting: only if still empty
                try:
                    if b.delete_empty_folder(remote, base):
                        done.append(remote)                 # _on_removed logs it
                    else:
                        errors.append(f"/{remote} isn't empty any more, so it was kept: {unknown}")
                except Exception as e:
                    errors.append(f"/{remote}: {e}")
            if done and not b.can_purge:
                self.sig.log.emit("Note: the CDN may keep serving cached copies of the removed files until their "
                                  "cache expires. Add your account API key in Settings → Bunny.net to clear it "
                                  "automatically.")
            self.sig.removed.emit(done, errors)
        threading.Thread(target=work, daemon=True, name="server-remove").start()

    def _mark_uploading(self):
        busy = {(p.data.get("upload_attempt") or {}).get("remote_folder") for p in self.packages
                if p.name == PackageRow.uploading_name}
        busy.discard(None)
        for i in range(self.server_list.count()):
            row = self.server_list.itemWidget(self.server_list.item(i))
            if isinstance(row, ServerRow) and row.entry.remote in busy and not row.entry.manifest:
                row.set_uploading()

    def _mark_renaming(self):
        for i in range(self.server_list.count()):
            row = self.server_list.itemWidget(self.server_list.item(i))
            if isinstance(row, ServerRow) and row.entry.remote in getattr(self, "_renaming", {}):
                row.set_renaming(self._renaming[row.entry.remote])

    def _mark_deleting(self):
        for i in range(self.server_list.count()):
            row = self.server_list.itemWidget(self.server_list.item(i))
            if isinstance(row, ServerRow) and row.entry.remote in getattr(self, "_deleting", ()):
                row.set_deleting()

    def _on_removed(self, done: list, errors: list):
        self._deleting = set()
        for r in done:
            self.log(f"Removed /{r} from the server")
        for e in errors:
            self.log(f"✘ {e}")
        if errors:                               # (the log isn't on screen)
            from html import escape
            QMessageBox.warning(self, "Remove from server", "<b>Not everything was removed.</b><br><br>" +
                                "<br>".join(escape(e) for e in errors[:12]) +
                                (f"<br>…and {len(errors) - 12} more" if len(errors) > 12 else ""))
        # Packages that were live in a removed folder (or a folder inside it) are ready to upload again.
        for p in self.packages:
            rf = (p.upload or {}).get("remote_folder") or ""
            if rf and any(rf == r or rf.startswith(r.rstrip("/") + "/") for r in done):
                p.data["upload"] = None
                p.data["removed_from_server_at"] = lib._now()
                p.save()
        self.reload_local()
        self.refresh_server()

    def new_server_folder(self, parent: str | None = None) -> str | None:
        """Ask for a name and make a new, empty (deletable) folder in ``parent`` (the open folder)."""
        if not self._configured():
            return None
        from PySide6.QtWidgets import QInputDialog
        parent = (self._settings().get("bunny_base_path", "") if parent is None else parent).strip("/")
        name, ok = QInputDialog.getText(self, "New folder", f"Name of the new folder in /{parent}:")
        if not ok or not name.strip():
            return None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            remote = BunnyStorage(self._settings()).create_app_folder(parent, name)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "New folder", str(e))
            return None
        QApplication.restoreOverrideCursor()
        self.log(f"Made the folder /{remote}")
        if parent == self._settings().get("bunny_base_path", "").strip("/"):
            self.refresh_server()
        return remote

    def delete_app_folder(self, entry):
        """Delete a folder made with New folder and everything in it, after listing what's in it
        (movie folders in green). The server checks the folder's marker again right before deleting."""
        from html import escape
        settings = dict(self._settings())
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            b = BunnyStorage(settings)
            if not b.folder_is_app_made(entry.app_root or entry.remote):
                raise RuntimeError("The New folder marker doesn't check out any more, so this is locked.")
            files = [(rel, o) for rel, o in b.walk(entry.remote) if rel != b.FOLDER_MARKER]
            try:
                key_state = b.check_api_key() if files else "none"
            except Exception:
                key_state = "unknown"
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Remove from server", str(e))
            return
        QApplication.restoreOverrideCursor()
        green, muted, warn = theme.PILLS["copy"][0], theme.MUTED, theme.PILLS["warn"][0]
        by_dir: dict[str, list] = {}
        for rel, o in files:
            by_dir.setdefault(rel.rsplit("/", 1)[0] if "/" in rel else "", []).append((rel, o))
        movie_dirs = {d for d, fs in by_dir.items() if lib._is_movie_files([o for _r, o in fs])}
        lines = []
        for d in sorted(movie_dirs, key=str.lower):
            fs = by_dir[d]
            size = sum(int(o.get("Length") or 0) for _r, o in fs)
            lines.append(f"<span style='color:{green}'>🎞 <b>{escape(d or entry.folder)}/</b> · movie, {len(fs)} "
                         f"file{'s' if len(fs) != 1 else ''}, {_size(size)}</span>")
        rest = [(r, o) for r, o in files if (r.rsplit("/", 1)[0] if "/" in r else "") not in movie_dirs]
        for rel, o in sorted(rest, key=lambda x: x[0].lower()):
            lines.append(f"{escape(rel)} <span style='color:{muted}'>· {_size(int(o.get('Length') or 0))}</span>")
        if len(lines) > 40:
            lines = lines[:40] + [f"<span style='color:{muted}'>…and {len(lines) - 40} more</span>"]
        if not files:
            lines = [f"<span style='color:{muted}'>The folder is empty.</span>"]
        else:
            lines.insert(0, f"<span style='color:{warn}'>⚠ Every file in /{escape(entry.remote)}/ is deleted, "
                            f"including what's in its subfolders:</span>")
        cache = (key_state, {
            "ok": "✔ CDN cache will be cleared: they stop playing now.",
            "rejected": "✘ API key rejected: the CDN cache won't be cleared (Settings → Bunny.net).",
            "none": "⚠ No API key: cached copies may play until they expire (Settings → Bunny.net).",
            "unknown": "Couldn't verify the API key; the cache will be cleared if it works.",
        }[key_state]) if files else None
        from .naming_dialogs import DeleteDialog
        n = len(files)
        dlg = DeleteDialog(self, f"Delete the folder '{entry.folder}'" +
                           (f" and {n} file{'s' if n != 1 else ''}?" if n else "?"),
                           lines, cache, "Copies on this PC are kept." if n else "")
        dlg.exec()
        if not dlg.confirmed:
            return
        base = settings.get("bunny_base_path", "").strip("/")
        self._deleting = {entry.remote}
        self._mark_deleting()
        self._update_buttons()
        remote, root = entry.remote, entry.app_root

        def work():
            errors, done = [], []
            try:
                b = BunnyStorage(settings)
                b.delete_app_folder(remote, base, root)
                done.append(remote)
                self.sig.log.emit(f"Deleted the folder /{remote} and {n} file(s)")
                if n and b.can_purge:
                    try:
                        b.purge(remote, folder=True)
                    except Exception as e:
                        errors.append(f"/{remote}: deleted, but {e}")
            except Exception as e:
                errors.append(str(e))
            self.sig.removed.emit(done, errors)
        threading.Thread(target=work, daemon=True, name="delete-folder").start()

    def _open_manifest(self):
        e = self._selected_server()
        if e and e.manifest_url:
            QDesktopServices.openUrl(QUrl(e.manifest_url))
