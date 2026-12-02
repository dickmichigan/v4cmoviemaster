"""Picture-based subtitles -> text, via OCR.

Supported formats:
* Blu-ray PGS (``hdmv_pgs_subtitle``): embedded in MKV/M2TS, or standalone ``.sup`` files
* DVD VobSub (``dvd_subtitle``): embedded in MKV/VOB/MP4, or ``.idx`` + ``.sub`` file pairs

PyAV (ffmpeg's libraries) reads the raw subtitle packets from any container.
This module decodes the bitmaps itself because PyAV does not expose the color
palette, and the palette is what tells text pixels apart from outline pixels.
The bitmaps are turned into black-on-white images and recognised in one batch
by Tesseract OCR.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

from .ffmpeg_tools import Cancelled, _NO_WINDOW

SUPPORTED_CODECS = {"hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub"}

# ISO 639-2/B and 639-1 subtitle language tags -> Tesseract traineddata names.
TESS_LANG = {
    "eng": "eng", "en": "eng", "spa": "spa", "es": "spa", "fre": "fra", "fra": "fra", "fr": "fra",
    "ger": "deu", "deu": "deu", "de": "deu", "ita": "ita", "it": "ita", "por": "por", "pt": "por",
    "dut": "nld", "nld": "nld", "nl": "nld", "rus": "rus", "ru": "rus", "jpn": "jpn", "ja": "jpn",
    "kor": "kor", "ko": "kor", "chi": "chi_sim", "zho": "chi_sim", "zh": "chi_sim", "ara": "ara",
    "ar": "ara", "hin": "hin", "hi": "hin", "swe": "swe", "sv": "swe", "nor": "nor", "no": "nor",
    "nob": "nor", "dan": "dan", "da": "dan", "fin": "fin", "fi": "fin", "pol": "pol", "pl": "pol",
    "tur": "tur", "tr": "tur", "gre": "ell", "ell": "ell", "el": "ell", "heb": "heb", "he": "heb",
    "cze": "ces", "ces": "ces", "cs": "ces", "hun": "hun", "hu": "hun", "rum": "ron", "ron": "ron",
    "ro": "ron", "tha": "tha", "th": "tha", "vie": "vie", "vi": "vie", "ind": "ind", "id": "ind",
    "ukr": "ukr", "uk": "ukr", "hrv": "hrv", "srp": "srp", "slv": "slv", "slk": "slk", "bul": "bul",
    "cat": "cat", "est": "est", "lav": "lav", "lit": "lit", "isl": "isl", "msa": "msa", "may": "msa",
}


class OcrError(RuntimeError):
    pass


@dataclass
class Event:
    start: float
    end: Optional[float]
    image: Image.Image          # "L" mode, dark text on white
    top: bool = False           # positioned in the upper part of the screen
    forced: bool = False
    text: str = ""


# ============================================================================ Tesseract
def find_tesseract(configured: str = "") -> Optional[str]:
    if configured and Path(configured).is_file():
        return configured
    exe = "tesseract.exe" if sys.platform == "win32" else "tesseract"
    app = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
    from .ffmpeg_tools import local_data_dir
    candidates = [local_data_dir() / "tesseract" / exe,      # installed from inside the app
                  app / "tesseract" / exe, app / exe]
    if sys.platform == "win32":
        for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                candidates += [Path(base) / "Tesseract-OCR" / exe, Path(base) / "Programs" / "Tesseract-OCR" / exe]
    for c in candidates:
        if c.is_file():
            return str(c)
    return shutil.which("tesseract")


def tesseract_languages(tesseract: str) -> set[str]:
    try:
        r = subprocess.run([tesseract, "--list-langs"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=_NO_WINDOW, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return set()
    lines = (r.stdout + "\n" + r.stderr).splitlines()
    return {ln.strip() for ln in lines if ln.strip() and " " not in ln.strip() and not ln.startswith("List")}


def resolve_language(tesseract: str, lang: str, log=None) -> tuple[str, Optional[str]]:
    """Return (tesseract language, warning or None). Downloads a missing language when it can."""
    available = tesseract_languages(tesseract)
    want = TESS_LANG.get(lang.lower(), lang.lower() if lang.lower() in available else "eng")
    if want in available:
        return want, None
    if lang.lower() not in ("und", "") and want != "eng":
        from .tesseract_setup import ensure_language
        if ensure_language(tesseract, want, log or (lambda m: None)):
            return want, None
    if "eng" in available:
        return "eng", (f"Tesseract language data '{want}' isn't installed and couldn't be downloaded; reading "
                       f"this track with English. Add it in Settings → Subtitle OCR → Add OCR languages.")
    raise OcrError("Tesseract has no language data installed.")


def run_tesseract(tesseract: str, images: list[Image.Image], lang: str,
                  cancel: threading.Event | None = None,
                  on_progress: Callable[[float], None] | None = None) -> list[str]:
    """OCR many images in a single Tesseract run. Pages come back separated by form feeds."""
    if not images:
        return []
    with tempfile.TemporaryDirectory(prefix="v4c_ocr_") as tmp:
        paths = []
        for i, img in enumerate(images):
            p = os.path.join(tmp, f"{i:06d}.png")
            img.save(p)
            paths.append(p)
        texts: list[str] = []
        batch = 200   # keeps progress moving and lets a cancel land quickly
        for b in range(0, len(paths), batch):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            chunk = paths[b:b + batch]
            lst = os.path.join(tmp, "list.txt")
            Path(lst).write_text("\n".join(chunk) + "\n", encoding="utf-8")
            r = subprocess.run(
                [tesseract, lst, "stdout", "-l", lang, "--psm", "6", "-c", "page_separator=\f"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
            )
            if r.returncode != 0:
                raise OcrError(f"Tesseract failed: {r.stderr.strip()[-500:]}")
            pages = r.stdout.split("\f")
            if pages and not pages[-1].strip():
                pages = pages[:-1]
            if len(pages) != len(chunk):   # fall back to one call per image
                pages = []
                for p in chunk:
                    r1 = subprocess.run([tesseract, p, "stdout", "-l", lang, "--psm", "6"],
                                        capture_output=True, text=True, encoding="utf-8",
                                        errors="replace", creationflags=_NO_WINDOW)
                    pages.append(r1.stdout)
            texts += pages
            if on_progress:
                on_progress(len(texts) / len(paths))
        return texts


# ============================================================================ helpers
def _ocr_image(index_img: Image.Image, lum_alpha: list[tuple[int, int]], upscale: int) -> Optional[Image.Image]:
    """Palette-index bitmap -> grayscale image with dark text on white, cropped and padded."""
    lut = [255] * 256
    for i, (lum, alpha) in enumerate(lum_alpha[:256]):
        # Bright, opaque pixels (the letters) go dark. Dark outlines and transparent pixels go white.
        lut[i] = 255 - (lum * alpha) // 255
    gray = index_img.point(lut)
    # Crop to the visible text; faint fade/anti-alias pixels don't count.
    bbox = gray.point(lambda v: 255 if v < 155 else 0).getbbox()
    if not bbox:
        return None
    bw = gray.crop(bbox)
    if upscale > 1:
        # Keep it grayscale: Tesseract's own binarisation beats a hard threshold
        # here, especially on small DVD text (measured: ~96% -> ~98% characters).
        bw = bw.resize((bw.width * upscale, bw.height * upscale), Image.Resampling.BICUBIC)
    canvas = Image.new("L", (bw.width + 40, bw.height + 40), 255)
    canvas.paste(bw, (20, 20))
    return canvas


def _ycbcr_lum(y: int) -> int:
    return max(0, min(255, round((y - 16) * 255 / 219)))


# ============================================================================ PGS
def _pgs_rle(data: bytes, w: int, h: int) -> bytes:
    out = bytearray(w * h)
    i = x = y = 0
    n = len(data)
    while i < n and y < h:
        b = data[i]
        i += 1
        if b:
            if x < w:
                out[y * w + x] = b
            x += 1
            continue
        if i >= n:
            break
        b2 = data[i]
        i += 1
        if b2 == 0:
            x, y = 0, y + 1
            continue
        length = b2 & 0x3F
        if b2 & 0x40:
            length = (length << 8) | data[i]
            i += 1
        color = 0
        if b2 & 0x80:
            color = data[i]
            i += 1
        if color:
            start = y * w + x
            end = min(start + length, y * w + w)
            out[start:end] = bytes([color]) * (end - start)
        x += length
    return bytes(out)


def _pgs_segments(data: bytes):
    """Yield (type, payload, pts_or_None) from a packet (MKV) or a raw .sup file chunk."""
    i, n = 0, len(data)
    while i + 3 <= n:
        pts = None
        if data[i:i + 2] == b"PG":
            if i + 13 > n:
                break
            pts = struct.unpack(">I", data[i + 2:i + 6])[0] / 90000.0
            i += 10
        t = data[i]
        size = struct.unpack(">H", data[i + 1:i + 3])[0]
        yield t, data[i + 3:i + 3 + size], pts
        i += 3 + size


class _PgsDecoder:
    def __init__(self, time_offset: float = 0.0):
        self.time_offset = time_offset   # applied to timestamps read from .sup "PG" headers
        self.palettes: dict[int, list[tuple[int, int]]] = {}
        self.objects: dict[int, dict] = {}
        self.pcs = None
        self.video_h = 1080

    def feed(self, data: bytes, pts: float):
        """Process one display set. Returns ('show', Event) / ('clear', None) / None at END segments."""
        results = []
        for t, p, seg_pts in _pgs_segments(data):
            if seg_pts is not None:
                pts = seg_pts - self.time_offset
            if t == 0x16 and len(p) >= 11:                          # presentation composition
                w, h, _fr, _num, state, _pal_upd, pal_id, nobj = struct.unpack(">HHBHBBBB", p[:11])
                self.video_h = h or self.video_h
                if state & 0x80:                                     # epoch start: reset
                    self.objects.clear()
                objs, off = [], 11
                for _ in range(nobj):
                    oid, _wid, crop, ox, oy = struct.unpack(">HBBHH", p[off:off + 8])
                    off += 8
                    forced = bool(crop & 0x40)
                    if crop & 0x80:
                        off += 8
                    objs.append((oid, ox, oy, forced))
                self.pcs = (pal_id, objs, w, h)
            elif t == 0x14 and len(p) >= 2:                          # palette definition
                pal = self.palettes.setdefault(p[0], [(0, 0)] * 256)
                for k in range(2, len(p) - 4, 5):
                    idx, y, _cr, _cb, a = p[k:k + 5]
                    pal[idx] = (_ycbcr_lum(y), a)
            elif t == 0x15 and len(p) >= 4:                          # object definition
                oid, _ver, seq = struct.unpack(">HBB", p[:4])
                if seq & 0x80:                                       # first fragment
                    ow, oh = struct.unpack(">HH", p[7:11])
                    self.objects[oid] = {"w": ow, "h": oh, "data": bytearray(p[11:])}
                elif oid in self.objects:
                    self.objects[oid]["data"] += p[4:]
            elif t == 0x80:                                          # end of display set
                results.append(self._compose(pts))
        return results

    def _compose(self, pts: float):
        if not self.pcs:
            return None
        pal_id, objs, _vw, vh = self.pcs
        if not objs:
            return ("clear", None)
        palette = self.palettes.get(pal_id, [(0, 0)] * 256)
        placed = []
        for oid, ox, oy, forced in objs:
            o = self.objects.get(oid)
            if not o or not o["w"] or not o["h"]:
                continue
            img = Image.frombytes("L", (o["w"], o["h"]), _pgs_rle(bytes(o["data"]), o["w"], o["h"]))
            placed.append((img, ox, oy, forced))
        if not placed:
            return ("clear", None)
        x0 = min(x for _, x, _, _ in placed)
        y0 = min(y for _, _, y, _ in placed)
        x1 = max(x + i.width for i, x, _, _ in placed)
        y1 = max(y + i.height for i, _, y, _ in placed)
        canvas = Image.new("L", (x1 - x0, y1 - y0), 0)
        for img, x, y, _ in placed:
            canvas.paste(img, (x - x0, y - y0))
        ocr = _ocr_image(canvas, palette, 2 if vh < 700 else 1)
        if ocr is None:
            return ("clear", None)
        ev = Event(pts, None, ocr, top=(y0 + y1) / 2 < vh * 0.4, forced=any(f for *_, f in placed))
        return ("show", ev)


# ============================================================================ DVD / VobSub
def _parse_idx_palette(extradata: bytes) -> list[tuple[int, int, int]]:
    text = extradata.decode("latin-1", errors="replace")
    m = re.search(r"palette:\s*([0-9a-fA-F,\s]+)", text)
    pal = []
    if m:
        for h in re.findall(r"[0-9a-fA-F]{6}", m.group(1))[:16]:
            pal.append((int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)))
    while len(pal) < 16:  # sensible default: 0 black, 1 white, ...
        pal.append((255, 255, 255) if len(pal) % 2 else (0, 0, 0))
    return pal


def _parse_idx_size(extradata: bytes) -> tuple[int, int]:
    m = re.search(rb"size:\s*(\d+)x(\d+)", extradata or b"")
    return (int(m.group(1)), int(m.group(2))) if m else (720, 480)


def _dvd_rle_field(data: bytes, offset: int, w: int, rows: list[int], out: bytearray):
    """Decode 2-bit RLE for the rows of one field into ``out``."""
    pos = offset * 2   # position in nibbles
    nmax = len(data) * 2

    def nib():
        nonlocal pos
        if pos >= nmax:
            return 0
        b = data[pos >> 1]
        v = (b >> 4) if (pos & 1) == 0 else (b & 0x0F)
        pos += 1
        return v

    for row in rows:
        x = 0
        while x < w and pos < nmax:
            v = nib()
            if v < 0x4:
                v = (v << 4) | nib()
                if v < 0x10:
                    v = (v << 4) | nib()
                    if v < 0x40:
                        v = (v << 4) | nib()
                        if v < 0x4:          # run to end of line
                            v |= (w - x) << 2
            length, color = v >> 2, v & 3
            length = min(length, w - x)
            if color:
                s = row * w + x
                out[s:s + length] = bytes([color]) * length
            x += length
        if pos & 1:                          # rows are byte aligned
            pos += 1


def _decode_spu(pkt: bytes, palette16, pts: float, video_h: int) -> list[tuple[str, Optional[Event], float]]:
    if len(pkt) < 4:
        return []
    ctrl = struct.unpack(">H", pkt[2:4])[0]
    colors = [0, 1, 2, 3]
    alphas = [0, 15, 15, 15]
    area = None
    offsets = None
    start_t = stop_t = None
    forced = False
    seen = set()
    while ctrl < len(pkt) - 4 and ctrl not in seen:
        seen.add(ctrl)
        delay, nxt = struct.unpack(">HH", pkt[ctrl:ctrl + 4])
        t = pts + delay * 1024 / 90000.0
        i = ctrl + 4
        while i < len(pkt):
            cmd = pkt[i]
            i += 1
            if cmd == 0x00:
                forced, start_t = True, t
            elif cmd == 0x01:
                start_t = t
            elif cmd == 0x02:
                if delay != 0xFFFF:          # 0xFFFF = "unknown", end at the next subtitle
                    stop_t = t
            elif cmd == 0x03:
                colors = [pkt[i + 1] & 0xF, pkt[i + 1] >> 4, pkt[i] & 0xF, pkt[i] >> 4]
                i += 2
            elif cmd == 0x04:
                alphas = [pkt[i + 1] & 0xF, pkt[i + 1] >> 4, pkt[i] & 0xF, pkt[i] >> 4]
                i += 2
            elif cmd == 0x05:
                b = pkt[i:i + 6]
                x1, x2 = (b[0] << 4) | (b[1] >> 4), ((b[1] & 0xF) << 8) | b[2]
                y1, y2 = (b[3] << 4) | (b[4] >> 4), ((b[4] & 0xF) << 8) | b[5]
                area = (x1, y1, x2, y2)
                i += 6
            elif cmd == 0x06:
                offsets = struct.unpack(">HH", pkt[i:i + 4])
                i += 4
            elif cmd == 0x07:   # colour/contrast change: rare, skip its payload
                size = struct.unpack(">H", pkt[i:i + 2])[0]
                i += size
            else:               # 0xFF end of this control sequence
                break
        if nxt == ctrl:
            break
        ctrl = nxt

    out = []
    if area and offsets and start_t is not None:
        x1, y1, x2, y2 = area
        w, h = x2 - x1 + 1, y2 - y1 + 1
        if 0 < w <= 4096 and 0 < h <= 4096:
            idx = bytearray(w * h)
            _dvd_rle_field(pkt, offsets[0], w, list(range(0, h, 2)), idx)
            _dvd_rle_field(pkt, offsets[1], w, list(range(1, h, 2)), idx)
            img = Image.frombytes("L", (w, h), bytes(idx))
            lum_alpha = []
            for c in range(4):
                r, g, b = palette16[colors[c] & 0xF]
                lum_alpha.append((round(0.299 * r + 0.587 * g + 0.114 * b), alphas[c] * 17))
            ocr = _ocr_image(img, lum_alpha, 2 if video_h < 700 else 1)
            if ocr is not None:
                out.append(("show", Event(start_t, stop_t, ocr, top=(y1 + y2) / 2 < video_h * 0.4,
                                           forced=forced), start_t))
    elif stop_t is not None and start_t is None:
        out.append(("clear", None, stop_t))
    return out


# ============================================================================ main entry
def decode_events(path: str, stream_index: Optional[int], time_offset: float = 0.0,
                  cancel: threading.Event | None = None) -> tuple[list[Event], str]:
    """Read picture subtitle events. ``stream_index`` None = first subtitle stream.

    Returns (events, codec_name). Times are shifted by -``time_offset`` (video start).
    """
    import av  # imported lazily so the rest of the app works without PyAV

    if path.lower().endswith(".sup"):
        return _decode_sup_file(path, time_offset, cancel), "hdmv_pgs_subtitle"

    container = av.open(path)
    try:
        if stream_index is None:
            stream = container.streams.subtitles[0]
        else:
            stream = next(s for s in container.streams if s.index == stream_index)
        codec = stream.codec_context.name
        tb = float(stream.time_base)
        events: list[Event] = []
        if codec in ("pgssub", "hdmv_pgs_subtitle"):
            dec = _PgsDecoder()
            for n, pkt in enumerate(container.demux(stream)):
                if pkt.pts is None or not pkt.size:
                    continue
                if n % 100 == 0 and cancel is not None and cancel.is_set():
                    raise Cancelled()
                t = pkt.pts * tb - time_offset
                for r in dec.feed(bytes(pkt), t):
                    _apply(events, r, t)
            codec = "hdmv_pgs_subtitle"
        elif codec in ("dvdsub", "dvd_subtitle"):
            extra = stream.codec_context.extradata or b""
            palette = _parse_idx_palette(extra)
            _vw, vh = _parse_idx_size(extra)
            for n, pkt in enumerate(container.demux(stream)):
                if pkt.pts is None or not pkt.size:
                    continue
                if n % 100 == 0 and cancel is not None and cancel.is_set():
                    raise Cancelled()
                t = pkt.pts * tb - time_offset
                for kind, ev, at in _decode_spu(bytes(pkt), palette, t, vh):
                    _apply(events, (kind, ev), at)
            codec = "dvd_subtitle"
        else:
            raise OcrError(f"Picture subtitle format '{codec}' isn't supported for OCR (PGS and VobSub are).")
    finally:
        container.close()
    return _finish(events), codec


def _decode_sup_file(path: str, time_offset: float, cancel) -> list[Event]:
    data = Path(path).read_bytes()
    dec = _PgsDecoder(time_offset)
    events: list[Event] = []
    # Group segments into display sets ending at END (0x80) so feed() sees whole sets.
    i, start, n, count = 0, 0, len(data), 0
    while i + 13 <= n and data[i:i + 2] == b"PG":
        size = struct.unpack(">H", data[i + 11:i + 13])[0]
        seg_type = data[i + 10]
        i += 13 + size
        if seg_type == 0x80:
            pts = struct.unpack(">I", data[start + 2:start + 6])[0] / 90000.0 - time_offset
            chunk = data[start:i]
            for r in dec.feed(chunk, pts):
                _apply(events, r, pts)
            start = i
            count += 1
            if count % 100 == 0 and cancel is not None and cancel.is_set():
                raise Cancelled()
    return _finish(events)


def _apply(events: list[Event], result, t: float):
    if result is None:
        return
    kind, ev = result[0], result[1]
    if events and events[-1].end is None:
        if kind == "show" and ev is not None and ev.image.tobytes() == events[-1].image.tobytes():
            return                     # same picture (palette fade / refresh): keep the open event
        events[-1].end = t
    if kind == "show" and ev is not None:
        events.append(ev)


def _finish(events: list[Event]) -> list[Event]:
    events.sort(key=lambda e: e.start)
    for a, b in zip(events, events[1:]):
        if a.end is None or a.end > b.start:
            a.end = b.start
    for e in events:
        if e.end is not None and e.end - e.start > 20:   # runaway durations
            e.end = e.start + 8.0
    if events and events[-1].end is None:
        events[-1].end = events[-1].start + 4.0
    return [e for e in events if e.end - e.start > 0.04]


# ============================================================================ text clean-up & VTT
_FIXES = [
    (re.compile(r"(?<![A-Za-z])\|(?![A-Za-z])"), "I"),      # lone pipe -> I
    (re.compile(r"\|"), "l"),
    (re.compile(r"[‘’`´]"), "'"),
    (re.compile(r"[“”]"), '"'),
    (re.compile(r"(?<=\w)\s+'\s*(?=(s|t|re|ve|ll|d|m)\b)"), "'"),  # "it ' s" -> "it's"
    (re.compile(r"[ \t]{2,}"), " "),
]


def clean_text(text: str) -> str:
    lines = []
    for ln in text.splitlines():
        ln = ln.strip()
        for rx, rep in _FIXES:
            ln = rx.sub(rep, ln)
        if ln and re.search(r"\w", ln):
            lines.append(ln)
    return "\n".join(lines)


def _vtt_time(t: float) -> str:
    t = max(0.0, t)
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{(ms // 60000) % 60:02d}:{(ms // 1000) % 60:02d}.{ms % 1000:03d}"


def write_vtt(events: list[Event], dst: str) -> int:
    out = ["WEBVTT", ""]
    n = 0
    prev = None
    for ev in events:
        if not ev.text:
            continue
        # Merge back-to-back duplicates (OCR'd identical text split across display sets).
        if prev and prev.text == ev.text and ev.start - prev.end < 0.15:
            prev.end = ev.end
            out[-2] = f"{_vtt_time(prev.start)} --> {_vtt_time(prev.end)}" + (" line:10%" if prev.top else "")
            continue
        n += 1
        out.append(f"{_vtt_time(ev.start)} --> {_vtt_time(ev.end)}" + (" line:10%" if ev.top else ""))
        out.append(ev.text.replace("-->", "->"))
        out.append("")
        prev = ev
    Path(dst).write_text("\n".join(out), encoding="utf-8")
    return n


def ocr_to_vtt(path: str, stream_index: Optional[int], dst: str, lang: str, tesseract: str,
               time_offset: float = 0.0, cancel=None, log: Callable[[str], None] = print,
               on_progress: Callable[[float], None] | None = None) -> int:
    events, codec = decode_events(path, stream_index, time_offset, cancel)
    if not events:
        raise OcrError("No subtitle pictures found in this track.")
    tess_lang, warn = resolve_language(tesseract, lang, lambda m: log("  " + m))
    if warn:
        log("  " + warn)
    log(f"  OCR: {len(events)} {codec} pictures, Tesseract language '{tess_lang}'…")
    texts = run_tesseract(tesseract, [e.image for e in events], tess_lang, cancel, on_progress)
    for ev, txt in zip(events, texts):
        ev.text = clean_text(txt)
    return write_vtt(events, dst)
