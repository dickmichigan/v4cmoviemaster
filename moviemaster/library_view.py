"""Library tab: encoded packages on this PC (left) and movies on the Bunny.net server (right)."""

from __future__ import annotations

import os
import sys
import threading
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QPushButton, QSizePolicy, QSplitter, QStackedWidget, QVBoxLayout,
    QWidget,
)

from . import ffmpeg_tools as ff
from . import library as lib
from . import profiles
from .bunny import BunnyStorage
from .config import save_settings
from . import theme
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
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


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


# ============================================================================ list rows
class _Row(CardRow):
    HEIGHT = 114

    def __init__(self):
        super().__init__()
        self.setFixedHeight(self.HEIGHT)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = theme.ElideLabel(name="H2")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.title, 1)
        self.spinner = Spinner(14)
        top.addWidget(self.spinner)
        self.top_lay = top
        self.state = QHBoxLayout()
        top.addLayout(self.state)
        lay.addLayout(top)
        self.sub = theme.ElideLabel(name="Faint")
        self.sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.sub)
        self.pills = QHBoxLayout()
        self.pills.setSpacing(4)
        self.pills.setContentsMargins(0, 2, 0, 0)
        lay.addLayout(self.pills)
        lay.addStretch(1)
        self.bar = theme.ProgressBubble(10)
        sp = self.bar.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.bar.setSizePolicy(sp)
        self.bar.hide()
        bar_box = QHBoxLayout()
        bar_box.setContentsMargins(2, 6, 2, 2)  # breathing room around the progress bar
        bar_box.addWidget(self.bar)
        lay.addLayout(bar_box)

    def set_state(self, text: str, kind: str, tip: str = ""):
        self.set_done(kind == "copy")          # "Uploaded" / "Live": finished, so the card turns green
        self.set_failed(kind == "error")       # "Upload failed" / "Files missing": red
        self.set_running(kind == "running")    # uploading: the in-progress colour
        _clear(self.state)
        self.state.addWidget(Pill(text, kind, tip, small=True))

    def set_pills(self, pills):
        _clear(self.pills)
        for kind, text in pills:
            self.pills.addWidget(Pill(text, kind, small=True))
        self.pills.addStretch(1)


class PackageRow(_Row):
    def __init__(self, pkg: lib.Package):
        super().__init__()
        self.pkg = pkg
        self.upload_progress: float | None = None
        self.refresh(None)

    def refresh(self, server: "ServerState | None"):
        p = self.pkg
        self.title.setText(p.display)
        self.sub.setText(f"{p.name}  ·  encoded {_date(p.data.get('encoded_at', ''))}")
        un = p.data.get("upload_naming")
        if un is not None:
            self.sub.setText(self.sub.text() + f"  ·  uploads as {lib.base_name(lib.upload_names(p, un.get('max_len')))}")
        self.setToolTip(str(p.folder))
        pills = [("neutral", p.data.get("runtime_hms", ""))]
        for v in p.data.get("videos", []):
            pills.append(("encode", f"{v.get('label')} {_size(v.get('size_bytes') or 0)}"))
        n = len(p.data.get("subtitles", []))
        if n:
            pills.append(("sub", f"{n} sub{'s' if n > 1 else ''}"))
        self.set_pills(pills)

        up = p.upload
        missing = p.missing_files() if not p.data.get("local_files_removed") else []
        if self.upload_progress == 0.0:          # waiting for its turn in the upload queue
            self.set_state("Queued for upload", "neutral")
            self.spinner.stop()
            self.bar.show()
            self.bar.set_progress(0.0)
            return
        if self.upload_progress is not None:
            self.bar.set_progress(self.upload_progress)
            step, frac = self.bar.segment_progress()
            self.set_state(f"{step} · {frac * 100:.0f}%", "running")
            self.spinner.start()
            self.bar.show()
            self.bar.set_progress(self.upload_progress)
            return
        self.spinner.stop()
        self.bar.hide()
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
        else:
            self.set_state("Ready to upload", "neutral")


