"""Library tab: encoded packages on this PC (left) and movies on the Bunny.net server (right)."""

from __future__ import annotations

import os
import sys
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QSplitter, QStackedWidget, QVBoxLayout,
    QWidget,
)

from . import ffmpeg_tools as ff
from . import library as lib
from . import theme
from .theme import Pill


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
            w.hide()
            w.setParent(None)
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
    f.setStyleSheet(f"QFrame {{ border: 1px dashed {theme.BORDER_HI}; border-radius: {theme.RADIUS}px;"
                    f" background: {theme.PANEL}; }} QLabel {{ border: none; }}")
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


# ============================================================================ list rows
class _Row(QWidget):
    HEIGHT = 92

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet("background: transparent;")
        self.setFixedHeight(self.HEIGHT)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(4)
        top = QHBoxLayout()
        self.title = _label(name="H2")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.title, 1)
        self.state = QHBoxLayout()
        top.addLayout(self.state)
        lay.addLayout(top)
        self.sub = _label(name="Faint")
        self.sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.sub)
        self.pills = QHBoxLayout()
        self.pills.setSpacing(4)
        self.pills.setContentsMargins(0, 2, 0, 0)
        lay.addLayout(self.pills)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        sp = self.bar.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.bar.setSizePolicy(sp)
        self.bar.hide()
        lay.addWidget(self.bar)

    def set_state(self, text: str, kind: str, tip: str = ""):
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

    def refresh(self, server_names: set[str] | None):
        p = self.pkg
        self.title.setText(p.display)
        self.sub.setText(f"{p.name}  ·  encoded {_date(p.data.get('encoded_at', ''))}")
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
        if self.upload_progress is not None:
            self.set_state(f"Uploading {self.upload_progress * 100:.0f}%", "accent")
            self.bar.show()
            self.bar.setValue(int(self.upload_progress * 1000))
            return
        self.bar.hide()
        on_server = server_names is not None and p.name in server_names
        if missing:
            self.set_state("Files missing", "error", "Missing: " + ", ".join(missing))
        elif up and server_names is not None and not on_server:
            self.set_state("Gone from server", "warn", f"Uploaded {_date(up.get('uploaded_at', ''))}, "
                                                       "but the server no longer has this folder")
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
        if e.error:
            self.set_state("Error", "error", e.error)
        elif e.manifest is None:
            self.set_state("No manifest", "warn", "No JSON manifest found in this folder")
        elif in_library:
            self.set_state("In library", "accent", "This movie's package is in the local library")
        else:
            self.set_state("Live", "copy", e.manifest_url)


# ============================================================================ worker bridge
class _Signals(QObject):
    log = Signal(str)
    progress = Signal(str, float)            # package folder name, 0..1
    uploaded = Signal(str, object)           # package folder name, upload record
    failed = Signal(str, str)
    uploads_finished = Signal()
    server_listed = Signal(object, object)   # entries | None, error | None


