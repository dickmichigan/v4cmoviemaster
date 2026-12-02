"""Modal download/setup dialogs shared by the main window and the Settings dialog:
ffmpeg, Tesseract OCR, and OCR language files."""

from __future__ import annotations

import threading
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QLabel, QMessageBox, QProgressDialog, QVBoxLayout,
    QWidget,
)

from . import desktop, ffmpeg_setup
from .ffmpeg_tools import Cancelled


def _manual_install(parent: QWidget, tool: str, title: str) -> bool:
    """The one-click installers fetch Windows builds: elsewhere, say how to get the tool instead."""
    QMessageBox.information(parent, title, f"{desktop.install_hint(tool)}\n\n"
                            "The app finds it on the PATH automatically.")
    return False


class _Relay(QObject):
    progress = Signal(float, str)
    message = Signal(str)
    finished = Signal(object)      # None on success, else an error string ("" = cancelled)


def run_task(parent: QWidget, title: str, first_text: str,
             task: Callable[[Callable[[float, str], None], threading.Event, Callable[[str], None]], None],
             log: Callable[[str], None] = lambda m: None) -> tuple[bool, str | None]:
    """Run ``task(progress, cancel, log)`` in a thread behind a modal progress dialog.

    ``progress(fraction, text)``: fraction < 0 shows a busy (indeterminate) bar.
    Returns (ok, error message or None).
    """
    dlg = QProgressDialog(first_text, "Cancel", 0, 1000, parent)
    dlg.setWindowTitle(title)
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumWidth(440)
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.setValue(0)

    cancel = threading.Event()
    relay = _Relay()
    result = {"err": None, "done": False}

    def on_progress(p: float, text: str):
        if p < 0:
            dlg.setRange(0, 0)                 # busy
        else:
            if dlg.maximum() == 0:
                dlg.setRange(0, 1000)
            dlg.setValue(int(p * 1000))
        if text:
            dlg.setLabelText(text)

    def on_finished(err):
        result["err"], result["done"] = err, True
        dlg.close()

    relay.progress.connect(on_progress)
    relay.message.connect(log)
    relay.finished.connect(on_finished)
    dlg.canceled.connect(cancel.set)

    def work():
        try:
            task(lambda p, t="": relay.progress.emit(p, t), cancel, relay.message.emit)
            relay.finished.emit(None)
        except Cancelled:
            relay.finished.emit("")
        except Exception as e:
            relay.finished.emit(str(e))

    threading.Thread(target=work, daemon=True, name=title).start()
    dlg.exec()
    if not result["done"]:          # closed by Cancel before the thread noticed
        cancel.set()
        return False, ""
    return result["err"] is None, result["err"]


# ============================================================================ ffmpeg
def download_ffmpeg(parent: QWidget, log=lambda m: None) -> bool:
    """Download ffmpeg + ffprobe into the per-user tools folder. Returns True on success."""
    if not desktop.can_auto_install():
        return _manual_install(parent, "ffmpeg", "Install ffmpeg")
    def task(progress, cancel, tlog):
        ffmpeg_setup.install(
            ffmpeg_setup.user_install_dir(),
            lambda p: progress(p, f"Downloading ffmpeg and ffprobe… {p * 100:.0f}%" if p < 0.9 else "Unpacking…"),
            cancel, tlog)

    ok, err = run_task(parent, "Downloading ffmpeg", "Finding the latest ffmpeg build…", task, log)
    if err:
        QMessageBox.warning(parent, "ffmpeg", f"Couldn't install ffmpeg:\n\n{err}\n\n"
                            "You can also put ffmpeg.exe and ffprobe.exe next to the app, "
                            "or set their paths in Settings.")
    return ok


