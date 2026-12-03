"""Subtitle downloads from OpenSubtitles.com (REST API v1).

Needs a free API key (opensubtitles.com → profile → API consumers). A username and password are
optional, but downloads without a login get a very small daily allowance, so logging in is
recommended (a free account allows about 20 downloads a day).

Regional variants share their base language: OpenSubtitles files British, Canadian and American
English all under "en", and anything like "en-GB" is read as English (eng) here too.
"""

from __future__ import annotations

import os
import re
import struct
import threading
from dataclasses import dataclass
from pathlib import Path

import requests

from . import APP_NAME, __version__
from . import ffmpeg_tools as ff
from .config import app_data_dir

API = "https://api.opensubtitles.com/api/v1"
TIMEOUT = 25
USER_AGENT = f"{APP_NAME.replace(' ', '')} v{__version__}"

# Our three-letter codes -> OpenSubtitles' language codes.
_TO_OS = {"eng": "en", "spa": "es", "fre": "fr", "fra": "fr", "ger": "de", "deu": "de", "ita": "it",
          "por": "pt-pt,pt-br", "dut": "nl", "nld": "nl", "rus": "ru", "jpn": "ja", "kor": "ko",
          "chi": "zh-cn,zh-tw", "zho": "zh-cn,zh-tw", "ara": "ar", "hin": "hi", "swe": "sv", "nor": "no",
          "dan": "da", "fin": "fi", "pol": "pl", "tur": "tr", "gre": "el", "ell": "el", "heb": "he",
          "cze": "cs", "ces": "cs", "hun": "hu", "rum": "ro", "ron": "ro", "tha": "th", "vie": "vi",
          "ind": "id", "ukr": "uk"}


class SubsError(RuntimeError):
    pass


@dataclass
class Result:
    file_id: int
    file_name: str
    language: str            # our three-letter code, e.g. "eng"
    release: str
    downloads: int
    hearing_impaired: bool
    foreign_parts_only: bool
    hash_match: bool         # made for exactly this video file
    trusted: bool
    machine_translated: bool
    fps: float
    uploaded: str

    @property
    def score(self) -> tuple:
        """Higher is better: exact file match, then human-made full subtitles, then popularity."""
        return (self.hash_match, not self.machine_translated, not self.foreign_parts_only,
                self.trusted, not self.hearing_impaired, self.downloads)


def configured(settings: dict) -> bool:
    return bool(settings.get("opensubtitles_api_key", "").strip())


def os_language(lang3: str) -> str:
    lang3 = ff.norm_lang(lang3)
    return _TO_OS.get(lang3, lang3[:2])


def movie_hash(path: str | Path) -> str:
    """The OpenSubtitles file hash: size + the first and last 64 KiB as 64-bit sums."""
    chunk = 65536
    size = os.path.getsize(path)
    if size < chunk * 2:
        raise SubsError("File too small to hash")
    h = size
    with open(path, "rb") as f:
        for pos in (0, size - chunk):
            f.seek(pos)
            buf = f.read(chunk)
            for (v,) in struct.iter_unpack("<Q", buf):
                h = (h + v) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


_tokens: dict[tuple, tuple[str, str]] = {}      # (key, user) -> (token, base url)
_lock = threading.Lock()