class LibraryPage(QWidget):
    count_changed = Signal(int)

    def __init__(self, window):
        super().__init__()
        self.win = window
        self.packages: list[lib.Package] = []
        self.server: list[lib.ServerEntry] | None = None     # None = never checked
        self.server_checked_at: datetime | None = None
        self._rows: dict[str, tuple[QListWidgetItem, PackageRow]] = {}
        self._upload_queue: list[lib.Package] = []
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

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)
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
        self.local_count = _label("", "Muted")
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
        lb.addWidget(self.del_btn)
        lb.addWidget(self.pkg_folder_btn)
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
        self.server_count = _label("", "Muted")
        rh.addWidget(self.server_count)
        rh.addStretch(1)
        self.checked_lbl = _label("Not checked yet", "Faint")
        rh.addWidget(self.checked_lbl)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_server)
        rh.addWidget(self.refresh_btn)
        rl.addLayout(rh)
        self.server_stack = QStackedWidget()
        self.server_empty = _empty_state("Server not checked",
                                         "Press Refresh to list the movies on your Bunny.net storage zone. "
                                         "The list also refreshes after every upload.")
        self.server_stack.addWidget(self.server_empty)
        self.server_list = QListWidget()
        self.server_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.server_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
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
        sb.addWidget(self.copy_btn)
        sb.addWidget(self.open_btn)
        sb.addStretch(1)
        rl.addLayout(sb)
        split.addWidget(right)
        split.setSizes([640, 640])

        # ---------------------------------------------------------- activity log
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setFixedHeight(110)
        self.log_view.setPlaceholderText("Upload activity appears here")
        f = self.log_view.font()
        f.setFamily("Consolas")
        self.log_view.setFont(f)
        outer.addWidget(self.log_view)

        self.reload_local()

    # ------------------------------------------------------------------ helpers
    def log(self, msg: str):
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
        self.stop_btn.setEnabled(busy)
        has = self._selected_server() is not None and bool(self._selected_server().manifest_url)
        self.copy_btn.setEnabled(has)
        self.open_btn.setEnabled(has)
        self.refresh_btn.setEnabled(not self._listing)

    # ------------------------------------------------------------------ local packages
    def reload_local(self):
        selected = {p.name for p in self._selected_packages()}
        self.packages = lib.scan(self._settings().get("output_dir", ""))
        progress = {name: row.upload_progress for name, (_i, row) in self._rows.items()}
        self.local_list.clear()
        self._rows.clear()
        names = self._server_names()
        for p in self.packages:
            row = PackageRow(p)
            row.upload_progress = progress.get(p.name)
            row.refresh(names)
            item = QListWidgetItem()
            item.setSizeHint(QSize(100, _Row.HEIGHT))
            self.local_list.addItem(item)
            self.local_list.setItemWidget(item, row)
            self._rows[p.name] = (item, row)
            if p.name in selected:
                item.setSelected(True)
        n = len(self.packages)
        total = sum(p.size_bytes() for p in self.packages)
        self.local_count.setText(f"{n} movie{'s' if n != 1 else ''} · {_size(total)}" if n else "")
        self.local_stack.setCurrentIndex(1 if n else 0)
        self.count_changed.emit(sum(1 for p in self.packages if not p.upload))
        self._update_buttons()

    def _refresh_rows(self):
        names = self._server_names()
        for _item, row in self._rows.values():
            row.refresh(names)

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
        names = self._server_names() or set()
        clash = [p for p in pkgs if p.name in names and not p.upload]
        if clash and QMessageBox.question(
                self, "Replace on server?",
                "These folders already exist on the server and will be overwritten:\n\n" +
                "\n".join(f"• {p.name}" for p in clash[:12])) != QMessageBox.StandardButton.Yes:
            return
        self._upload_queue = list(pkgs)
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
                                             lambda v, n=p.name: self.sig.progress.emit(n, v), self._cancel)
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

    def stop_uploads(self):
        if self._uploading():
            self._cancel.set()
            self.log("Stopping upload…")

    def _set_progress(self, name: str, p: float | None):
        entry = self._rows.get(name)
        if entry:
            entry[1].upload_progress = p
            entry[1].refresh(self._server_names())

    def _on_progress(self, name: str, p: float):
        entry = self._rows.get(name)
        if entry:
            entry[1].upload_progress = p
            entry[1].bar.setValue(int(p * 1000))
            entry[1].bar.show()
            entry[1].set_state(f"Uploading {p * 100:.0f}%", "accent")

    def _on_uploaded(self, name: str, rec: dict):
        self.log(f"✔ {name} is live: {rec.get('manifest_url')}")
        self._upload_queue = [p for p in self._upload_queue if p.name != name]
        self._set_progress(name, None)
        self.reload_local()
        self.refresh_server()             # check the server after every finished package

    def _on_failed(self, name: str, err: str):
        self.log(f"✘ {name}: {err}")
        self._upload_queue = [p for p in self._upload_queue if p.name != name]
        self._set_progress(name, None)
        entry = self._rows.get(name)
        if entry and err != "Cancelled":
            entry[1].set_state("Upload failed", "error", err)

    def _on_uploads_finished(self):
        self._upload_thread = None
        for p in self._upload_queue:     # never started (stopped)
            self._set_progress(p.name, None)
        self._upload_queue = []
        self._update_buttons()
        self.log("Uploads finished.")

    # ------------------------------------------------------------------ server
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
        if err:
            self.checked_lbl.setText("Check failed")
            self.log(f"Server check failed: {err}")
            if self.server is None:
                self.server_empty.desc.setText(f"Couldn't reach the server:\n{err}")
        else:
            self.server = entries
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
        local = {p.name for p in self.packages}
        sel = self._selected_server()
        self.server_list.clear()
        for e in self.server:
            item = QListWidgetItem()
            item.setSizeHint(QSize(100, _Row.HEIGHT))
            self.server_list.addItem(item)
            self.server_list.setItemWidget(item, ServerRow(e, e.folder in local))
            if sel and sel.folder == e.folder:
                item.setSelected(True)
        n = len(self.server)
        total = sum(e.size_bytes for e in self.server)
        self.server_count.setText(f"{n} movie{'s' if n != 1 else ''} · {_size(total)}" if n else "")
        if not n:
            self.server_empty.desc.setText("The storage zone has no movie folders under the base path yet.")
        self.server_stack.setCurrentIndex(1 if n else 0)

    def _copy_manifest(self):
        e = self._selected_server()
        if e and e.manifest_url:
            QGuiApplication.clipboard().setText(e.manifest_url)
            self.log(f"Copied {e.manifest_url}")

    def _open_manifest(self):
        e = self._selected_server()
        if e and e.manifest_url:
            QDesktopServices.openUrl(QUrl(e.manifest_url))
