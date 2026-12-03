"""Line a downloaded subtitle up with the movie's own audio.

Subtitles from OpenSubtitles were timed for *some* release of the movie, rarely this exact file, so
they are often a second or two early or late (a different intro or leader), or drift steadily
(made for a 25 fps PAL release while this one runs at 23.976 fps). Both are fixed here:

1. A few minutes of the movie's audio are decoded at three places (start, middle, end), filtered to
   the speech band, and turned into a "someone is talking" signal, 100 values a second.
2. The subtitle becomes an on/off signal (a cue is showing or not) on the same time grid.
3. For each likely frame-rate ratio, the offset that makes the two line up best is found with one
   FFT cross-correlation; the best ratio + offset wins.
4. The shift is only applied when the match is clearly better than any other offset (a sharp peak)
   and clearly better than leaving the file alone; otherwise the subtitle is kept as it was.

A release with scenes added or cut can't be fixed by one shift: ``check_runtime`` flags those so a
different subtitle can be tried.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

RATE = 100                     # signal values per second (10 ms steps)
SAMPLE_RATE = 8000
MAX_SHIFT = 180.0              # seconds either way
WINDOW = 480.0                 # seconds of audio decoded at each of the three places
MIN_CONFIDENCE = 8.0           # peak height in robust standard deviations above the other offsets
# Subtitle time × ratio = movie time. 25/23.976: made for a PAL (sped-up) release, so its times run short.
RATIOS = (1.0, 25 / (24000 / 1001), (24000 / 1001) / 25, 25 / 24, 24 / 25, 24 / (24000 / 1001), (24000 / 1001) / 24)

_TIME = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})")
_ARROW = re.compile(r"^\s*(\d+:\d{1,2}:\d{1,2}[,.]\d{1,3})\s*-->\s*(\d+:\d{1,2}:\d{1,2}[,.]\d{1,3})(.*)$")


@dataclass
class SyncResult:
    offset: float = 0.0          # seconds added (after scaling)
    ratio: float = 1.0
    confidence: float = 0.0
    applied: bool = False
    reason: str = ""

    def describe(self) -> str:
        if not self.applied:
            return self.reason or "kept as it was"
        bits = []
        if abs(self.ratio - 1) > 1e-6:
            bits.append("frame-rate corrected")
        if abs(self.offset) >= 0.05:
            bits.append(f"shifted {self.offset:+.1f} s")
        return "synced to the audio (" + ", ".join(bits) + ")" if bits else "already in sync"


# ---------------------------------------------------------------------------- SRT
def _secs(s: str) -> float:
    h, m, sec, ms = _TIME.match(s.strip()).groups()
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms.ljust(3, "0")) / 1000


def _stamp(x: float) -> str:
    ms = max(0, int(round(x * 1000)))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def cue_times(text: str) -> list[tuple[float, float]]:
    out = []
    for line in text.splitlines():
        m = _ARROW.match(line)
        if m:
            a, b = _secs(m.group(1)), _secs(m.group(2))
            if b > a:
                out.append((a, b))
    return out


def retime(text: str, ratio: float, offset: float) -> str:
    """Every cue time t becomes t × ratio + offset (cues pushed before 0 are dropped)."""
    blocks, out = re.split(r"\n\s*\n", text.strip("\n")), []
    for block in blocks:
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = _ARROW.match(line)
            if m:
                a = _secs(m.group(1)) * ratio + offset
                b = _secs(m.group(2)) * ratio + offset
                if b <= 0:
                    lines = None
                    break
                lines[i] = f"{_stamp(max(0.0, a))} --> {_stamp(b)}{m.group(3)}"
                break
        if lines:
            out.append(lines)
    # renumber: a block that starts with a plain number keeps its place but gets the new count
    for n, lines in enumerate(out, 1):
        if lines and lines[0].strip().isdigit():
            lines[0] = str(n)
    return "\n\n".join("\n".join(x) for x in out) + "\n"


# ---------------------------------------------------------------------------- signals
def _speech_window(ffmpeg: str, path: str, a_index, start: float, length: float) -> np.ndarray:
    """How "speech-like" each 10 ms step of [start, start + length) sounds (an unscaled score)."""
    step = SAMPLE_RATE // RATE
    amap = f"0:{a_index}" if a_index is not None else "0:a:0"
    cmd = [ffmpeg, "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-i", path, "-t", f"{length:.3f}",
           "-map", amap, "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(SAMPLE_RATE),
           "-af", "highpass=f=300,lowpass=f=3400", "-f", "s16le", "-"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    p = subprocess.run(cmd, capture_output=True, timeout=600, creationflags=flags)
    pcm = np.frombuffer(p.stdout, dtype=np.int16)
    n = len(pcm) // step
    if n < RATE * 10:
        return np.zeros(0, np.float32)
    x = pcm[: n * step].astype(np.float32).reshape(n, step)
    power = np.convolve(np.mean(x * x, axis=1), np.ones(4) / 4, mode="same")   # 40 ms: steadier in noise
    loud = np.log10(power + 1.0)
    # Speech comes in syllables: loudness that rises and falls several times a second. Compare each
    # step with the quiet floor around it (the 20th percentile of the surrounding 3 s), so steady
    # music or hum scores low while words stand out.
    k = 3 * RATE
    pad = np.pad(loud, (k // 2, k - k // 2 - 1), mode="edge")
    win = np.lib.stride_tricks.sliding_window_view(pad, k)[:, ::5]
    floor = np.percentile(win, 20, axis=1)
    lift = np.clip(loud - floor, 0, None)
    # syllable rate: how much the loudness moves within ~250 ms (steady tones barely move)
    d = np.abs(np.diff(loud, prepend=loud[0]))
    move = np.convolve(d, np.ones(25) / 25, mode="same")
    return (lift * np.sqrt(move + 1e-3)).astype(np.float32)


def speech_signal(ffmpeg: str, path: str, a_index, duration: float) -> tuple[np.ndarray, np.ndarray]:
    """(score, known): the speech score over the whole movie, and where it was measured."""
    n = int(duration * RATE) + 1
    score, known = np.zeros(n, np.float32), np.zeros(n, bool)
    if duration <= WINDOW * 3.5:
        starts = [0.0]
        length = duration
    else:
        length = WINDOW
        starts = [duration * f - WINDOW / 2 for f in (0.15, 0.5, 0.85)]
    for s in starts:
        w = _speech_window(ffmpeg, path, a_index, max(0.0, s), length)
        if not len(w):
            continue
        a = int(max(0.0, s) * RATE)
        w = w[: n - a]
        # each window on its own scale (one loud action scene mustn't drown the others)
        med = np.median(w)
        mad = np.median(np.abs(w - med)) + 1e-6
        score[a:a + len(w)] = np.clip((w - med) / mad, -3, 8)
        known[a:a + len(w)] = True
    return score, known


def _cue_mask(cues, ratio: float, n: int) -> np.ndarray:
    m = np.zeros(n, np.float32)
    for a, b in cues:
        i, j = int(a * ratio * RATE), int(b * ratio * RATE)
        if j > 0 and i < n:
            m[max(0, i):min(n, j)] = 1.0
    return m


# ---------------------------------------------------------------------------- matching
def find_offset(cues, score: np.ndarray, known: np.ndarray) -> SyncResult:
    n = len(score)
    if not cues or not known.any():
        return SyncResult(reason="no audio to compare with")
    a = np.where(known, score - score[known].mean(), 0.0).astype(np.float64)
    shift = int(MAX_SHIFT * RATE)
    size = 1 << int(np.ceil(np.log2(n + shift + 1)))
    fa = np.fft.rfft(a, size)
    best = None
    base_score = None
    for r in RATIOS:
        m = _cue_mask(cues, r, n + shift)
        if m.sum() < RATE * 30:
            continue
        # c[k] = sum_t a[t] * m[t - k]: how well the cues, moved by k steps, sit on speech
        c = np.fft.irfft(fa * np.conj(np.fft.rfft(m, size)), size)
        lags = np.concatenate([c[size - shift:], c[:shift + 1]])     # k = -shift .. +shift
        # normalise by how much of each placement lands where audio was measured
        cover = np.fft.irfft(np.fft.rfft(known.astype(np.float64), size) * np.conj(np.fft.rfft(m, size)), size)
        cov = np.concatenate([cover[size - shift:], cover[:shift + 1]])
        vals = lags / np.maximum(cov, RATE * 5)
        k = int(np.argmax(vals))
        med = np.median(vals)
        mad = np.median(np.abs(vals - med)) * 1.4826 + 1e-9
        # the peak must stand clear of everything more than 2 s away from it
        far = np.abs(np.arange(len(vals)) - k) > 2 * RATE
        runner = vals[far].max() if far.any() else med
        conf = (vals[k] - med) / mad
        sep = (vals[k] - runner) / mad
        if r == 1.0:
            base_score = (vals[shift] - med) / mad                          # leaving it alone
        # two similar peaks (a release with a scene added or cut) make a weak match, however tall
        cand = SyncResult(offset=(k - shift) / RATE, ratio=r, confidence=float(min(conf, 3 * sep)))
        if best is None or cand.confidence > best.confidence:
            best = cand
    if best is None:
        return SyncResult(reason="too few subtitles to compare")
    if best.confidence < MIN_CONFIDENCE:
        best.reason = "kept as it was (no clear match with the audio)"
        return best
    if best.ratio == 1.0 and abs(best.offset) < 0.1:
        best.reason = "already in sync"
        best.offset = 0.0
        return best
    if base_score is not None and best.confidence - base_score < 1.0:
        best.reason = "already in sync"
        return best
    best.applied = True
    return best


def sync_text(text: str, ffmpeg: str, path: str, a_index, duration: float) -> tuple[str, SyncResult]:
    cues = cue_times(text)
    score, known = speech_signal(ffmpeg, path, a_index, duration)
    res = find_offset(cues, score, known)
    if res.applied:
        return retime(text, res.ratio, res.offset), res
    return text, res


def sync_file(src: Path, dst: Path, ffmpeg: str, path: str, a_index, duration: float) -> SyncResult:
    text = Path(src).read_text(encoding="utf-8")
    new, res = sync_text(text, ffmpeg, path, a_index, duration)
    Path(dst).write_text(new, encoding="utf-8", newline="\n")
    return res


# ---------------------------------------------------------------------------- runtime check
def check_runtime(text_or_cues, duration: float) -> str:
    """'' when the subtitle fits a movie this long, else why it looks made for another cut."""
    cues = cue_times(text_or_cues) if isinstance(text_or_cues, str) else text_or_cues
    if not cues or duration <= 0:
        return ""
    end = max(b for _a, b in cues)
    if end > duration + 60:
        return f"its last line is at {end / 60:.0f} min, after this {duration / 60:.0f} min movie ends (another cut?)"
    if duration > 40 * 60 and end < duration * 0.8 and duration - end > 20 * 60:
        return (f"its last line is at {end / 60:.0f} min, but this movie runs {duration / 60:.0f} min "
                "(another cut?)")
    return ""