class ServerRow(_Row):
    def __init__(self, entry: lib.ServerEntry, in_library: bool):
        super().__init__()
        self.entry = entry
        e = entry
        self.title.setText(f"{e.title} ({e.year})" if e.year else e.title)
        self.sub.setText(f"{e.remote}/  ·  changed {_date(e.last_changed)}")
        self.setToolTip(e.manifest_url or e.remote)
        pills = [("neutral", f"{len(e.files)} files"), ("neutral", _size(e.size_bytes))]
        mp4 = sum(1 for f in e.files if str(f.get("ObjectName", "")).lower().endswith(".mp4"))
        vtt = sum(1 for f in e.files if str(f.get("ObjectName", "")).lower().endswith(".vtt"))
        if mp4:
            pills.append(("encode", f"{mp4} video{'s' if mp4 > 1 else ''}"))
        if vtt:
            pills.append(("sub", f"{vtt} sub{'s' if vtt > 1 else ''}"))
        self.set_pills(pills)
        if e.manifest_url:
            cp = QPushButton()
            cp.setObjectName("IconBtn")
            cp.setIcon(theme.copy_icon())
            cp.setIconSize(QSize(15, 15))
            cp.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            cp.setCursor(Qt.CursorShape.PointingHandCursor)
            cp.setToolTip(f"Copy the JSON link\n{e.manifest_url}")
            cp.clicked.connect(lambda _=False, b=cp: self._copy(b))
            self.top_lay.insertWidget(2, cp)
        missing = self._missing_files(e)
        if e.error:
            self.set_state("Error", "error", e.error)
        elif e.manifest is None:
            self.set_state("No manifest", "warn", "No JSON manifest found in this folder")
        elif not mp4:
            self.set_state("No videos", "warn", "The manifest is there, but the folder has no .mp4 files")
        elif missing:
            self.set_state("Files missing", "warn", "The manifest links to files that aren't in this folder:\n"
                           + "\n".join(missing[:8]))
        elif in_library:                         # healthy: green, like an uploaded card on the left
            self.set_state("Live · in library", "copy",
                           f"{e.manifest_url}\nThis movie's package is in the local library")
        else:
            self.set_state("Live", "copy", e.manifest_url)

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


    def _copy(self, button: QPushButton):
        QGuiApplication.clipboard().setText(self.entry.manifest_url)
        from PySide6.QtWidgets import QToolTip
        QToolTip.showText(button.mapToGlobal(button.rect().bottomLeft()), "JSON link copied", button)


