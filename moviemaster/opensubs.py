"""Subtitle downloads from OpenSubtitles.com (REST API v1).

Needs a free API key (opensubtitles.com → profile → API consumers). A username and password are
optional, but downloads without a login get a very small daily allowance, so logging in is
recommended (a free account allows about 20 downloads a day).

Regional variants share their base language: OpenSubtitles files British, Canadian and American
English all under "en", and anything like "en-GB" is read as English (eng) here too.
"""

from __future__ import annotations

import json
import math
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
    # how well it fits this movie file (set by search() when it knows the video; neutral otherwise)
    fps_fit: float = 0.5             # 1 = made for this frame rate, 0 = another one, 0.5 = unknown
    same_cut: bool = True            # no sign of another edition (Extended, Director's Cut, …)
    release_fit: float = 0.0         # same kind of release (Blu-ray / WEB / DVD …) and release group
    note: str = ""                   # what happened after the download (synced, another cut?)

    @property
    def score(self) -> tuple:
        """Higher is better: exact file match, then complete human-made subtitles for the same cut,
        then the same frame rate, then a similar release and popularity."""
        return (self.hash_match, not self.machine_translated, not self.foreign_parts_only, self.same_cut,
                not self.hearing_impaired, self.fps_fit,
                round(self.release_fit + math.log10(self.downloads + 1), 2), self.trusted)


@dataclass
class Video:
    """The movie file a subtitle is for: used to rank matches and to sync the download to its audio."""
    path: str
    duration: float = 0.0
    fps: float = 0.0
    ffmpeg: str = ""
    audio_index: int | None = None
    name: str = ""                   # the original file name (release name hints), if it differs from path

    @property
    def release_name(self) -> str:
        return Path(self.name or self.path).stem


# Release names: what kind of release, which edition, which group.
_SOURCES = (("bluray", r"blu-?ray|bdrip|brrip|bd(?:25|50|rip)?|remux|uhd"),
            ("web", r"web-?dl|web-?rip|web|amzn|nf|dsnp|hmax|atvp|itunes|hulu"),
            ("dvd", r"dvd-?rip|dvd(?:5|9|r|scr)?|ntsc"),
            ("tv", r"hdtv|pdtv|tvrip|dsr"),
            ("vhs", r"vhs(?:rip)?"))
_EDITIONS = (("extended", r"extended"), ("directors", r"director'?s|dc"), ("uncut", r"uncut|unrated"),
             ("final", r"final cut"), ("redux", r"redux"))
_NOT_GROUPS = {"x264", "x265", "h264", "h265", "hevc", "avc", "xvid", "divx", "aac", "ac3", "dts", "mkv", "mp4",
               "srt", "eng", "en", "english", "1080p", "720p", "2160p", "480p", "web", "dl", "rip", "hd"}


def _words(name: str) -> str:
    return " " + re.sub(r"[^a-z0-9']+", " ", name.lower()) + " "


def release_source(name: str) -> str:
    w = _words(name)
    return next((k for k, rx in _SOURCES if re.search(rf" (?:{rx}) ", w)), "")


def release_editions(name: str) -> frozenset:
    w = _words(name)
    return frozenset(k for k, rx in _EDITIONS if re.search(rf" (?:{rx}) ", w))


def release_group(name: str) -> str:
    """The release group at the end of a scene name ("…x264-AMIABLE" -> "amiable")."""
    name = re.sub(r"\.(mkv|mp4|m4v|avi|mov|ts|wmv|srt|sub|ass|vtt)$", "", name.strip(), flags=re.I)
    m = re.search(r"-\s*([A-Za-z0-9]{2,})$", name)
    g = m.group(1).lower() if m else ""
    return "" if g in _NOT_GROUPS else g


