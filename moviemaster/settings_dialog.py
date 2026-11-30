"""Settings dialog: tools, presets, metadata, subtitles, bunny.net and the manifest template."""

from __future__ import annotations

import copy
import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit,
    QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from . import ffmpeg_tools as ff
from .config import BUNNY_REGIONS, DEFAULT_PRESETS, load_template_text, save_template_text
from .manifest import DEFAULT_TEMPLATE, describe_tokens, render_manifest


def _mono() -> QFont:
    f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    f.setPointSize(max(f.pointSize(), 9))
    return f


def _browse_row(edit: QLineEdit, pick) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(edit, 1)
    b = QPushButton("Browse…")
    b.clicked.connect(pick)
    lay.addWidget(b)
    return w


class SettingsDialog(QDialog):
    def __init__(self, settings: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(860, 640)
        self.s = copy.deepcopy(settings)
        self.presets = copy.deepcopy(self.s["presets"])
        self._current_preset = -1

        tabs = QTabWidget()
        tabs.addTab(self._general_tab(), "General")
        tabs.addTab(self._presets_tab(), "Encoding presets")
        tabs.addTab(self._metadata_tab(), "Metadata")
        tabs.addTab(self._bunny_tab(), "Bunny.net")
        tabs.addTab(self._manifest_tab(), "JSON manifest")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)

    # ------------------------------------------------------------------ General
    def _general_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.ffmpeg = QLineEdit(self.s.get("ffmpeg_path", ""))
        self.ffmpeg.setPlaceholderText("auto-detect (next to the app, then PATH)")
        self.ffprobe = QLineEdit(self.s.get("ffprobe_path", ""))
        self.ffprobe.setPlaceholderText("auto-detect (next to the app, then PATH)")
        exe_filter = "Executables (*.exe);;All files (*)"
        f.addRow("ffmpeg:", _browse_row(self.ffmpeg, lambda: self._pick_file(self.ffmpeg, exe_filter)))
        f.addRow("ffprobe:", _browse_row(self.ffprobe, lambda: self._pick_file(self.ffprobe, exe_filter)))
        self.tool_status = QLabel()
        self.tool_status.setWordWrap(True)
        detect = QPushButton("Check tools")
        detect.clicked.connect(self._check_tools)
        f.addRow(detect, self.tool_status)
        self._check_tools()

        self.output_dir = QLineEdit(self.s.get("output_dir", ""))
        f.addRow("Local output folder:", _browse_row(self.output_dir, self._pick_dir))
        self.auto_start = QCheckBox("Start processing as soon as files are dropped")
        self.auto_start.setChecked(self.s.get("auto_start", True))
        f.addRow("", self.auto_start)
        self.delete_local = QCheckBox("Delete local encoded video/subtitle files after a successful upload")
        self.delete_local.setChecked(self.s.get("delete_local_after_upload", False))
        f.addRow("", self.delete_local)

        f.addRow(QLabel("<b>Subtitles</b>"))
        self.extract_subs = QCheckBox("Extract embedded text subtitles (SRT/ASS/mov_text…) and convert to .vtt")
        self.extract_subs.setChecked(self.s.get("extract_subtitles", True))
        f.addRow("", self.extract_subs)
        self.sidecar_subs = QCheckBox("Also convert subtitle files next to the movie (Movie.en.srt, …)")
        self.sidecar_subs.setChecked(self.s.get("include_sidecar_subtitles", True))
        f.addRow("", self.sidecar_subs)
        note = QLabel("Image-based subtitles (Blu-ray PGS, DVD VobSub) can't become VTT without OCR and are skipped.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray")
        f.addRow("", note)
        return w

    def _pick_file(self, edit: QLineEdit, flt: str):
        path, _ = QFileDialog.getOpenFileName(self, "Select file", edit.text(), flt)
        if path:
            edit.setText(path)
            self._check_tools()

    def _pick_dir(self):
        path = QFileDialog.getExistingDirectory(self, "Select output folder", self.output_dir.text())
        if path:
            self.output_dir.setText(path)

    def _check_tools(self):
        a = ff.find_tool("ffmpeg", self.ffmpeg.text().strip())
        b = ff.find_tool("ffprobe", self.ffprobe.text().strip())
        ok = "<span style='color:green'>✔ {}</span>"
        bad = "<span style='color:#c00'>✘ {} not found</span>"
        self.tool_status.setText("<br>".join([
            ok.format(a) if a else bad.format("ffmpeg"),
            ok.format(b) if b else bad.format("ffprobe"),
        ]))

    # ------------------------------------------------------------------ Presets
    def _presets_tab(self) -> QWidget:
        w = QWidget()
        outer = QHBoxLayout(w)

        left = QVBoxLayout()
        self.preset_list = QListWidget()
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
        help_ = QLabel(
            "Each preset makes <b>two</b> versions of the movie. <i>ffmpeg arguments</i> go between "
            "<code>-i input</code> and the output file. Quote filter expressions that contain commas, "
            "e.g. <code>-vf \"scale=-2:'min(720,ih)'\"</code>.")
        help_.setWordWrap(True)
        right.addWidget(help_)
        self.v_edits = []
        for i in range(2):
            box = QGroupBox(f"Version {i + 1}")
            f = QFormLayout(box)
            label, suffix, ext = QLineEdit(), QLineEdit(), QLineEdit()
            args = QPlainTextEdit()
            args.setFont(_mono())
            args.setMinimumHeight(90)
            f.addRow("Label (shown in JSON):", label)
            f.addRow("File suffix:", suffix)
            f.addRow("Container extension:", ext)
            f.addRow("ffmpeg arguments:", args)
            right.addWidget(box)
            self.v_edits.append((label, suffix, ext, args))
        outer.addLayout(right, 3)

        self._refresh_preset_list(self.s.get("active_preset"))
        return w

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
            for label, suffix, ext, args in self.v_edits:
                versions.append({
                    "label": label.text().strip(),
                    "suffix": suffix.text().strip() or label.text().strip() or "v",
                    "extension": ext.text().strip().lstrip(".") or "mp4",
                    "args": " ".join(args.toPlainText().split()),
                })
            self.presets[i]["versions"] = versions

    def _preset_selected(self, row: int):
        self._store_current_preset()
        self._current_preset = row
        if not (0 <= row < len(self.presets)):
            return
        versions = self.presets[row]["versions"]
        for i, (label, suffix, ext, args) in enumerate(self.v_edits):
            v = versions[i] if i < len(versions) else {"label": "", "suffix": "", "extension": "mp4", "args": ""}
            label.setText(v.get("label", ""))
            suffix.setText(v.get("suffix", ""))
            ext.setText(v.get("extension", "mp4"))
            args.setPlainText(v.get("args", ""))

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
        self.provider = QComboBox()
        for key, text in (("tmdb", "TMDb - The Movie Database (Plex's source, includes IMDb IDs)"),
                          ("omdb", "OMDb - IMDb data"),
                          ("none", "None - title/year from the filename only")):
            self.provider.addItem(text, key)
        self.provider.setCurrentIndex(max(0, self.provider.findData(self.s.get("metadata_provider", "tmdb"))))
        f.addRow("Provider:", self.provider)
        self.tmdb_key = QLineEdit(self.s.get("tmdb_api_key", ""))
        self.tmdb_key.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        self.tmdb_key.setPlaceholderText("v3 API key or v4 read access token")
        f.addRow("TMDb API key:", self.tmdb_key)
        self.omdb_key = QLineEdit(self.s.get("omdb_api_key", ""))
        self.omdb_key.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        f.addRow("OMDb API key:", self.omdb_key)
        self.lang = QLineEdit(self.s.get("metadata_language", "en-US"))
        f.addRow("Language (TMDb):", self.lang)
        links = QLabel('Free keys: <a href="https://www.themoviedb.org/settings/api">themoviedb.org/settings/api</a>'
                       ' · <a href="https://www.omdbapi.com/apikey.aspx">omdbapi.com/apikey.aspx</a>')
        links.setOpenExternalLinks(True)
        f.addRow("", links)
        test = QPushButton("Test lookup…")
        test.clicked.connect(self._test_metadata)
        f.addRow("", test)
        return w

    def _test_metadata(self):
        from . import metadata as md
        text, ok = QInputDialog.getText(self, "Test lookup", "Movie title (optionally with year):",
                                        text="The Matrix 1999")
        if not ok or not text.strip():
            return
        guess = md.parse_filename(text.strip() + ".mkv")
        try:
            meta = md.lookup(self._collect(), guess["title"], guess["year"], guess["imdb_id"])
            QMessageBox.information(self, "Metadata", json.dumps(meta, indent=2, ensure_ascii=False)[:3000])
        except Exception as e:
            QMessageBox.warning(self, "Metadata", str(e))

    # ------------------------------------------------------------------ Bunny
    def _bunny_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.zone = QLineEdit(self.s.get("bunny_storage_zone", ""))
        f.addRow("Storage zone name:", self.zone)
        self.zone_pw = QLineEdit(self.s.get("bunny_storage_password", ""))
        self.zone_pw.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        self.zone_pw.setPlaceholderText("Storage zone → FTP & API Access → Password")
        f.addRow("Storage password:", self.zone_pw)
        self.region = QComboBox()
        self.region.addItems(list(BUNNY_REGIONS))
        self.region.setCurrentText(self.s.get("bunny_region", next(iter(BUNNY_REGIONS))))
        f.addRow("Primary region:", self.region)
        self.cdn = QLineEdit(self.s.get("bunny_cdn_hostname", ""))
        self.cdn.setPlaceholderText("yourzone.b-cdn.net  (pull zone linked to this storage zone)")
        f.addRow("CDN hostname:", self.cdn)
        self.base_path = QLineEdit(self.s.get("bunny_base_path", "movies"))
        f.addRow("Base folder in zone:", self.base_path)
        self.folder_tpl = QLineEdit(self.s.get("folder_template", "{title} ({year})"))
        f.addRow("Movie folder name:", self.folder_tpl)
        self.file_tpl = QLineEdit(self.s.get("file_template", "{slug}-{suffix}"))
        f.addRow("Video file name:", self.file_tpl)
        self.manifest_name = QLineEdit(self.s.get("manifest_filename", "movie.json"))
        f.addRow("JSON file name:", self.manifest_name)
        hint = QLabel("Name placeholders: {title} {year} {slug} {imdb_id} {tmdb_id}; video names also {suffix} {label}.\n"
                      "Result: https://<CDN hostname>/<base folder>/<movie folder>/<file>")
        hint.setStyleSheet("color: gray")
        hint.setWordWrap(True)
        f.addRow("", hint)
        test = QPushButton("Test connection")
        test.clicked.connect(self._test_bunny)
        f.addRow("", test)
        return w

    def _test_bunny(self):
        from .bunny import BunnyStorage
        try:
            QMessageBox.information(self, "Bunny.net", BunnyStorage(self._collect()).test_connection())
        except Exception as e:
            QMessageBox.warning(self, "Bunny.net", str(e))

    # ------------------------------------------------------------------ Manifest
    def _manifest_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        left = QVBoxLayout()
        self.template = QPlainTextEdit(load_template_text())
        self.template.setFont(_mono())
        self.template.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        left.addWidget(self.template, 1)
        row = QHBoxLayout()
        for text, fn in (("Validate / preview", self._preview_template), ("Reset to default", self._reset_template)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        left.addLayout(row)
        lay.addLayout(left, 3)
        tokens = QLabel(describe_tokens())
        tokens.setFont(_mono())
        tokens.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        tokens.setAlignment(Qt.AlignmentFlag.AlignTop)
        tokens.setWordWrap(True)
        lay.addWidget(tokens, 2)
        return w

    def _preview_template(self):
        sample = {
            "title": "Sample Movie", "original_title": "Sample Movie", "year": 2024, "slug": "sample-movie-2024",
            "imdb_id": "tt0000000", "tmdb_id": 123, "overview": "Overview…", "tagline": "", "genres": ["Drama"],
            "rating": 7.5, "content_rating": "PG-13", "release_date": "2024-01-01", "director": "Jane Doe",
            "cast": ["A", "B"], "poster_url": "https://…/poster.jpg", "backdrop_url": "",
            "runtime_seconds": 6753.12, "runtime_minutes": 113, "runtime_hms": "01:52:33",
            "video_1_url": "https://cdn/…/sample-1080p.mp4", "video_1_label": "1080p", "video_1_size": 1,
            "video_1_width": 1920, "video_1_height": 1080, "video_1_filename": "sample-1080p.mp4",
            "video_2_url": "https://cdn/…/sample-720p.mp4", "video_2_label": "720p", "video_2_size": 1,
            "video_2_width": 1280, "video_2_height": 720, "video_2_filename": "sample-720p.mp4",
            "videos": [], "subtitles": [{"language": "eng", "label": "English", "url": "https://cdn/…/x.eng.vtt",
                                         "filename": "x.eng.vtt", "default": True, "forced": False}],
            "subtitle_urls": ["https://cdn/…/x.eng.vtt"], "folder_url": "https://cdn/…/",
            "manifest_url": "https://cdn/…/movie.json", "remote_folder": "movies/Sample Movie (2024)",
            "source_filename": "Sample.Movie.2024.mkv", "generated_at": "2024-01-01T00:00:00+00:00",
        }
        try:
            out = render_manifest(self.template.toPlainText(), sample)
        except ValueError as e:
            QMessageBox.warning(self, "Manifest template", str(e))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Preview (sample values)")
        dlg.resize(600, 600)
        v = QVBoxLayout(dlg)
        t = QPlainTextEdit(json.dumps(out, indent=2, ensure_ascii=False))
        t.setReadOnly(True)
        t.setFont(_mono())
        v.addWidget(t)
        dlg.exec()

    def _reset_template(self):
        if QMessageBox.question(self, "Reset", "Replace the template with the built-in default?") == \
                QMessageBox.StandardButton.Yes:
            self.template.setPlainText(DEFAULT_TEMPLATE)

    # ------------------------------------------------------------------ Save
    def _collect(self) -> dict:
        self._store_current_preset()
        s = self.s
        s.update({
            "ffmpeg_path": self.ffmpeg.text().strip(),
            "ffprobe_path": self.ffprobe.text().strip(),
            "output_dir": self.output_dir.text().strip(),
            "auto_start": self.auto_start.isChecked(),
            "delete_local_after_upload": self.delete_local.isChecked(),
            "extract_subtitles": self.extract_subs.isChecked(),
            "include_sidecar_subtitles": self.sidecar_subs.isChecked(),
            "presets": copy.deepcopy(self.presets),
            "metadata_provider": self.provider.currentData(),
            "tmdb_api_key": self.tmdb_key.text().strip(),
            "omdb_api_key": self.omdb_key.text().strip(),
            "metadata_language": self.lang.text().strip() or "en-US",
            "bunny_storage_zone": self.zone.text().strip(),
            "bunny_storage_password": self.zone_pw.text().strip(),
            "bunny_region": self.region.currentText(),
            "bunny_cdn_hostname": self.cdn.text().strip(),
            "bunny_base_path": self.base_path.text().strip().strip("/"),
            "folder_template": self.folder_tpl.text().strip() or "{title} ({year})",
            "file_template": self.file_tpl.text().strip() or "{slug}-{suffix}",
            "manifest_filename": self.manifest_name.text().strip() or "movie.json",
        })
        if s.get("active_preset") not in {p["name"] for p in self.presets}:
            s["active_preset"] = self.presets[0]["name"]
        return s

    def _save(self):
        try:
            render_manifest(self.template.toPlainText(), {})
        except ValueError as e:
            QMessageBox.warning(self, "Manifest template", f"{e}\n\nFix the JSON before saving.")
            return
        self.result_settings = self._collect()
        save_template_text(self.template.toPlainText())
        self.accept()