def _headers(key: str, token: str | None = None) -> dict:
    h = {"Api-Key": key, "User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _error(r: requests.Response) -> str:
    try:
        d = r.json()
        msg = d.get("message") or "; ".join(map(str, d.get("errors", []))) or r.text[:200]
    except ValueError:
        msg = r.text[:200]
    if r.status_code == 401 or r.status_code == 403:
        return f"OpenSubtitles rejected the API key or login ({r.status_code}): {msg}"
    if r.status_code == 406:
        return f"OpenSubtitles download limit reached: {msg}"
    if r.status_code == 429:
        return "OpenSubtitles: too many requests, try again in a moment."
    return f"OpenSubtitles error {r.status_code}: {msg}"


def login(settings: dict, force: bool = False) -> tuple[str | None, str]:
    """Returns (token or None, API base URL). Without a username, no token."""
    key = settings.get("opensubtitles_api_key", "").strip()
    user = settings.get("opensubtitles_username", "").strip()
    pw = settings.get("opensubtitles_password", "")
    if not user or not pw:
        return None, API
    with _lock:
        if not force and (key, user) in _tokens:
            return _tokens[(key, user)]
        r = requests.post(f"{API}/login", json={"username": user, "password": pw},
                          headers={**_headers(key), "Content-Type": "application/json"}, timeout=TIMEOUT)
        if r.status_code != 200:
            raise SubsError(_error(r))
        d = r.json()
        base = d.get("base_url") or "api.opensubtitles.com"
        base = base if base.startswith("http") else f"https://{base}"
        _tokens[(key, user)] = (d.get("token"), base.rstrip("/") + "/api/v1")
        return _tokens[(key, user)]


def search(settings: dict, lang3: str, imdb_id: str | None = None, title: str = "", year=None,
           path: str | None = None) -> list[Result]:
    key = settings.get("opensubtitles_api_key", "").strip()
    if not key:
        raise SubsError("No OpenSubtitles API key set (Settings → OpenSubtitles).")
    params = {"languages": os_language(lang3), "type": "movie"}
    digits = re.sub(r"\D", "", imdb_id or "")
    if digits:
        params["imdb_id"] = str(int(digits))
    else:
        params["query"] = title.lower()
        if year:
            params["year"] = str(year)
    if path:
        try:
            params["moviehash"] = movie_hash(path)
        except (OSError, SubsError):
            pass
    params = dict(sorted(params.items()))          # the API redirects unsorted queries
    r = requests.get(f"{API}/subtitles", params=params, headers=_headers(key), timeout=TIMEOUT)
    if r.status_code != 200:
        raise SubsError(_error(r))
    out = []
    for item in r.json().get("data", []):
        a = item.get("attributes", {})
        files = a.get("files") or []
        if len(files) != 1:          # multi-CD releases don't fit one movie file
            continue
        out.append(Result(
            file_id=int(files[0]["file_id"]), file_name=files[0].get("file_name") or "",
            language=ff.norm_lang(a.get("language")), release=a.get("release") or "",
            downloads=int(a.get("download_count") or 0),
            hearing_impaired=bool(a.get("hearing_impaired")),
            foreign_parts_only=bool(a.get("foreign_parts_only")),
            hash_match=bool(a.get("moviehash_match")), trusted=bool(a.get("from_trusted")),
            machine_translated=bool(a.get("machine_translated") or a.get("ai_translated")),
            fps=float(a.get("fps") or 0), uploaded=(a.get("upload_date") or "")[:10]))
    want = ff.norm_lang(lang3)
    out = [x for x in out if x.language == want]
    out.sort(key=lambda x: x.score, reverse=True)
    return out


def cache_dir(name: str) -> Path:
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "movie"
    d = app_data_dir() / "downloaded_subtitles" / safe
    d.mkdir(parents=True, exist_ok=True)
    return d


def download(settings: dict, res: Result, folder: Path, log=None) -> Path:
    """Download one subtitle as .srt into ``folder``. Already downloaded = reused (no quota used)."""
    tag = ".sdh" if res.hearing_impaired else ""
    tag += ".forced" if res.foreign_parts_only else ""
    dst = folder / f"os{res.file_id}.{res.language}{tag}.srt"
    if dst.exists() and dst.stat().st_size > 0:
        return dst
    key = settings.get("opensubtitles_api_key", "").strip()
    token, base = login(settings)
    body = {"file_id": res.file_id, "sub_format": "srt"}
    r = requests.post(f"{base}/download", json=body,
                      headers={**_headers(key, token), "Content-Type": "application/json"}, timeout=TIMEOUT)
    if r.status_code == 401 and token:                 # expired token: log in again once
        token, base = login(settings, force=True)
        r = requests.post(f"{base}/download", json=body,
                          headers={**_headers(key, token), "Content-Type": "application/json"}, timeout=TIMEOUT)
    if r.status_code != 200:
        raise SubsError(_error(r))
    d = r.json()
    link = d.get("link")
    if not link:
        raise SubsError(d.get("message") or "OpenSubtitles gave no download link.")
    f = requests.get(link, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    f.raise_for_status()
    from .ffmpeg_tools import subtitle_bytes_to_text
    text = subtitle_bytes_to_text(f.content, res.language).lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if "-->" not in text:                    # an error page or an unexpected format, not an SRT
        head = " ".join(text.split())[:80]
        raise SubsError(f"OpenSubtitles sent something that isn't a subtitle file ({head or 'empty'}).")
    dst.write_text(text, encoding="utf-8", newline="\n")    # clean UTF-8: what ffmpeg expects
    if log and d.get("remaining") is not None:
        log(f"OpenSubtitles: {d.get('remaining')} downloads left today.")
    return dst


def fetch_best(settings: dict, lang3: str, imdb_id, title: str, year, path: str, log=None):
    """Find and download the best match for one language. Returns (file path, Result) or None."""
    results = search(settings, lang3, imdb_id, title, year, path)
    if not results:
        return None
    best = results[0]
    return download(settings, best, cache_dir(Path(path).stem), log), best
