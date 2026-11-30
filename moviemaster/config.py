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

from .manifest import DEFAULT_TEMPLATE


def app_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / "V4CMovieMaster"
    d.mkdir(parents=True, exist_ok=True)
    return d


SETTINGS_PATH = app_data_dir() / "settings.json"
TEMPLATE_PATH = app_data_dir() / "manifest_template.json"


# ---------------------------------------------------------------------------
# Encoding presets.  Each preset produces exactly two versions of the movie.
# "args" is everything between "-i <input>" and the output file name.
# Wrap ffmpeg filter expressions that contain commas in double quotes.
# ---------------------------------------------------------------------------
DEFAULT_PRESETS = [
    {
        "name": "Web H.264 - 1080p + 720p",
        "versions": [
            {
                "label": "1080p",
                "suffix": "1080p",
                "extension": "mp4",
                "args": (
                    "-map 0:v:0 -map 0:a:0? -sn -dn "
                    "-c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p "
                    "-vf \"scale=-2:'min(1080,ih)'\" "
                    "-c:a aac -b:a 192k -ac 2 -movflags +faststart"
                ),
            },
            {
                "label": "720p",
                "suffix": "720p",
                "extension": "mp4",
                "args": (
                    "-map 0:v:0 -map 0:a:0? -sn -dn "
                    "-c:v libx264 -preset medium -crf 23 -pix_fmt yuv420p "
                    "-vf \"scale=-2:'min(720,ih)'\" "
                    "-c:a aac -b:a 128k -ac 2 -movflags +faststart"
                ),
            },
        ],
    },
    {
        "name": "NVIDIA NVENC H.264 - 1080p + 720p (fast)",
        "versions": [
            {
                "label": "1080p",
                "suffix": "1080p",
                "extension": "mp4",
                "args": (
                    "-map 0:v:0 -map 0:a:0? -sn -dn "
                    "-c:v h264_nvenc -preset p5 -rc vbr -cq 21 -b:v 0 -pix_fmt yuv420p "
                    "-vf \"scale=-2:'min(1080,ih)'\" "
                    "-c:a aac -b:a 192k -ac 2 -movflags +faststart"
                ),
            },
            {
                "label": "720p",
                "suffix": "720p",
                "extension": "mp4",
                "args": (
                    "-map 0:v:0 -map 0:a:0? -sn -dn "
                    "-c:v h264_nvenc -preset p5 -rc vbr -cq 24 -b:v 0 -pix_fmt yuv420p "
                    "-vf \"scale=-2:'min(720,ih)'\" "
                    "-c:a aac -b:a 128k -ac 2 -movflags +faststart"
                ),
            },
        ],
    },
    {
        "name": "HEVC 4K/1080p + H.264 720p",
        "versions": [
            {
                "label": "HEVC",
                "suffix": "hevc",
                "extension": "mp4",
                "args": (
                    "-map 0:v:0 -map 0:a:0? -sn -dn "
                    "-c:v libx265 -preset medium -crf 24 -pix_fmt yuv420p -tag:v hvc1 "
                    "-c:a aac -b:a 192k -ac 2 -movflags +faststart"
                ),
            },
            {
                "label": "720p",
                "suffix": "720p",
                "extension": "mp4",
                "args": (
                    "-map 0:v:0 -map 0:a:0? -sn -dn "
                    "-c:v libx264 -preset medium -crf 23 -pix_fmt yuv420p "
                    "-vf \"scale=-2:'min(720,ih)'\" "
                    "-c:a aac -b:a 128k -ac 2 -movflags +faststart"
                ),
            },
        ],
    },
]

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
    "auto_start": True,
    # presets
    "active_preset": DEFAULT_PRESETS[0]["name"],
    "presets": DEFAULT_PRESETS,
    # metadata
    "metadata_provider": "tmdb",   # "tmdb" (what Plex uses), "omdb" (IMDb data) or "none"
    "tmdb_api_key": "",            # v3 API key or v4 read-access token
    "omdb_api_key": "",
    "metadata_language": "en-US",
    # subtitles
    "extract_subtitles": True,
    "include_sidecar_subtitles": True,   # .srt/.ass/.vtt files next to the movie
    # bunny.net
    "bunny_storage_zone": "",
    "bunny_storage_password": "",
    "bunny_region": "Falkenstein (DE) - default",
    "bunny_cdn_hostname": "",          # e.g. myzone.b-cdn.net or cdn.example.com
    "bunny_base_path": "movies",       # folder inside the storage zone
    "folder_template": "{slug}",          # e.g. "{title} ({year})" for Plex-style names
    "file_template": "{slug}-{suffix}",
    "manifest_filename": "movie.json",
}


def load_settings() -> dict:
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                settings.update(saved)
        except (OSError, ValueError):
            pass
    if not settings.get("presets"):
        settings["presets"] = copy.deepcopy(DEFAULT_PRESETS)
    return settings


def save_settings(settings: dict) -> None:
    SETTINGS_PATH.write_text(json.dumps(settings, indent=2), encoding="utf-8")


def load_template_text() -> str:
    if TEMPLATE_PATH.exists():
        try:
            return TEMPLATE_PATH.read_text(encoding="utf-8")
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