def server_issue(e: lib.ServerEntry) -> str:
    """Why a server folder isn't a complete movie ("" when it is)."""
    if e.error:
        return "error"
    if e.manifest is None:
        return "no manifest"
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
                pills.append(("sub", f"{info['vtt']} sub{'s' if info['vtt'] > 1 else ''}"))
            pills.append(("neutral", _size(info["size"])))
            row.set_pills(pills)
        elif info["dirs"]:
            row.set_state(f"{info['dirs']} folder{'s' if info['dirs'] > 1 else ''}", "neutral")
        elif info["mp4"]:
            row.set_state("Videos, no manifest", "warn")
        else:
            row.set_state("Empty" if not info["size"] else "Other files", "neutral")
        c = self._counts
        if c["scanned"] >= min(c["folders"], 300):
            self.spin.stop()
            txt = self.summary.text().replace("  ·  scanning for movies…", "")
            self.summary.setText(txt + f"  ·  {c['movies']} movie folder{'s' if c['movies'] != 1 else ''} found")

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
class _Signals(QObject):
    log = Signal(str)
    progress = Signal(str, float)            # package folder name, 0..1
    uploaded = Signal(str, object)           # package folder name, upload record
    failed = Signal(str, str)
    uploads_finished = Signal()
    server_listed = Signal(object, object)   # entries | None, error | None
    removed = Signal(object, object)         # removed remote paths, errors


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
        self._upload_queue: list[lib.Package] = []
        self._run = {"total": 0, "done": 0, "errors": 0}
        self._upload_thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._listing = False
        self._relist = False
        self.sig = _Signals()
        self.sig.log.connect(self.log)
        self.sig.progress.connect(self._on_progress)
        self.sig.uploaded.connect(self._on_uploaded)
        self.sig.failed.connect(self._on_failed)
        self.sig.uploads_finished.connect(self._on_uploads_finished)
        self.sig.server_listed.connect(self._on_server_listed)
        self.sig.removed.connect(self._on_removed)
        self.server_base = ""                 # base path of the last listing

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 12, 0, 12)
        outer.setSpacing(12)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(10)
        split.setChildrenCollapsible(False)
        outer.addWidget(split, 1)

        # ---------------------------------------------------------- local
        left = QFrame()
        left.setObjectName("Panel")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 12, 12, 12)
        ll.setSpacing(8)
        lh = QHBoxLayout()
        lh.addWidget(_label("Encoded on this PC", "H2"))
        self.local_count = _label("", "Badge")
        self.local_count.hide()
        lh.addWidget(self.local_count)
        lh.addStretch(1)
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
        self.local_empty = _empty_state("No encoded movies yet",
                                        "Encode movies on the Encode tab. Each finished movie becomes a "
                                        "package here, ready to upload.")
        self.local_stack.addWidget(self.local_empty)
        self.local_list = QListWidget()
        self.local_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.local_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.local_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.local_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        theme.install_card_list(self.local_list)
        self.local_list.itemSelectionChanged.connect(self._update_buttons)
        self.local_list.itemDoubleClicked.connect(lambda it: _open_folder(self._row_pkg(it).folder))
        self.local_stack.addWidget(self.local_list)
        ll.addWidget(self.local_stack, 1)
        lb = QHBoxLayout()
        lb.setSpacing(6)
        self.del_btn = QPushButton("Delete…")
        self.del_btn.setObjectName("Danger")
        self.del_btn.clicked.connect(self.delete_selected)
        self.pkg_folder_btn = QPushButton("Show files")
        self.pkg_folder_btn.clicked.connect(self._show_selected_folder)
        self.names_btn = QPushButton("✂  Shorten names…")
        self.names_btn.setToolTip("Upload the selected movies under shorter folder, video, subtitle and JSON\n"
                                  "names. The files on this PC and the titles in the metadata don't change.")
        self.names_btn.clicked.connect(self.shorten_names)
        lb.addWidget(self.del_btn)
        lb.addWidget(self.pkg_folder_btn)
        lb.addWidget(self.names_btn)
        lb.addStretch(1)
        ll.addLayout(lb)
        ub = QHBoxLayout()
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("Danger")
        self.stop_btn.clicked.connect(self.stop_uploads)
        self.upload_new_btn = QPushButton("Upload all new")
        self.upload_new_btn.setToolTip("Upload every package that hasn't been uploaded yet")
        self.upload_new_btn.clicked.connect(self.upload_new)
        self.upload_btn = QPushButton("Upload selected")
        self.upload_btn.setObjectName("Primary")
        self.upload_btn.setMinimumHeight(34)
        self.upload_btn.clicked.connect(self.upload_selected)
        ub.addWidget(self.stop_btn)
        ub.addWidget(self.upload_new_btn)
        ub.addWidget(self.upload_btn, 1)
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
        self.check_spin = Spinner(14)
        rh.addWidget(self.check_spin)
        self.checked_lbl = _label("Not checked yet", "Faint")
        rh.addWidget(self.checked_lbl)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_server)
        rh.addWidget(self.refresh_btn)
        rl.addLayout(rh)
        fb = QFrame()
        fb.setObjectName("SubCard")
        fv = QVBoxLayout(fb)
        fv.setContentsMargins(10, 8, 8, 8)
        fv.setSpacing(4)
        fl = QHBoxLayout()
        fl.setSpacing(8)
        fl.addWidget(_label("SERVER FOLDER", "Section"))
        fl.addStretch(1)
        fv.addLayout(fl)
        self.folder_lbl = QLabel()
        self.folder_lbl.setWordWrap(True)           # always show the whole path
        self.folder_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fv.addWidget(self.folder_lbl)
        self.profile_combo = QComboBox()
        self.profile_combo.setToolTip("Switch between saved Bunny.net logins (Settings → Bunny.net → Saved logins)")
        self.profile_combo.setMinimumWidth(150)
        self.profile_combo.activated.connect(self._profile_picked)
        fl.addWidget(self.profile_combo)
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
        theme.install_card_list(self.server_list)
        self.server_list.itemSelectionChanged.connect(self._update_buttons)
        self.server_list.itemDoubleClicked.connect(lambda it: self._open_manifest())
        self.server_stack.addWidget(self.server_list)
        rl.addWidget(self.server_stack, 1)
        sb = QHBoxLayout()
        sb.setSpacing(6)
        self.copy_btn = QPushButton("Copy manifest URL")
        self.copy_btn.clicked.connect(self._copy_manifest)
        self.open_btn = QPushButton("Open manifest")
        self.open_btn.clicked.connect(self._open_manifest)
        self.remove_btn = QPushButton("Remove from server…")
        self.remove_btn.setObjectName("Danger")
        self.remove_btn.clicked.connect(self.remove_from_server)
        sb.addWidget(self.copy_btn)
        sb.addWidget(self.open_btn)
        sb.addStretch(1)
        sb.addWidget(self.remove_btn)
        rl.addLayout(sb)
        split.addWidget(right)
        split.setSizes([640, 640])

        # ---------------------------------------------------------- activity log
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setFixedHeight(110)
        self.log_view.setObjectName("Log")
        self.log_view.setPlaceholderText("Upload activity appears here")
        f = self.log_view.font()
        f.setFamily("Consolas")
        self.log_view.setFont(f)
        outer.addWidget(self.log_view)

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

    def _row_pkg(self, item: QListWidgetItem) -> lib.Package:
        return self.local_list.itemWidget(item).pkg

    def _selected_packages(self) -> list[lib.Package]:
        return [self._row_pkg(i) for i in self.local_list.selectedItems()]

    def _selected_server(self) -> lib.ServerEntry | None:
        items = self.server_list.selectedItems()
        return self.server_list.itemWidget(items[0]).entry if items else None

    def _selected_server_all(self) -> list[lib.ServerEntry]:
        return [self.server_list.itemWidget(i).entry for i in self.server_list.selectedItems()]

    def _server_state(self) -> ServerState | None:
        return ServerState(self.server_base, self.server) if self.server is not None else None

    def _server_names(self) -> set[str] | None:
        return {e.folder for e in self.server} if self.server is not None else None

    def _uploading(self) -> bool:
        return self._upload_thread is not None

    def _update_buttons(self):
        sel = self._selected_packages()
        busy = self._uploading()
        names = {p.name for p in self._upload_queue}
        self.upload_btn.setEnabled(bool(sel) and not busy)
        self.upload_btn.setText(f"Upload selected ({len(sel)})" if sel and not busy else
                                ("Uploading…" if busy else "Upload selected"))
        self.upload_new_btn.setEnabled(not busy and any(not p.upload for p in self.packages))
        self.del_btn.setEnabled(bool(sel) and not any(p.name in names for p in sel))
        self.pkg_folder_btn.setEnabled(len(sel) == 1)
        self.names_btn.setEnabled(bool(sel) and not busy)
        self.stop_btn.setEnabled(busy)
        one = len(self._selected_server_all()) == 1
        has = one and bool(self._selected_server().manifest_url)
        self.copy_btn.setEnabled(has)
        self.open_btn.setEnabled(has)
        self.remove_btn.setEnabled(bool(self._selected_server_all()) and not busy and not self._listing)
        self.refresh_btn.setEnabled(not self._listing)
        self.browse_btn.setEnabled(self._configured())

    # ------------------------------------------------------------------ local packages
    def reload_local(self):
        selected = {p.name for p in self._selected_packages()}
        self.packages = lib.scan(self._settings().get("output_dir", ""))
        progress = {name: row.upload_progress for name, (_i, row) in self._rows.items()}
        keep = self.local_list.verticalScrollBar().value()
        self.local_list.clear()
        self._rows.clear()
        state = self._server_state()
        for p in self.packages:
            row = PackageRow(p)
            row.upload_progress = progress.get(p.name)
            row.refresh(state)
            item = QListWidgetItem()
            item.setSizeHint(QSize(100, _Row.HEIGHT))
            self.local_list.addItem(item)
            self.local_list.setItemWidget(item, row)
            self._rows[p.name] = (item, row)
            if p.name in selected:
                item.setSelected(True)
        self.local_list._sync_cards()
        self.local_list.verticalScrollBar().setValue(keep)
        n = len(self.packages)
        total = sum(p.size_bytes() for p in self.packages)
        self.local_count.setText(f"{n} movie{'s' if n != 1 else ''} · {_size(total)}" if n else "")
        self.local_count.setVisible(bool(n))
        self.local_stack.setCurrentIndex(1 if n else 0)
        self.count_changed.emit(sum(1 for p in self.packages if not p.upload))
        self._update_buttons()

    def _refresh_rows(self):
        state = self._server_state()
        for _item, row in self._rows.values():
            row.refresh(state)

    def _show_selected_folder(self):
        sel = self._selected_packages()
        if len(sel) == 1:
            _open_folder(sel[0].folder)

    def delete_selected(self):
        sel = self._selected_packages()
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
    def upload_selected(self):
        self._enqueue(self._selected_packages())

    def upload_new(self):
        self._enqueue([p for p in self.packages if not p.upload])

    def _enqueue(self, pkgs: list[lib.Package]):
        if not pkgs:
            return
        s = self._settings()
        if not all(s.get(k) for k in ("bunny_storage_zone", "bunny_storage_password", "bunny_cdn_hostname")):
            QMessageBox.warning(self, "Bunny.net", "Set the storage zone, password and CDN hostname in "
                                "Settings → Bunny.net first.")
            return
        opts = self._resolve_upload_duplicates(pkgs, s)
        pkgs = [p for p in pkgs if p.name in opts]
        if not pkgs:
            return
        self._upload_queue = list(pkgs)
        self._run = {"total": len(pkgs), "done": 0, "errors": 0}
        self.activity.emit(len(pkgs), 0.0)
        for p in pkgs:
            self._set_progress(p.name, 0.0)
        self._cancel.clear()
        settings = dict(s)
        queue = list(pkgs)

        def work():
            for p in queue:
                if self._cancel.is_set():
                    break
                try:
                    rec = lib.upload_package(p, settings, self.sig.log.emit,
                                             lambda v, n=p.name: self.sig.progress.emit(n, v), self._cancel,
                                             *opts[p.name])
                    self.sig.uploaded.emit(p.name, rec)
                except ff.Cancelled:
                    self.sig.failed.emit(p.name, "Cancelled")
                    break
                except Exception as e:
                    self.sig.failed.emit(p.name, str(e))
            self.sig.uploads_finished.emit()

        self._upload_thread = threading.Thread(target=work, daemon=True, name="upload")
        self._upload_thread.start()
        self.log(f"Uploading {len(pkgs)} package{'s' if len(pkgs) > 1 else ''}…")
        self._update_buttons()

    def shorten_names(self):
        """Pick shortened names for uploading the selected packages (local files are left alone)."""
        from .naming_dialogs import NameLengthDialog
        pkgs = self._selected_packages()
        if not pkgs:
            return
        p = pkgs[0]
        names = p.data.get("names") or {}
        meta = p.data.get("metadata", {})
        cur = self._max_len(p)
        s = self._settings()
        d = NameLengthDialog(self, names.get("full_title") or meta.get("title") or p.title, meta.get("year"),
                             names.get("max_len", 0) if cur is None else cur, 0,
                             tuple(v.get("label") or "video" for v in p.data.get("videos", [])) or ("1080p",),
                             tuple(dict.fromkeys(x.get("language", "und") for x in p.data.get("subtitles", []))),
                             s.get("folder_template") or "{slug}", s.get("file_template"),
                             s.get("subtitle_template"), s.get("manifest_filename"),
                             what="the uploaded files" if len(pkgs) == 1 else f"the {len(pkgs)} movies' uploaded files")
        if not d.exec():
            return
        for p in pkgs:
            enc_len = (p.data.get("names") or {}).get("max_len", 0)
            if d.value == enc_len:
                p.data.pop("upload_naming", None)       # same as encoded: upload the files as they are
            else:
                p.data["upload_naming"] = {"max_len": d.value}
            p.save()
            self.log(f"{p.display} uploads as "
                     f"{lib.base_name(lib.upload_names(p, self._max_len(p)))}")
        self._refresh_rows()

    @staticmethod
    def upload_folder(p: lib.Package, max_len, copy: int, s: dict) -> str:
        """The server folder name an upload of ``p`` with these name options would use."""
        names = lib.upload_names(p, max_len, copy)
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
        remembered = None
        targets = {p.name: self.upload_folder(p, self._max_len(p), 0, s) for p in pkgs}
        dups = [p for p in pkgs if targets[p.name] in server]
        for p in pkgs:
            ml, copy = self._max_len(p), 0
            target = targets[p.name]
            if target in server or target in claimed:
                taken = server | claimed
                n = next_copy(taken, lambda k, p=p, ml=ml: self.upload_folder(p, ml, k, s))
                if remembered is None:
                    mine = p.upload and p.upload.get("remote_folder", "").rsplit("/", 1)[-1] == target
                    left = len(dups[dups.index(p) + 1:]) if p in dups else 0
                    choice, for_all = ask_duplicate(
                        self, f"{p.display} is already on the server",
                        (f"You uploaded it to <b>{target}</b> before. " if mine else
                         f"The folder <b>{target}</b> already exists in the server folder. ") +
                        "Overwrite replaces its files. Cancel leaves this movie out of the upload.",
                        lib.base_name(lib.upload_names(p, ml, n)), left)
                    if for_all:
                        remembered = choice
                else:
                    choice = remembered
                if choice == CANCEL:
                    self.log(f"Skipped {p.display}: {target} is already on the server")
                    continue
                if choice == COPY:
                    copy, target = n, self.upload_folder(p, ml, n, s)
                    self.log(f"{p.display} will be uploaded as a copy: {target}")
            claimed.add(target)
            out[p.name] = (ml, copy, target in server)     # replacing a folder: clear its CDN cache after
        return out

    @staticmethod
    def _max_len(p: lib.Package):
        """Shortened names chosen for uploading this package (None = the names it was encoded with)."""
        v = (p.data.get("upload_naming") or {}).get("max_len")
        return None if v is None else int(v)

    def stop_uploads(self):
        if self._uploading():
            self._cancel.set()
            self.log("Stopping upload…")

    def _set_progress(self, name: str, p: float | None):
        entry = self._rows.get(name)
        if entry:
            if p is not None:
                entry[1].bar.set_segments(upload_segments(entry[1].pkg))
            entry[1].upload_progress = p
            entry[1].refresh(self._server_state())

    def _on_progress(self, name: str, p: float):
        entry = self._rows.get(name)
        if entry:
            row = entry[1]
            row.upload_progress = p
            r = self._run
            if r["total"]:
                self.activity.emit(r["total"] - r["done"], (r["done"] + p) / r["total"])
            row.bar.set_progress(p)
            row.bar.show()
            row.spinner.start()
            step, frac = row.bar.segment_progress()
            row.set_state(f"{step} · {frac * 100:.0f}%" if step else f"Uploading {p * 100:.0f}%", "running")

    def _on_uploaded(self, name: str, rec: dict):
        self.log(f"✔ {name} is live: {rec.get('manifest_url')}")
        self._run_step()
        self._upload_queue = [p for p in self._upload_queue if p.name != name]
        self._set_progress(name, None)
        self.reload_local()
        self.refresh_server()             # check the server after every finished package

    def _on_failed(self, name: str, err: str):
        self.log(f"✘ {name}: {err}")
        self._run_step(error=err != "Cancelled")
        self._upload_queue = [p for p in self._upload_queue if p.name != name]
        self._set_progress(name, None)
        entry = self._rows.get(name)
        if entry and err != "Cancelled":
            entry[1].set_state("Upload failed", "error", err)

    def _run_step(self, error: bool = False):
        r = self._run
        r["done"] += 1
        r["errors"] += int(error)
        if r["total"]:
            self.activity.emit(max(0, r["total"] - r["done"]), min(1.0, r["done"] / r["total"]))

    def _on_uploads_finished(self):
        self._upload_thread = None
        if self._run["total"]:
            self.activity_finished.emit(self._run["errors"], self._run["total"])
        self._run = {"total": 0, "done": 0, "errors": 0}
        for p in self._upload_queue:     # never started (stopped)
            self._set_progress(p.name, None)
        self._upload_queue = []
        self._update_buttons()
        self.log("Uploads finished.")

    # ------------------------------------------------------------------ server
    def auto_refresh(self):
        """Opening the Library tab: list the server again (Settings → Bunny.net), unless it was
        checked a moment ago or a check is already running."""
        import time
        if self._listing or not self._configured() or time.monotonic() - getattr(self, "_auto_at", -99) < 10:
            return
        self._auto_at = time.monotonic()
        self.refresh_server()

    def refresh_server(self):
        if self._listing:
            self._relist = True          # an upload finished mid-listing: list again afterwards
            return
        s = self._settings()
        if not all(s.get(k) for k in ("bunny_storage_zone", "bunny_storage_password", "bunny_cdn_hostname")):
            self.server_empty.desc.setText("Bunny.net isn't set up yet. Add your storage zone, password and "
                                           "CDN hostname in Settings → Bunny.net.")
            self.server_stack.setCurrentIndex(0)
            return
        self._listing = True
        self._listing_base = s.get("bunny_base_path", "").strip("/")
        self.check_spin.start()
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
        if err:
            self.checked_lbl.setText("Check failed")
            self.log(f"Server check failed: {err}")
            if self.server is None:
                self.server_empty.desc.setText(f"Couldn't reach the server:\n{err}")
        else:
            self.server = entries
            self.server_base = self._listing_base
            self.server_checked_at = datetime.now()
            self.checked_lbl.setText(f"Checked {self.server_checked_at:%H:%M:%S}")
            self._render_server()
            self._refresh_rows()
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
        sel = self._selected_server()
        keep = self.server_list.verticalScrollBar().value()
        self.server_list.clear()
        for e in self.server:
            item = QListWidgetItem()
            item.setSizeHint(QSize(100, _Row.HEIGHT))
            self.server_list.addItem(item)
            self.server_list.setItemWidget(item, ServerRow(e, e.folder in local))
            if sel and sel.folder == e.folder:
                item.setSelected(True)
        self.server_list._sync_cards()
        self.server_list.verticalScrollBar().setValue(keep)
        n = len(self.server)
        total = sum(e.size_bytes for e in self.server)
        self.server_count.setText(f"{n} movie{'s' if n != 1 else ''} · {_size(total)}" if n else "")
        self.server_count.setVisible(bool(n))
        if not n:
            self.server_empty.desc.setText("The storage zone has no movie folders under the base path yet.")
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
            f"<b>{escape(zone)}</b><span style='color:{theme.MUTED}'> : </span>/{escape(base)}")
        self.folder_lbl.setToolTip(f"Storage zone '{zone}', folder /{base}\n"
                                   "Movies are uploaded into this folder and listed from it.")
        self.browse_btn.setEnabled(self._configured())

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
        self.update_folder_label()
        self.reload_profiles()
        self.server = None
        self.server_list.clear()
        self.server_count.setText("")
        self.server_count.hide()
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

    def remove_from_server(self):
        """Delete the selected movies from the server: only the files the app uploaded for them
        (videos, subtitles, its manifest), file by file. Anything else in a folder is left alone and
        the folder itself goes only once it's empty. See library.removal_plan."""
        from html import escape
        entries = self._selected_server_all()
        if not entries:
            return
        settings = dict(self._settings())
        plans = [lib.removal_plan(e, settings, self.packages) for e in entries]
        doing = [p for p in plans if p.delete]
        skipped = [p for p in plans if not p.delete]
        purge = bool(settings.get("bunny_api_key"))

        def lst(items, n=6):
            items = list(items)
            return ", ".join(escape(x) for x in items[:n]) + (f" and {len(items) - n} more" if len(items) > n else "")

        parts = []
        for p in doing:
            line = (f"<b>{escape(p.entry.title)}</b> (/{escape(p.entry.remote)}): deletes {len(p.delete)} file"
                    f"{'s' if len(p.delete) != 1 else ''}")
            if p.keep:
                line += (f"<br><span style='color:{theme.PILLS['warn'][0]}'>⚠ keeps {len(p.keep)} other file"
                         f"{'s' if len(p.keep) != 1 else ''} the app didn't upload: {lst(p.keep)}</span>")
            parts.append(line)
        for p in skipped:
            parts.append(f"<span style='color:{theme.PILLS['warn'][0]}'>⚠ <b>{escape(p.entry.title)}</b> "
                         f"(/{escape(p.entry.remote)}) is skipped: {escape(p.why)}.</span>")
        if not doing:
            QMessageBox.warning(self, "Remove from server", "Nothing to remove.<br><br>" + "<br>".join(parts) +
                                "<br><br>Only files V4C Movie Master uploaded (its videos, subtitles and manifest) "
                                "are ever deleted.")
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Remove from server")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(f"<b>Delete {len(doing)} movie{'s' if len(doing) > 1 else ''} from Bunny.net?</b>")
        box.setInformativeText(
            "<br><br>".join(parts) +
            "<br><br>Only the files V4C Movie Master uploaded are deleted (videos, subtitles and the manifest); "
            "a folder is removed only once it's empty. "
            + ("Deleted files are also cleared from the CDN cache, so they stop playing straight away." if purge else
               "Without an account API key (Settings → Bunny.net) the CDN can keep serving cached copies "
               "until they expire.")
            + " Packages on this PC are kept, so you can upload them again.")
        go = box.addButton("Delete from server", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not go:
            return
        base = settings.get("bunny_base_path", "").strip("/")
        jobs = [(p.entry.remote, list(p.delete), list(p.keep)) for p in doing]
        self.remove_btn.setEnabled(False)
        self.log(f"Removing {len(jobs)} movie(s) from the server…")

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
                    self.sig.log.emit(f"Kept {len(keep)} file(s) in /{remote} that the app didn't upload: "
                                      + ", ".join(keep[:8]))
                elif removed and len(removed) == len(files):
                    try:
                        if b.delete_empty_folder(remote, base):
                            self.sig.log.emit(f"Removed the empty folder /{remote}")
                    except Exception as e:
                        errors.append(f"/{remote}: files deleted, folder kept ({e})")
            if done and not b.can_purge:
                self.sig.log.emit("Note: the CDN may keep serving cached copies of the removed files until their "
                                  "cache expires. Add your account API key in Settings → Bunny.net to clear it "
                                  "automatically.")
            self.sig.removed.emit(done, errors)
        threading.Thread(target=work, daemon=True, name="server-remove").start()

    def _on_removed(self, done: list, errors: list):
        for r in done:
            self.log(f"Removed the movie in /{r} from the server")
        for e in errors:
            self.log(f"✘ {e}")
        # Packages that were live in a removed folder are ready to upload again.
        for p in self.packages:
            if p.upload and p.upload.get("remote_folder") in done:
                p.data["upload"] = None
                p.data["removed_from_server_at"] = lib._now()
                p.save()
        self.reload_local()
        self.refresh_server()

    def _copy_manifest(self):
        e = self._selected_server()
        if e and e.manifest_url:
            QGuiApplication.clipboard().setText(e.manifest_url)
            self.log(f"Copied {e.manifest_url}")

    def _open_manifest(self):
        e = self._selected_server()
        if e and e.manifest_url:
            QDesktopServices.openUrl(QUrl(e.manifest_url))