def rate_fit(res: Result, video: Video) -> None:
    """Fill in how well ``res`` fits ``video`` (frame rate, edition, kind of release)."""
    if res.fps > 0 and video.fps > 0:
        res.fps_fit = 1.0 if abs(res.fps - video.fps) < 0.05 else 0.0
    ours, theirs = video.release_name, res.release or res.file_name
    res.same_cut = release_editions(ours) == release_editions(theirs)
    fit = 0.0
    a, b = release_source(ours), release_source(theirs)
    if a and b:
        fit += 1.5 if a == b else -0.5
    g = release_group(ours)
    if g and g == release_group(theirs):
        fit += 1.0
    res.release_fit = fit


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
           path: str | None = None, video: Video | None = None) -> list[Result]:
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
    if video is not None:
        for x in out:
            rate_fit(x, video)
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


MAX_TRIES = 2        # downloads per language when the first one looks made for another cut (daily quota!)


def synced(settings: dict, raw: Path, video: Video | None, log=None) -> tuple[Path, str, bool]:
    """Line the downloaded ``raw`` subtitle up with ``video``'s audio (Settings → OpenSubtitles →
    sync, on by default). Returns (file to use, what happened, whether it fits this movie)."""
    if video is None or not video.ffmpeg or video.duration <= 0:
        return raw, "", True
    from . import subsync
    text = raw.read_text(encoding="utf-8")
    problem = subsync.check_runtime(text, video.duration)
    if not settings.get("opensubtitles_sync", True):
        return raw, problem, not problem
    try:
        key = movie_hash(video.path)[:10]
    except (OSError, SubsError):
        key = f"{int(video.duration)}"
    dst = raw.with_name(f"{raw.stem}.sync-{key}.srt")
    meta = dst.with_suffix(".json")
    try:
        if dst.exists() and meta.exists():
            m = json.loads(meta.read_text(encoding="utf-8"))
            return dst, m.get("note", ""), bool(m.get("fits", True))
    except (OSError, ValueError):
        pass
    try:
        res = subsync.sync_file(raw, dst, video.ffmpeg, video.path, video.audio_index, video.duration)
    except Exception as e:                 # never let the sync stop the subtitle from being used
        if log:
            log(f"Subtitle sync skipped: {e}")
        return raw, problem, not problem
    if res.applied:
        problem = subsync.check_runtime(dst.read_text(encoding="utf-8"), video.duration)
    # (nothing worth saying when there was too little to compare: a short clip, a silent film)
    note = res.describe() if res.applied or res.reason == "already in sync" else ""
    # no clear match with a whole movie's dialogue: probably made for another release (short clips
    # have too little speech to judge)
    weak = not res.applied and res.reason.startswith("kept as it was (no clear") and video.duration >= 600
    fits = not problem and not weak
    if problem:
        note = problem
    elif weak:
        note = "doesn't line up with this movie's audio (another release?)"
    try:
        meta.write_text(json.dumps({"note": note, "fits": fits, "offset": res.offset, "ratio": res.ratio,
                                    "confidence": round(res.confidence, 1)}), encoding="utf-8")
    except OSError:
        pass
    return (dst if dst.exists() else raw), note, fits


def fetch_best(settings: dict, lang3: str, imdb_id, title: str, year, path: str, log=None,
               video: Video | None = None):
    """Find, download and sync the best match for one language. Returns (file path, Result) or None;
    ``Result.note`` says what the sync did. When the download looks made for another cut (or doesn't
    line up with the audio), the next best match is tried once."""
    results = search(settings, lang3, imdb_id, title, year, path, video)
    if not results:
        return None
    tried = []
    folder = cache_dir(Path(path).stem)
    for res in results[:MAX_TRIES]:
        raw = download(settings, res, folder, log)
        fpath, res.note, fits = synced(settings, raw, video, log)
        tried.append((fpath, res, fits))
        if fits or res.hash_match:
            break
        if log:
            log(f"OpenSubtitles: {res.release or res.file_name}: {res.note}")
    fpath, res, _fits = next((t for t in tried if t[2]), tried[0])
    return fpath, res
