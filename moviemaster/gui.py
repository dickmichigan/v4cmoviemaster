"""Main window: drop zone, job queue, progress and log."""

from __future__ import annotations

import os
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import APP_NAME, __version__
from . import ffmpeg_tools as ff
from .config import load_settings, save_settings
from .pipeline import Job, Reporter, process
from .settings_dialog import SettingsDialog

VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".mov", ".avi", ".wmv", ".ts", ".m2ts", ".webm", ".mpg", ".mpeg", ".flv"}
COL_FILE, COL_TITLE, COL_YEAR, COL_STATUS, COL_PROGRESS, COL_RESULT = range(6)


class DropZone(QFrame):
    files_dropped = Signal(list)
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setMinimumHeight(130)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QVBoxLayout(self)
        self.label = QLabel("<div style='font-size:18px'><b>Drop movie files here</b></div>"
                            "<div>or click to browse · mkv, mp4, mov, avi, m2ts…</div>")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.label)
        self._set_style(False)

    def _set_style(self, hover: bool):
        self.setStyleSheet(
            "DropZone { border: 2px dashed %s; border-radius: 10px; background: %s; }"
            % (("#2d8cf0", "rgba(45,140,240,0.12)") if hover else ("#888", "transparent")))

    def mousePressEvent(self, e):
        self.clicked.emit()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._set_style(True)

    def dragLeaveEvent(self, e):
        self._set_style(False)

    def dropEvent(self, e):
        self._set_style(False)
        paths = []
        for url in e.mimeData().urls():
            p = Path(url.toLocalFile())
            if p.is_dir():
                paths += [str(f) for f in sorted(p.rglob("*")) if f.suffix.lower() in VIDEO_EXTS]
            elif p.suffix.lower() in VIDEO_EXTS:
                paths.append(str(p))
        if paths:
            self.files_dropped.emit(paths)
        e.acceptProposedAction()


