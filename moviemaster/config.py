"""Settings storage.

Settings live in a JSON file in the per-user app-data folder
(%APPDATA%\\V4CMovieMaster on Windows, ~/.config/V4CMovieMaster elsewhere).
The JSON manifest template lives next to it as ``manifest_template.json`` so it
can be edited in the app or in any text editor.
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

from .manifest import DEFAULT_TEMPLATE, LEGACY_DEFAULT_TEMPLATES


def app_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / "V4CMovieMaster"
    d.mkdir(parents=True, exist_ok=True)
    return d


def clear_local_data() -> list[str]:
    """Delete everything the app saved in its app-data folder (settings, saved logins and themes, the
    manifest template, downloaded subtitles): back to a fresh install. Encoded movies (in the output
    folder), the server, and the downloaded ffmpeg / Tesseract (kept elsewhere) are not touched.
    Returns what was removed."""
    import shutil
    d = app_data_dir()
    if d.name != "V4CMovieMaster":                     # never anything but the app's own folder
        raise RuntimeError(f"Refusing to clear {d}")
    removed = []
    for child in d.iterdir():
        try:
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
            removed.append(child.name)
        except OSError:
            pass
    return removed


SETTINGS_PATH = app_data_dir() / "settings.json"
TEMPLATE_PATH = app_data_dir() / "manifest_template.json"


# ---------------------------------------------------------------------------
# Encoding presets. Each preset produces exactly two versions of the movie.
# Output rules are fixed: .mp4, H.264 (8-bit 4:2:0, constant frame rate), AAC.
# Every source is re-encoded (never stream-copied), so results are consistent.
#   1080p: 3200k video + 192k audio = 3392 kbps ~= 2.84 GiB per 2 h (two-pass)
#   720p:  1600k video + 128k audio = 1728 kbps ~= 1.45 GiB per 2 h
# ---------------------------------------------------------------------------
REMOVED_VERSION_KEYS = ("allow_copy", "max_total_kbps",   # stream-copy feature, removed
                        "x264_preset")                       # now the Encode tab's "Slow encoding" box


def _version(label, w, h, vk, ak, encoder="libx264", rf=None):
    return {
        "label": label, "suffix": label,
        "max_width": w, "max_height": h,
        "encoder": encoder, "two_pass": True,
        # "vbr": the video bitrate below; "cq": Constant Quality at this RF (x264 CRF / NVENC CQ, one pass)
        "rate_mode": "cq" if rf else "vbr", "rf": rf or 22,
        "video_bitrate_kbps": vk, "audio_bitrate_kbps": ak,
        "audio_channels": 0,        # 0 = match the source (up to 5.1), never upmixed
        "extra_video_args": "",
    }


BASIC_PRESET = "Basic - one 1080p stream, stereo, no subtitles (x264)"
CQ_PRESET = "1080p + 720p - Constant Quality RF 23 (x264)"


def _basic_version():
    v = _version("1080p", 1920, 1080, 2400, 128)
    v["audio_channels"] = 2              # stereo
    return v


DEFAULT_PRESETS = [
    {"name": "1080p + 720p - x264 two-pass (CPU)",
     "versions": [_version("1080p", 1920, 1080, 3200, 192),
                  _version("720p", 1280, 720, 1600, 128)]},
    {"name": "1080p + 720p - NVENC two-pass (NVIDIA GPU)",
     "versions": [_version("1080p", 1920, 1080, 3200, 192, "h264_nvenc"),
                  _version("720p", 1280, 720, 1600, 128, "h264_nvenc")]},
    # one video + stereo audio stream, no subtitle tracks (and no OpenSubtitles lookups)
    {"name": BASIC_PRESET, "subtitles": False, "versions": [_basic_version()]},
    # the same look all through the movie at RF 23; the file size follows the movie (the bitrates are
    # only used for a rough guess). Fast and Turbo still run on NVENC (its CQ) when they can.
    {"name": CQ_PRESET,
     "versions": [_version("1080p", 1920, 1080, 3200, 192, rf=23),
                  _version("720p", 1280, 720, 1600, 128, rf=23)]},
]


def preset_has_subtitles(settings: dict, name: str | None) -> bool:
    """Does this preset make subtitle tracks? (The Basic preset doesn't.)"""
    return get_preset(settings, name).get("subtitles", True) is not False

# Bunny storage regions -> storage API hostname.
BUNNY_REGIONS = {
    "Falkenstein (DE) - default": "storage.bunnycdn.com",
    "London (UK)": "uk.storage.bunnycdn.com",
    "Stockholm (SE)": "se.storage.bunnycdn.com",
    "New York (US)": "ny.storage.bunnycdn.com",
    "Los Angeles (US)": "la.storage.bunnycdn.com",
    "Singapore (SG)": "sg.storage.bunnycdn.com",
    "Sydney (AU)": "syd.storage.bunnycdn.com",
    "Sao Paulo (BR)": "br.storage.bunnycdn.com",
    "Johannesburg (ZA)": "jh.storage.bunnycdn.com",
}

DEFAULT_SETTINGS = {
    # tools
    "ffmpeg_path": "",   # empty = auto-detect (next to the .exe, then PATH)
    "ffprobe_path": "",
    # output
    "output_dir": str(Path.home() / "Videos" / "V4CMovieMaster"),
    "delete_local_after_upload": False,
    "clear_trash_on_close": False,     # delete the Trash Cache's files (this PC only) when the app closes
    "trash_auto_clear": 3,             # clear the Trash Cache when a finished movie makes it more than this (0 = never)
    "gpu_acceleration": True,          # Fast and Turbo encode with NVENC when the PC has an NVIDIA GPU
    "speed_in_megabytes": False,       # upload speed on the Library cards: Mbps (False) or MB/s
    "duplicate_encode": "ask",         # an encoded movie already exists: ask / cancel / overwrite / copy
    "duplicate_upload": "ask",         # a movie's folder is already on the server: the same choices
    "max_auto_subtitles": 3,           # subtitle tracks a new movie gets automatically (the best ones)
    "update_on_launch": True,          # Settings → Updates: install a new version as the app starts (when idle)
    "notify_updates": True,            # badge on the Settings tab when an update is waiting (never a popup)
    "update_pending": {},              # {"sha", "version"}: newest commit found on GitHub, until installed
    "auto_start": False,         # start as soon as files are dropped (off: review the preview first)
    # presets
    "active_preset": DEFAULT_PRESETS[0]["name"],
    "presets": DEFAULT_PRESETS,
    # metadata
    "omdb_api_key": "",
    # OpenSubtitles (subtitle downloads)
    "opensubtitles_api_key": "",
    "opensubtitles_username": "",
    "opensubtitles_password": "",
    "opensubtitles_auto": True,          # no subtitles in/next to the movie: download automatically
    "opensubtitles_sync": True,          # line downloaded subtitles up with the movie's audio
    "opensubtitles_languages": "eng",    # languages to fetch automatically, comma separated
    # subtitles
    "extract_subtitles": True,
    "include_sidecar_subtitles": True,   # .srt/.ass/.vtt/.sup/.idx files next to the movie
    "ocr_picture_subtitles": True,       # PGS / VobSub -> text via Tesseract
    "tesseract_path": "",                # empty = auto-detect
    "preferred_audio_language": "",
    # per-job adjustment defaults (main window, right panel)
    "default_volume_db": 0.0,
    "default_drc": 6.0,                  # compressor ratio N:1, 0 = off
    # look (Settings → Theme)
    "theme_name": "Midnight",          # the preset the colours came from (informational)
    "theme_palette": {},               # colour roles that differ from the default (see theme.DEFAULT_PALETTE)
    "check_source_damage": True,       # sample each source for corruption (see integrity.py)
    "robert_background": True,         # Settings → Theme: the newsprint Robert backdrop over the window
    "robert_evil": True,               # Settings → Theme → Evil mode: the negative version of it
    "ui_scale": 1.0,                   # 1.0 = 100 %; applied at startup
    # bunny.net
    "bunny_storage_zone": "",
    "bunny_storage_password": "",
    "bunny_region": "Falkenstein (DE) - default",
    "bunny_cdn_hostname": "",          # e.g. myzone.b-cdn.net or cdn.example.com
    "bunny_api_key": "",               # account API key: optional, clears the CDN cache on removals
    "bunny_base_path": "movies",       # folder inside the storage zone
    "library_auto_refresh": True,      # list the server again whenever the Library tab is opened
    "folder_template": "{slug}",          # -> "uncle-buck-1989" (fixed, not a setting)
    "file_template": "{title} {year}{copy}_{suffix}",       # -> "Uncle Buck 1989_1080p.mp4"
    "subtitle_template": "{title} {year}{copy}_{lang}",     # -> "Uncle Buck 1989_eng.vtt"
    "manifest_filename": "{title} {year}{copy}.json",       # -> "Uncle Buck 1989.json" (same base as the videos)
    "slow_encoding": True,             # older setting, read while there's no "encode_speed" (False = fast).
                                       # "encode_speed" (Encode tab speed box): "slow" (x264 slower),
                                       # "fast" (medium) or "turbo" (medium, one pass); see enc.encode_speed
    "shrink_filename_encode": True,    # Encode tab "Shrink filename": save files under vowel-less names
    "shrink_filename_upload": True,    # Library tab "Shrink filename": upload under vowel-less names
                                       # (unless they already are). Metadata titles never change.
}


# Not user-editable any more: videos, subtitles and the JSON always follow these patterns.
FIXED_NAMING = ("folder_template", "file_template", "subtitle_template", "manifest_filename")


def load_settings() -> dict:
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                settings.update(saved)
        except (OSError, ValueError):
            pass
    from .vault import SECRET_SETTINGS, unprotect_settings
    plain_secrets = any(isinstance(settings.get(k), str) and settings.get(k) and
                        not settings[k].startswith(("dpapi:", "v4c1:")) for k in SECRET_SETTINGS)
    unprotect_settings(settings)
    if plain_secrets and SETTINGS_PATH.exists():     # from an older version: encrypt them on disk now
        try:
            save_settings(settings)
        except OSError:
            pass
    # File naming is fixed (no longer a setting): every file shares the "Title Year" base name.
    for k in FIXED_NAMING:
        settings[k] = DEFAULT_SETTINGS[k]
    # One-time: built-in presets now default to source-matching audio channels (was stereo).
    if not settings.get("_migrated_audio_source"):
        builtin = {p["name"] for p in DEFAULT_PRESETS if p["name"] != BASIC_PRESET}   # Basic is stereo
        for p in settings.get("presets") or []:
            if p.get("name") in builtin:
                for v in p.get("versions", []):
                    if int(v.get("audio_channels", 2)) == 2:
                        v["audio_channels"] = 0
        settings["_migrated_audio_source"] = True
    settings.pop("max_name_length", None)          # replaced by shrink_filename_* (vowel-less file names)
    # Metadata comes from OMDb only (TMDb support was removed).
    for k in ("metadata_provider", "tmdb_api_key", "metadata_language"):
        settings.pop(k, None)
    # Built-in presets added in a later version are offered once (one you then delete stays gone).
    # 1.1.2: Evil mode became the default. Switch it on once for settings saved before that (they
    # stored the old default); turning it off afterwards sticks.
    # The Presets tab used to always save two versions, so the one-stream Basic preset could pick up
    # a second (the form's default 720p) just by being looked at and saved. Undo that once; a second
    # version set up on purpose (any value changed) is kept.
    if not settings.get("_basic_repaired"):
        for p in settings.get("presets") or []:
            vs = p.get("versions") or []
            if p.get("subtitles") is False and len(vs) == 2:
                d = DEFAULT_PRESETS[0]["versions"][1]
                if all(vs[1].get(k) == d.get(k) for k in ("label", "max_height", "video_bitrate_kbps",
                                                           "audio_bitrate_kbps", "encoder")):
                    p["versions"] = vs[:1]
        settings["_basic_repaired"] = True
    if not settings.get("_evil_default_applied"):
        settings["robert_evil"] = True
        settings["_evil_default_applied"] = True
    offered = set(settings.get("_presets_offered") or [])
    if settings.get("presets"):
        have = {p.get("name") for p in settings["presets"]}
        if not offered:                       # before this was tracked: everything present counts
            offered = set(have) | {p["name"] for p in DEFAULT_PRESETS[:2]}
        for p in DEFAULT_PRESETS:
            if p["name"] not in offered and p["name"] not in have:
                settings["presets"].append(copy.deepcopy(p))
    settings["_presets_offered"] = sorted(offered | {p["name"] for p in DEFAULT_PRESETS})
    presets = settings.get("presets") or []
    # Presets from v1 (free-form ffmpeg args) don't fit the new output rules: replace them.
    if not presets or any("video_bitrate_kbps" not in v for p in presets for v in p.get("versions", [])):
        settings["presets"] = copy.deepcopy(DEFAULT_PRESETS)
        settings["active_preset"] = DEFAULT_PRESETS[0]["name"]
    else:
        for p in presets:   # fill in keys added in later versions, drop removed ones
            p["versions"] = [{k: val for k, val in {**DEFAULT_PRESETS[0]["versions"][min(i, 1)], **v}.items()
                              if k not in REMOVED_VERSION_KEYS}
                             for i, v in enumerate(p["versions"][:2])]
    return settings


SAVING_DISABLED = False        # set after "Clear local save data": the closing app mustn't write anything back


def save_settings(settings: dict) -> None:
    """Passwords and API keys are written encrypted (see vault.py); the dict in memory stays plain."""
    if SAVING_DISABLED:
        return
    from .vault import protect_settings
    SETTINGS_PATH.write_text(json.dumps(protect_settings(settings), indent=2), encoding="utf-8")


def load_template_text() -> str:
    if TEMPLATE_PATH.exists():
        try:
            text = TEMPLATE_PATH.read_text(encoding="utf-8")
            # Never customised (still an earlier built-in default)? Upgrade it.
            if text.strip() not in {t.strip() for t in LEGACY_DEFAULT_TEMPLATES}:
                return text
        except OSError:
            pass
    TEMPLATE_PATH.write_text(DEFAULT_TEMPLATE, encoding="utf-8")
    return DEFAULT_TEMPLATE


def save_template_text(text: str) -> None:
    TEMPLATE_PATH.write_text(text, encoding="utf-8")


def get_preset(settings: dict, name: str | None = None) -> dict:
    name = name or settings.get("active_preset")
    for p in settings.get("presets", []):
        if p.get("name") == name:
            return p
    return settings["presets"][0]
