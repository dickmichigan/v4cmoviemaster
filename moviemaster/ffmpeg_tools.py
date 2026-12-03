"""Thin wrappers around ffmpeg / ffprobe."""

from __future__ import annotations

import collections
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

# Hide the console window that would otherwise flash up for every ffmpeg call on Windows.
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

TEXT_SUB_CODECS = {
    "subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text", "microdvd",
    "subviewer", "subviewer1", "sami", "realtext", "jacosub", "mpl2", "pjs",
    "vplayer", "stl", "ttml",
}
BITMAP_SUB_CODECS = {
    "hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub", "dvb_teletext",
}
SIDECAR_SUB_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".smi", ".sup", ".idx"}

LANG_NAMES = {
    "eng": "English", "en": "English", "spa": "Spanish", "es": "Spanish",
    "fre": "French", "fra": "French", "fr": "French", "ger": "German", "deu": "German",
    "de": "German", "ita": "Italian", "it": "Italian", "por": "Portuguese", "pt": "Portuguese",
    "dut": "Dutch", "nld": "Dutch", "nl": "Dutch", "rus": "Russian", "ru": "Russian",
    "jpn": "Japanese", "ja": "Japanese", "kor": "Korean", "ko": "Korean",
    "chi": "Chinese", "zho": "Chinese", "zh": "Chinese", "ara": "Arabic", "ar": "Arabic",
    "hin": "Hindi", "hi": "Hindi", "swe": "Swedish", "sv": "Swedish", "nor": "Norwegian",
    "no": "Norwegian", "dan": "Danish", "da": "Danish", "fin": "Finnish", "fi": "Finnish",
    "pol": "Polish", "pl": "Polish", "tur": "Turkish", "tr": "Turkish", "gre": "Greek",
    "ell": "Greek", "el": "Greek", "heb": "Hebrew", "he": "Hebrew", "cze": "Czech",
    "ces": "Czech", "cs": "Czech", "hun": "Hungarian", "hu": "Hungarian", "rum": "Romanian",
    "ron": "Romanian", "ro": "Romanian", "tha": "Thai", "th": "Thai", "vie": "Vietnamese",
    "vi": "Vietnamese", "ind": "Indonesian", "id": "Indonesian", "ukr": "Ukrainian", "uk": "Ukrainian",
}

# Two-letter codes -> the three-letter code used everywhere else (file names, manifest, OCR).
_TO3 = {"en": "eng", "es": "spa", "fr": "fre", "de": "ger", "it": "ita", "pt": "por", "nl": "dut",
        "ru": "rus", "ja": "jpn", "ko": "kor", "zh": "chi", "ar": "ara", "hi": "hin", "sv": "swe",
        "no": "nor", "nb": "nor", "nn": "nor", "da": "dan", "fi": "fin", "pl": "pol", "tr": "tur",
        "el": "gre", "he": "heb", "cs": "cze", "hu": "hun", "ro": "rum", "th": "tha", "vi": "vie",
        "id": "ind", "uk": "ukr", "nob": "nor"}


def norm_lang(code) -> str:
    """'en', 'EN-GB', 'en_CA', 'eng-us', 'pt-BR' -> 'eng' / 'por'. Regional variants (British,
    Canadian, American English...) all count as the base language. Unknown codes pass through."""
    c = str(code or "").strip().lower().replace("_", "-")
    if not c:
        return "und"
    base = c.split("-")[0]
    return _TO3.get(base, base)


class FFmpegError(RuntimeError):
    pass


class Cancelled(Exception):
    pass


def _suspend(proc, on: bool) -> None:
    """Freeze (``on``) or thaw a running process: SIGSTOP / SIGCONT, or NtSuspendProcess /
    NtResumeProcess on Windows."""
    try:
        if proc.poll() is not None:
            return
        if sys.platform == "win32":
            import ctypes
            k32, nt = ctypes.windll.kernel32, ctypes.windll.ntdll
            h = k32.OpenProcess(0x0800, False, proc.pid)          # PROCESS_SUSPEND_RESUME
            if h:
                try:
                    (nt.NtSuspendProcess if on else nt.NtResumeProcess)(h)
                finally:
                    k32.CloseHandle(h)
        else:
            import signal
            os.kill(proc.pid, signal.SIGSTOP if on else signal.SIGCONT)
    except Exception:
        pass