class Worker(QObject):
    log = Signal(str)
    stage = Signal(object, str, float)
    job_done = Signal(object, dict)
    job_failed = Signal(object, str)
    finished = Signal()

    def __init__(self, next_job, get_settings):
        super().__init__()
        self._next_job = next_job
        self._get_settings = get_settings
        self.cancel = threading.Event()

    def run(self):
        while True:
            job = self._next_job()
            if job is None:
                break
            self.cancel.clear()
            last = {"s": None, "p": -1.0}

            def on_stage(status: str, p: float, job=job):
                if status != last["s"] or p - last["p"] >= 0.002 or p >= 1.0:
                    last["s"], last["p"] = status, p
                    self.stage.emit(job, status, p)

            rep = Reporter(log=lambda m: self.log.emit(m), stage=on_stage)
            self.log.emit(f"━━ {Path(job.path).name}")
            try:
                result = process(job, self._get_settings(), rep, self.cancel)
                self.job_done.emit(job, result)
            except ff.Cancelled:
                self.job_failed.emit(job, "Cancelled")
            except Exception as e:  # report everything; keep the queue going
                self.log.emit(traceback.format_exc().rstrip())
                self.job_failed.emit(job, str(e))
        self.finished.emit()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1100, 720)
        self.settings = load_settings()
        self.jobs: list[Job] = []
        self._lock = threading.Lock()
        self.thread: QThread | None = None
        self.worker: Worker | None = None

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        top = QHBoxLayout()
        top.addWidget(QLabel("Preset:"))
        self.preset_combo = QComboBox()
        self.preset_combo.setMinimumWidth(320)
        self.preset_combo.currentTextChanged.connect(self._preset_changed)
        top.addWidget(self.preset_combo)
        top.addStretch(1)
        self.tools_label = QLabel()
        top.addWidget(self.tools_label)
        settings_btn = QPushButton("⚙ Settings")
        settings_btn.clicked.connect(self.open_settings)
        top.addWidget(settings_btn)
        root.addLayout(top)

        self.drop = DropZone()
        self.drop.files_dropped.connect(self.add_files)
        self.drop.clicked.connect(self.browse)
        root.addWidget(self.drop)

        split = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["File", "Search title", "Year", "Status", "Progress", "Manifest URL"])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(COL_FILE, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(COL_TITLE, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(COL_RESULT, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(COL_FILE, 240)
        self.table.setColumnWidth(COL_TITLE, 200)
        self.table.setColumnWidth(COL_YEAR, 60)
        self.table.setColumnWidth(COL_STATUS, 220)
        self.table.setColumnWidth(COL_PROGRESS, 140)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self._item_changed)
        self.table.cellDoubleClicked.connect(self._open_result)
        split.addWidget(self.table)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        split.addWidget(self.log_view)
        split.setSizes([320, 260])
        root.addWidget(split, 1)

        btns = QHBoxLayout()
        self.start_btn = QPushButton("▶ Start")
        self.start_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton("■ Cancel current")
        self.cancel_btn.clicked.connect(self.cancel_current)
        self.cancel_btn.setEnabled(False)
        remove_btn = QPushButton("Remove selected")
        remove_btn.clicked.connect(self.remove_selected)
        clear_btn = QPushButton("Clear finished")
        clear_btn.clicked.connect(self.clear_finished)
        retry_btn = QPushButton("Retry failed")
        retry_btn.clicked.connect(self.retry_failed)
        copy_btn = QPushButton("Copy manifest URL")
        copy_btn.clicked.connect(self.copy_url)
        folder_btn = QPushButton("Open output folder")
        folder_btn.clicked.connect(self.open_output)
        for b in (self.start_btn, self.cancel_btn, remove_btn, retry_btn, clear_btn):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(copy_btn)
        btns.addWidget(folder_btn)
        root.addLayout(btns)

        self._reload_presets()
        self._update_tools_label()
        self.log("Ready. Drop movie files above. Configure Bunny.net and metadata keys in Settings first.")

    # ------------------------------------------------------------------ helpers
    def log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        for line in msg.splitlines() or [""]:
            self.log_view.appendPlainText(f"[{ts}] {line}")

    def _update_tools_label(self):
        ok = ff.find_tool("ffmpeg", self.settings.get("ffmpeg_path", "")) and \
            ff.find_tool("ffprobe", self.settings.get("ffprobe_path", ""))
        self.tools_label.setText("ffmpeg ✔" if ok else "<span style='color:#c00'>ffmpeg not found</span>")

    def _reload_presets(self):
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItems([p["name"] for p in self.settings["presets"]])
        self.preset_combo.setCurrentText(self.settings.get("active_preset", ""))
        self.preset_combo.blockSignals(False)

    def _preset_changed(self, name: str):
        if name:
            self.settings["active_preset"] = name
            save_settings(self.settings)

    def _row_of(self, job: Job) -> int:
        try:
            return self.jobs.index(job)
        except ValueError:
            return -1

    def _set_cell(self, row: int, col: int, text: str, editable=False):
        self.table.blockSignals(True)
        item = self.table.item(row, col)
        if item is None:
            item = QTableWidgetItem()
            self.table.setItem(row, col, item)
        item.setText(text)
        flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        if editable:
            flags |= Qt.ItemFlag.ItemIsEditable
        item.setFlags(flags)
        self.table.blockSignals(False)

    def _render_row(self, row: int):
        job = self.jobs[row]
        editable = job.status == "Queued"
        self._set_cell(row, COL_FILE, Path(job.path).name)
        self.table.item(row, COL_FILE).setToolTip(job.path)
        self._set_cell(row, COL_TITLE, job.search_title, editable)
        self._set_cell(row, COL_YEAR, str(job.search_year or ""), editable)
        self._set_cell(row, COL_STATUS, job.status)
        bar = self.table.cellWidget(row, COL_PROGRESS)
        if bar is None:
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setTextVisible(True)
            self.table.setCellWidget(row, COL_PROGRESS, bar)
        bar.setValue(int(job.progress * 1000))
        bar.setFormat(f"{job.progress * 100:.1f}%")
        url = (job.result or {}).get("manifest_url", "") if job.result else (job.error or "")
        self._set_cell(row, COL_RESULT, url)
        self.table.item(row, COL_RESULT).setToolTip(url)

    def _rebuild_table(self):
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.jobs))
        for r in range(len(self.jobs)):
            self._render_row(r)

    def _item_changed(self, item: QTableWidgetItem):
        row = item.row()
        if not (0 <= row < len(self.jobs)):
            return
        job = self.jobs[row]
        if item.column() == COL_TITLE:
            job.search_title = item.text().strip()
            job.imdb_hint = None
        elif item.column() == COL_YEAR:
            t = item.text().strip()
            job.search_year = int(t) if t.isdigit() else None

    # ------------------------------------------------------------------ queue
    def browse(self):
        exts = " ".join(f"*{e}" for e in sorted(VIDEO_EXTS))
        paths, _ = QFileDialog.getOpenFileNames(self, "Select movie files", "", f"Video files ({exts});;All files (*)")
        if paths:
            self.add_files(paths)

    def add_files(self, paths: list[str]):
        with self._lock:
            existing = {j.path for j in self.jobs if j.status == "Queued"}
            for p in paths:
                if p in existing:
                    continue
                job = Job(p, self.preset_combo.currentText())
                self.jobs.append(job)
                self.log(f"Queued {Path(p).name} → search \"{job.search_title}\" ({job.search_year or 'no year'}) "
                         f"with preset \"{job.preset_name}\"")
        self._rebuild_table()
        if self.settings.get("auto_start", True):
            self.start()

    def _next_job(self) -> Job | None:
        with self._lock:
            for j in self.jobs:
                if j.status == "Queued":
                    j.status = "Starting"
                    return j
        return None

    def start(self):
        if self.thread is not None:
            return
        if not any(j.status == "Queued" for j in self.jobs):
            return
        # Commit any in-progress cell edit.
        self.table.setCurrentItem(None)
        self.thread = QThread()
        self.worker = Worker(self._next_job, lambda: dict(self.settings))
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.log.connect(self.log)
        self.worker.stage.connect(self._on_stage)
        self.worker.job_done.connect(self._on_done)
        self.worker.job_failed.connect(self._on_failed)
        self.worker.finished.connect(self._on_worker_finished)
        self.thread.start()
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)

    def cancel_current(self):
        if self.worker:
            self.worker.cancel.set()
            self.log("Cancelling…")

    def _on_stage(self, job: Job, status: str, p: float):
        job.status, job.progress = status, p
        row = self._row_of(job)
        if row >= 0:
            self._render_row(row)

    def _on_done(self, job: Job, result: dict):
        job.status, job.progress, job.result = "✔ Done", 1.0, result
        self.log(f"✔ {result['title']} ({result['year']}) → {result['manifest_url']}")
        row = self._row_of(job)
        if row >= 0:
            self._render_row(row)

    def _on_failed(self, job: Job, err: str):
        job.status = "Cancelled" if err == "Cancelled" else "✘ Failed"
        job.error = err
        self.log(f"✘ {Path(job.path).name}: {err}")
        row = self._row_of(job)
        if row >= 0:
            self._render_row(row)

    def _on_worker_finished(self):
        if self.thread:
            self.thread.quit()
            self.thread.wait()
        self.thread = None
        self.worker = None
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        # Files may have been dropped with auto-start off, or retried meanwhile.
        if self.settings.get("auto_start", True) and any(j.status == "Queued" for j in self.jobs):
            self.start()

    def remove_selected(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        with self._lock:
            for r in rows:
                if self.jobs[r].status in ("Queued", "✔ Done", "✘ Failed", "Cancelled"):
                    del self.jobs[r]
        self._rebuild_table()

    def clear_finished(self):
        with self._lock:
            self.jobs = [j for j in self.jobs if j.status not in ("✔ Done", "✘ Failed", "Cancelled")]
        self._rebuild_table()

    def retry_failed(self):
        with self._lock:
            for j in self.jobs:
                if j.status in ("✘ Failed", "Cancelled"):
                    j.status, j.progress, j.error = "Queued", 0.0, None
        self._rebuild_table()
        self.start()

    def _selected_job(self) -> Job | None:
        rows = {i.row() for i in self.table.selectedIndexes()}
        return self.jobs[min(rows)] if rows else None

    def copy_url(self):
        job = self._selected_job()
        if job and job.result:
            QGuiApplication.clipboard().setText(job.result["manifest_url"])
            self.statusBar().showMessage("Manifest URL copied", 3000)

    def _open_result(self, row: int, col: int):
        job = self.jobs[row]
        if col == COL_RESULT and job.result:
            QDesktopServices.openUrl(QUrl(job.result["manifest_url"]))
        elif job.result:
            self._open_folder(job.result["folder"])

    def open_output(self):
        job = self._selected_job()
        folder = job.result["folder"] if job and job.result else self.settings.get("output_dir", "")
        self._open_folder(folder)

    @staticmethod
    def _open_folder(folder: str):
        if not folder:
            return
        Path(folder).mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(folder)  # type: ignore[attr-defined]
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    # ------------------------------------------------------------------ settings
    def open_settings(self):
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec():
            self.settings = dlg.result_settings
            save_settings(self.settings)
            self._reload_presets()
            self._update_tools_label()
            self.log("Settings saved.")

    def closeEvent(self, e):
        if self.thread is not None:
            if QMessageBox.question(self, APP_NAME, "A job is running. Cancel it and quit?") != \
                    QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            with self._lock:
                for j in self.jobs:
                    if j.status == "Queued":
                        j.status = "Cancelled"
            self.cancel_current()
            self.thread.quit()
            self.thread.wait(5000)
        e.accept()


def main():
    if sys.platform == "win32":
        try:  # own taskbar icon/grouping instead of python.exe's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("V4C.MovieMaster")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    w = MainWindow()
    w.show()
    # Files passed on the command line (e.g. dropped onto the .exe icon).
    args = [a for a in sys.argv[1:] if Path(a).exists()]
    if args:
        w.add_files(args)
    sys.exit(app.exec())
