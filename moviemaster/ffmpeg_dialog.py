"""Modal "Downloading ffmpeg…" dialog shared by the main window and the Settings dialog."""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QMessageBox, QProgressDialog, QWidget

from . import ffmpeg_setup
from .ffmpeg_tools import Cancelled


class _Relay(QObject):
    progress = Signal(float)
    message = Signal(str)
    finished = Signal(object)      # None on success, else an error string ("" = cancelled)


def download_ffmpeg(parent: QWidget, log=lambda m: None) -> bool:
    """Download ffmpeg + ffprobe into the per-user tools folder. Returns True on success."""
    dlg = QProgressDialog("Finding the latest ffmpeg build…", "Cancel", 0, 1000, parent)
    dlg.setWindowTitle("Downloading ffmpeg")
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumWidth(420)
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.setValue(0)

    cancel = threading.Event()
    relay = _Relay()
    result = {"err": None, "done": False}

    def on_progress(p: float):
        dlg.setValue(int(p * 1000))
        dlg.setLabelText(f"Downloading ffmpeg and ffprobe… {p * 100:.0f}%" if p < 0.9
                         else "Unpacking…")

    def on_finished(err):
        result["err"], result["done"] = err, True
        dlg.close()

    relay.progress.connect(on_progress)
    relay.message.connect(log)
    relay.finished.connect(on_finished)
    dlg.canceled.connect(cancel.set)

    def work():
        try:
            ffmpeg_setup.install(ffmpeg_setup.user_install_dir(), relay.progress.emit, cancel,
                                 relay.message.emit)
            relay.finished.emit(None)
        except Cancelled:
            relay.finished.emit("")
        except Exception as e:
            relay.finished.emit(str(e))

    threading.Thread(target=work, daemon=True, name="ffmpeg-download").start()
    dlg.exec()
    if not result["done"]:          # dialog closed by Cancel before the thread noticed
        cancel.set()
        return False
    if result["err"]:
        QMessageBox.warning(parent, "ffmpeg", f"Couldn't install ffmpeg:\n\n{result['err']}\n\n"
                            "You can also put ffmpeg.exe and ffprobe.exe next to the app, "
                            "or set their paths in Settings.")
        return False
    return result["err"] is None