# ============================================================================ Tesseract
def install_tesseract(parent: QWidget, log=lambda m: None, ask: bool = True) -> bool:
    """Download and set up Tesseract OCR. Returns True on success."""
    from . import tesseract_setup as ts
    if not desktop.can_auto_install():
        return _manual_install(parent, "tesseract", "Install Tesseract OCR")
    if ask:
        box = QMessageBox(parent)
        box.setWindowTitle("Install subtitle OCR")
        box.setStyleSheet("QLabel { min-width: 400px; }")
        box.setText("<b>Install Tesseract OCR?</b>")
        box.setInformativeText(
            "Tesseract reads picture-based subtitles (Blu-ray PGS, DVD VobSub) so they can be turned into "
            ".vtt text. It's about 50 MB to download and is unpacked just for this app (no setup wizard, "
            "nothing installed system-wide), with English included. Other languages are downloaded "
            "automatically when a subtitle needs them.")
        go = box.addButton("Install", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not go:
            return False

    def task(progress, cancel, tlog):
        ts.install(lambda p: progress(-1 if 0.82 <= p < 1 else p,
                                      "Unpacking Tesseract…" if p >= 0.82
                                      else f"Downloading Tesseract… {p / 0.8 * 100:.0f}%"),
                   cancel, tlog)

    ok, err = run_task(parent, "Installing Tesseract OCR", "Finding the latest Tesseract build…", task, log)
    if err:
        QMessageBox.warning(parent, "Tesseract OCR",
                            f"Couldn't install Tesseract:\n\n{err}\n\nYou can also install it yourself from "
                            "github.com/UB-Mannheim/tesseract/wiki and the app will find it.")
    return ok


class LanguagePicker(QDialog):
    def __init__(self, parent: QWidget, installed: set[str]):
        super().__init__(parent)
        from .tesseract_setup import COMMON_LANGUAGES
        self.setWindowTitle("Add OCR languages")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        hint = QLabel("Tick the subtitle languages to download (about 1-4 MB each). Missing languages are "
                      "also downloaded automatically when a subtitle track needs one.")
        hint.setWordWrap(True)
        hint.setObjectName("Muted")
        lay.addWidget(hint)
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(6)
        self.boxes = {}
        for i, (code, name) in enumerate(COMMON_LANGUAGES):
            cb = QCheckBox(f"{name}  ({code})" + ("  ✓" if code in installed else ""))
            if code in installed:
                cb.setChecked(True)
                cb.setEnabled(False)
            self.boxes[code] = cb
            grid.addWidget(cb, i // 3, i % 3)
        lay.addLayout(grid)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Download")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def chosen(self) -> list[str]:
        return [c for c, cb in self.boxes.items() if cb.isEnabled() and cb.isChecked()]


def add_ocr_languages(parent: QWidget, tesseract: str, log=lambda m: None) -> bool:
    from . import bitmap_subs as bs
    from . import tesseract_setup as ts
    if not desktop.can_auto_install():
        QMessageBox.information(parent, "OCR languages",
                                "Install the language packs with your package manager, e.g. "
                                "tesseract-ocr-fra (apt) or tesseract-langpack-fra (dnf).")
        return False
    if not ts.can_add_languages(tesseract):
        QMessageBox.information(parent, "OCR languages",
                                "This Tesseract's language folder can't be written to (it's probably in "
                                "Program Files). Use Install/update Tesseract to set up the app's own copy, "
                                "or add languages with the Tesseract installer.")
        return False
    picker = LanguagePicker(parent, bs.tesseract_languages(tesseract))
    if not picker.exec() or not picker.chosen():
        return False
    langs = picker.chosen()

    def task(progress, cancel, tlog):
        for i, lang in enumerate(langs):
            ts.download_language(tesseract, lang, tlog,
                                 lambda p, i=i, lang=lang: progress((i + p) / len(langs),
                                                                    f"Downloading {lang} ({i + 1}/{len(langs)})…"),
                                 cancel)

    ok, err = run_task(parent, "Adding OCR languages", "Starting…", task, log)
    if err:
        QMessageBox.warning(parent, "OCR languages", f"Couldn't add every language:\n\n{err}")
    return ok