class PauseGate:
    """Pause / resume for a queue (encoding, uploading). Work waits at ``wait()`` while paused, and
    processes registered with ``track()`` (ffmpeg) are frozen in place and thawed on resume."""

    def __init__(self):
        self._open = threading.Event()
        self._open.set()
        self._procs: set = set()
        self._lock = threading.Lock()

    @property
    def paused(self) -> bool:
        return not self._open.is_set()

    def pause(self) -> None:
        with self._lock:
            self._open.clear()
            for p in list(self._procs):
                _suspend(p, True)

    def resume(self) -> None:
        with self._lock:
            self._open.set()
            for p in list(self._procs):
                _suspend(p, False)

    def wait(self, cancel: threading.Event | None = None) -> None:
        """Block while paused (returns early once ``cancel`` is set)."""
        while not self._open.wait(0.2):
            if cancel is not None and cancel.is_set():
                return

    def track(self, proc) -> None:
        with self._lock:
            self._procs.add(proc)
            if self.paused:
                _suspend(proc, True)

    def untrack(self, proc) -> None:
        with self._lock:
            self._procs.discard(proc)

    def kill_tracked(self) -> None:
        """Cancel while paused: end the frozen processes (their reader then sees the cancel)."""
        with self._lock:
            for p in list(self._procs):
                try:
                    p.kill()
                except Exception:
                    pass


ENCODE_PAUSE = PauseGate()          # the Encode tab's Pause button



def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def local_data_dir() -> Path:
    """Per-user, per-machine folder for downloaded tools (%LOCALAPPDATA%\\V4CMovieMaster on Windows)."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "V4CMovieMaster"


def bundled_ffmpeg_dirs() -> list[Path]:
    """Where a bundled/downloaded ffmpeg lives, in search order.

    A copy the user downloaded from inside the app ("Download / update ffmpeg") wins over
    the one bundled with the app, so updating works even if the app folder is read-only.
    """
    return [local_data_dir() / "ffmpeg" / "bin", _app_dir() / "ffmpeg" / "bin", _app_dir(), _app_dir() / "bin"]


def find_tool(name: str, configured: str = "") -> Optional[str]:
    """Locate ffmpeg/ffprobe: configured path, bundled with the app, downloaded copy, then PATH."""
    if configured and Path(configured).is_file():
        return configured
    exe = name + (".exe" if sys.platform == "win32" else "")
    for d in bundled_ffmpeg_dirs():
        if (d / exe).is_file():
            return str(d / exe)
    return shutil.which(name)


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=_NO_WINDOW,
    )


def probe(ffprobe: str, path: str) -> dict:
    res = _run([ffprobe, "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", "-show_chapters", path])
    if res.returncode != 0:
        raise FFmpegError(f"ffprobe failed: {res.stderr.strip()}")
    return json.loads(res.stdout or "{}")


def _tag_duration(tags: dict) -> float:
    for k, v in tags.items():
        if k.upper() in ("DURATION", "DURATION-ENG"):   # matroska: "01:52:33.123000000"
            try:
                h, m, sec = v.split(":")
                return int(h) * 3600 + int(m) * 60 + float(sec)
            except ValueError:
                pass
    return 0.0


def runtime_seconds(info: dict) -> float:
    """Exact runtime of the main video stream (falls back to the container duration).

    The container duration is the longest of *all* streams, so a stray subtitle or
    audio track can inflate it; the video stream is what the viewer actually sees.
    """
    for s in info.get("streams", []):
        if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic"):
            try:
                d = float(s.get("duration", 0) or 0)
            except ValueError:
                d = 0.0
            d = d or _tag_duration(s.get("tags", {}))
            if d > 0:
                return d
            break
    try:
        d = float(info.get("format", {}).get("duration", 0) or 0)
        if d > 0:
            return d
    except ValueError:
        pass
    return max((_tag_duration(s.get("tags", {})) for s in info.get("streams", [])), default=0.0)


def format_hms(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def embedded_title(info: dict) -> str:
    tags = {k.lower(): v for k, v in info.get("format", {}).get("tags", {}).items()}
    return (tags.get("title") or "").strip()


def split_args(args: str) -> list[str]:
    # POSIX rules even on Windows: lets users quote filters like "scale=-2:'min(720,ih)'".
    return shlex.split(args, posix=True)


def run_ffmpeg(
    cmd: list[str],
    duration: float,
    on_progress: Callable[[float], None] | None = None,
    cancel: threading.Event | None = None,
) -> None:
    """Run ffmpeg, reporting progress 0..1 from ``-progress pipe:1`` output."""
    full = [cmd[0], "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats"] + cmd[1:]
    ENCODE_PAUSE.wait(cancel)                  # paused between steps: don't start the next one
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    proc = subprocess.Popen(
        full, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
    )
    ENCODE_PAUSE.track(proc)                   # frozen in place while the queue is paused
    tail: collections.deque[str] = collections.deque(maxlen=25)

    def drain_stderr():
        for line in proc.stderr:  # type: ignore[union-attr]
            tail.append(line.rstrip())

    t = threading.Thread(target=drain_stderr, daemon=True)
    t.start()

    try:
        for line in proc.stdout:  # type: ignore[union-attr]
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.wait()
                raise Cancelled()
            key, _, val = line.strip().partition("=")
            if key in ("out_time_us", "out_time_ms") and duration > 0 and on_progress:
                try:
                    on_progress(min(1.0, max(0.0, int(val) / 1_000_000 / duration)))
                except ValueError:
                    pass
            elif key == "progress" and val == "end" and on_progress:
                on_progress(1.0)
        proc.wait()
    finally:
        ENCODE_PAUSE.untrack(proc)
        if proc.poll() is None:
            _suspend(proc, False)
            proc.kill()
            proc.wait()
    t.join(timeout=2)
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if proc.returncode != 0:
        raise FFmpegError("ffmpeg failed:\n" + "\n".join(tail))


def subtitle_streams(info: dict) -> list[dict]:
    """Return subtitle streams with a normalised description."""
    out = []
    sub_pos = 0
    for s in info.get("streams", []):
        if s.get("codec_type") != "subtitle":
            continue
        tags = {k.lower(): v for k, v in s.get("tags", {}).items()}
        disp = s.get("disposition", {})
        lang = norm_lang(tags.get("language") or "und")
        title = tags.get("title") or ""
        codec = s.get("codec_name") or "unknown"
        out.append({
            "index": s.get("index"),
            "sub_index": sub_pos,
            "codec": codec,
            "language": lang,
            "title": title,
            "label": title or LANG_NAMES.get(lang, lang.upper() if lang != "und" else "Unknown"),
            "default": bool(disp.get("default")),
            "forced": bool(disp.get("forced")) or "forced" in title.lower(),
            "sdh": bool(disp.get("hearing_impaired")) or "sdh" in title.lower(),
            "text_based": codec in TEXT_SUB_CODECS or codec not in BITMAP_SUB_CODECS and codec != "unknown",
        })
        sub_pos += 1
    return out


def video_start_time(info: dict) -> float:
    for s in info.get("streams", []):
        if s.get("codec_type") == "video":
            try:
                return float(s.get("start_time", 0) or 0)
            except ValueError:
                return 0.0
    return 0.0


def extract_subtitle_vtt(ffmpeg: str, src: str, stream_index: int, dst: str,
                         duration: float, video_start: float = 0.0, cancel=None) -> None:
    # Cue times must be relative to the first *video* frame, which is t=0 in the
    # encoded outputs. ffmpeg's default shifts by the container start instead
    # (often off by the audio priming delay), so keep source timestamps and
    # subtract the video start explicitly.
    cmd = [ffmpeg, "-copyts", "-i", src, "-map", f"0:{stream_index}"]
    if video_start:
        cmd += ["-output_ts_offset", f"{-video_start:.6f}"]
    run_ffmpeg(cmd + ["-c:s", "webvtt", dst], duration, None, cancel)


TEXT_SUB_EXTS = {".srt", ".vtt", ".ass", ".ssa", ".sub", ".txt"}


# the usual pre-UTF-8 Windows encoding for a subtitle language (when its bytes aren't UTF-8)
_LEGACY_CODEPAGE = {**dict.fromkeys(("pol", "cze", "ces", "slo", "slk", "hun", "slv", "hrv", "rum", "ron",
                                     "bos", "alb", "sqi"), "cp1250"),
                    **dict.fromkeys(("rus", "ukr", "bul", "bel", "mac", "mkd", "srp"), "cp1251"),
                    "gre": "cp1253", "ell": "cp1253", "tur": "cp1254", "heb": "cp1255", "ara": "cp1256",
                    "per": "cp1256", "fas": "cp1256", **dict.fromkeys(("est", "lav", "lit"), "cp1257"),
                    "vie": "cp1258"}


def subtitle_bytes_to_text(raw: bytes, language: str = "") -> str:
    """A text subtitle file's bytes as text, whatever it was saved as. Downloaded subtitles are often
    Windows-1252 / Latin-1 / UTF-16 rather than UTF-8; ffmpeg reads them as UTF-8 and silently drops
    every line that isn't, which can leave a track with few or no cues."""
    import gzip
    import io
    import zipfile
    if raw[:2] == b"\x1f\x8b":                              # gzipped
        raw = gzip.decompress(raw)
    elif raw[:4] == b"PK\x03\x04":                          # a zip: its first subtitle file
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = [n for n in z.namelist() if Path(n).suffix.lower() in TEXT_SUB_EXTS] or z.namelist()
            raw = z.read(names[0])
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(bom):
            return raw.decode(enc, errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    lang = norm_lang(language) if language else ""
    if lang and lang != "und":                               # the language says which code page
        try:
            return raw.decode(_LEGACY_CODEPAGE.get(lang, "cp1252"))
        except UnicodeDecodeError:
            pass
    try:                                                     # guess (ships with requests)
        from charset_normalizer import from_bytes
        best = from_bytes(raw).best()
        if best is not None:
            return str(best)
    except Exception:
        pass
    return raw.decode("cp1252", errors="replace")


def count_cues(path: str) -> int:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").count("-->")
    except OSError:
        return 0


def convert_subtitle_file_vtt(ffmpeg: str, src: str, dst: str, cancel=None, language: str = "") -> tuple[int, int]:
    """Convert a subtitle file to WebVTT. Text files are first re-saved as clean UTF-8 (see
    subtitle_bytes_to_text). Returns (cues in the source, cues written)."""
    import tempfile
    tmp = None
    source_cues = 0
    if Path(src).suffix.lower() in TEXT_SUB_EXTS:
        text = subtitle_bytes_to_text(Path(src).read_bytes(), language).replace("\r\n", "\n").replace("\r", "\n")
        text = text.lstrip("\ufeff")
        source_cues = text.count("-->")
        fd, tmp = tempfile.mkstemp(suffix=Path(src).suffix.lower())
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    try:
        run_ffmpeg([ffmpeg, "-y", "-i", tmp or src, "-c:s", "webvtt", dst], 0, None, cancel)
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
    return source_cues, count_cues(dst)


SUBS_DIRS = {"subs", "sub", "subtitles", "subtitle"}     # release folders: Subs/English.srt, Subs/<movie>/2_English.srt
MOVIE_EXTS = {".mkv", ".mp4", ".m4v", ".mov", ".avi", ".wmv", ".ts", ".m2ts", ".mts", ".webm",
              ".mpg", ".mpeg", ".vob", ".flv"}


def lang_from_word(word: str) -> str:
    """'en' / 'eng' / 'English' / 'english' -> 'eng'; "und" if it isn't a language."""
    w = word.strip().lower()
    if not w:
        return "und"
    code = norm_lang(w)
    if code in LANG_NAMES:
        return code
    for c, name in LANG_NAMES.items():
        if name.lower() == w:
            return c
    return "und"


def _sub_tags(parts: list[str], loose: bool) -> tuple[str, bool, bool]:
    """Language / forced / SDH from the words of a subtitle file name. ``loose`` names aren't the
    movie's name plus tags (English.srt, 2_English.srt, Some Title.en.srt): only their last few
    words are read, so a title word like "It" isn't taken for Italian."""
    words = [w for w in parts if w and not w.isdigit()]
    if loose:
        words = words[-3:]
    lang, forced, sdh = "und", False, False
    for i, w in enumerate(words):
        wl = w.lower()
        if wl in ("sdh", "cc") or (wl == "hi" and lang != "und"):   # Movie.en.hi.srt = hearing impaired
            sdh = True
        elif wl == "forced":
            forced = True
        elif lang == "und":
            code = lang_from_word(wl)
            # loose names: a full language name anywhere in the last words, a 2-3 letter code only as
            # the very last word ("Film.en.srt"), so "It 2017 BluRay.srt" isn't Italian
            tail = words[i + 1:]           # only tags or a region (pt-BR) may follow a short code
            tail_ok = all(t.lower() in ("forced", "sdh", "cc", "hi") or (len(t) == 2 and t.isupper())
                          for t in tail)
            if code != "und" and (not loose or len(wl) > 3 or tail_ok):
                lang = code
    return lang, forced, sdh


def find_sidecar_subtitles(movie: Path) -> list[dict]:
    """Subtitle files that belong to this movie:

    * next to it and named like it: ``Movie.srt``, ``Movie.en.srt``, ``Movie.eng.forced.srt``;
    * in a ``Subs`` / ``Subtitles`` folder next to it, directly or in ``Subs/<movie name>/``
      (``Subs/English.srt``, ``Subs/2_English.srt``);
    * when the movie is the only video in its folder: any other subtitle file there or in its Subs
      folder (``English.srt``), since they can only be for this movie.
    """
    import re as _re
    results, seen = [], set()
    folder = movie.parent
    stem = movie.stem.lower()
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return results
    alone = sum(1 for f in entries if f.is_file() and f.suffix.lower() in MOVIE_EXTS) <= 1

    def add(f: Path, owned: bool):
        ext = f.suffix.lower()
        if not f.is_file() or ext not in SIDECAR_SUB_EXTS or str(f) in seen:
            return
        if ext == ".sub" and (f.with_suffix(".idx").exists() or f.with_suffix(".IDX").exists()):
            return   # VobSub picture data; handled through its .idx file
        name = f.stem
        if name.lower().startswith(stem):
            lang, forced, sdh = _sub_tags(name[len(stem):].split("."), loose=False)
        elif owned or alone:
            lang, forced, sdh = _sub_tags(_re.split(r"[._\-\s\[\]()]+", name), loose=True)
        else:
            return
        seen.add(str(f))
        results.append({
            "path": str(f), "language": lang, "forced": forced, "sdh": sdh, "default": False,
            "bitmap": ext in (".sup", ".idx"),
            "label": LANG_NAMES.get(lang, "Unknown" if lang == "und" else lang.upper()),
        })

    for f in entries:
        add(f, owned=False)
    for d in entries:
        if d.is_dir() and d.name.lower() in SUBS_DIRS:
            try:
                inner = sorted(d.iterdir())
            except OSError:
                continue
            for f in inner:
                if f.is_dir() and f.name.lower() == stem:         # Subs/<movie name>/...
                    try:
                        for g in sorted(f.iterdir()):
                            add(g, owned=True)
                    except OSError:
                        pass
                else:
                    add(f, owned=False)
    return results
