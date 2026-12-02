"""Spotting damaged source files before they're encoded.

A damaged movie typically plays for a while, then its picture freezes while the sound carries on,
and seeking makes it worse. Re-encoding can't repair that: the damage ends up in the output. The
usual causes, and how they're found here:

* **Corrupt video data** (bad sectors, a broken download or rip): the decoder reports errors.
  Short stretches are decoded at points spread through the file and the errors counted.
* **Video missing while the audio carries on**: no video packets over a stretch that has audio, or
  a video track that ends well before the audio / the file.
* **Broken timestamps**: video timestamps that jump far ahead or go backwards.
* **No keyframes for a long stretch**: a player (and ffmpeg) can't start decoding there, so seeking
  into it freezes.

Only samples are read (ffprobe packet lists and a few seconds of decoding at each point), so a
check takes seconds even for a large remux, not a full read of the file.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field

from .ffmpeg_tools import _NO_WINDOW

WINDOW = 30.0            # seconds of packets read at each sample point
DECODE = 4.0             # seconds decoded at each sample point
POINTS = (0.0, 0.03, 0.12, 0.3, 0.5, 0.7, 0.88, 0.97)   # where, as a share of the runtime
MIN_ERRORS = 3           # decode error lines at one point before it counts as damage
VIDEO_GAP = 3.0          # s without video packets (while audio has them) = missing video
TS_JUMP = 5.0            # s between consecutive video timestamps = a jump
NO_KEYFRAME = 25.0       # s of video without a keyframe (inside one sample window)
EARLY_END = 15.0         # video ending this much (and 2 %) before the audio / file

# decoder messages that mean damaged data (not just unusual but valid streams)
_DAMAGE = re.compile(r"error while decoding|concealing \d+|corrupt|invalid nal|missing picture|"
                     r"no frame!|decode_slice_header error|illegal|out of range|invalid data found|"
                     r"co located POCs unavailable|reference picture missing|cabac|mmco|"
                     r"Could not find ref|non-existing PPS|Error splitting the input", re.I)


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)     # one line each, for the warning
    checked: int = 0                                       # sample points read

    @property
    def damaged(self) -> bool:
        return bool(self.problems)

    def summary(self) -> str:
        return ("This source looks damaged and may produce a broken encode (frozen or glitching "
                "picture, seeking that stalls): " + "; ".join(self.problems))


def _hms(t: float) -> str:
    t = max(0, int(t))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


def _run(cmd: list[str], timeout: float) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW,
                           encoding="utf-8", errors="replace")
        return r.stdout + "\n" + r.stderr
    except (OSError, subprocess.SubprocessError):
        return ""


def _packets(ffprobe: str, path: str, start: float, length: float, v_index: int, a_index):
    """[(stream_index, pts, dts, is_key)] for the video (and audio) stream in [start, start+length)."""
    sel = f"{v_index}" if a_index is None else None
    cmd = [ffprobe, "-v", "error", "-read_intervals", f"{start:.3f}%+{length:.3f}",
           "-show_entries", "packet=stream_index,pts_time,dts_time,flags", "-of", "csv=p=0"]
    if sel is not None:
        cmd += ["-select_streams", sel]
    out = _run(cmd + [path], timeout=60)
    rows = []
    for line in out.splitlines():
        parts = line.strip().split(",")
        if len(parts) < 4 or not parts[0].isdigit():
            continue
        try:
            idx = int(parts[0])
            pts = float(parts[1]) if parts[1] not in ("", "N/A") else None
            dts = float(parts[2]) if parts[2] not in ("", "N/A") else None
        except ValueError:
            continue
        if idx in (v_index, a_index):
            rows.append((idx, pts, dts, "K" in parts[3]))
    return rows


def _decode_errors(ffmpeg: str, path: str, start: float, v_order: int) -> int:
    out = _run([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-i", path,
                "-t", f"{DECODE:.3f}", "-map", f"0:v:{v_order}", "-f", "null", "-"], timeout=120)
    return sum(1 for line in out.splitlines() if _DAMAGE.search(line))


def check(ffmpeg: str, ffprobe: str, path: str, duration: float, v_index: int, a_index=None,
          v_order: int = 0, info: dict | None = None) -> Report:
    """Sample ``path`` for the kinds of damage described above. ``v_index`` / ``a_index`` are the
    absolute stream indexes of the video and audio that will be encoded; ``v_order`` is the video's
    position among the video streams (for ``-map 0:v:N``)."""
    rep = Report()
    if not duration or duration <= 0:
        return rep
    damaged_at, gaps, jumps, backwards, no_key = [], [], [], [], []
    for share in POINTS:
        start = max(0.0, min(duration - min(WINDOW, duration), duration * share))
        length = min(WINDOW, duration - start)
        if length <= 1.0:
            continue
        rep.checked += 1
        pk = _packets(ffprobe, path, start, length, v_index, a_index)
        vid = [p for p in pk if p[0] == v_index and p[1] is not None]
        aud = [p for p in pk if p[0] == a_index and p[1] is not None]
        # video missing while audio carries on
        if aud:
            a0, a1 = min(p[1] for p in aud), max(p[1] for p in aud)
            vts = sorted(p[1] for p in vid)
            if not vts:
                if a1 - a0 > VIDEO_GAP:
                    gaps.append((a0, a1))
            else:
                edges = [a0] + vts + [a1]
                for x, y in zip(edges, edges[1:]):
                    if y - x > VIDEO_GAP and a0 <= x and y <= a1:
                        gaps.append((x, y))
                        break
        # timestamps (in decode order) and keyframes
        dts = [p[2] for p in vid if p[2] is not None]
        for x, y in zip(dts, dts[1:]):
            if y < x - 0.5:
                backwards.append(x)
                break
            if y - x > TS_JUMP:
                jumps.append((x, y))
                break
        keys = sorted(p[1] for p in vid if p[3])
        if vid:
            v0, v1 = min(p[1] for p in vid), max(p[1] for p in vid)
            marks = [v0] + keys + [v1]
            if max(b - a for a, b in zip(marks, marks[1:])) > NO_KEYFRAME:
                no_key.append(v0)
        # decode errors
        if _decode_errors(ffmpeg, path, start, v_order) >= MIN_ERRORS:
            damaged_at.append(start)

    gaps = _merge(gaps)
    jumps = sorted(set((round(x), round(y)) for x, y in jumps))
    if damaged_at:
        rep.problems.append("video decode errors near " + ", ".join(_hms(t) for t in damaged_at[:4]))
    if gaps:
        rep.problems.append("video missing while the sound plays at " +
                            ", ".join(f"{_hms(a)}–{_hms(b)}" for a, b in gaps[:3]))
    if jumps:
        rep.problems.append("video timestamps jump at " + ", ".join(f"{_hms(a)}→{_hms(b)}" for a, b in jumps[:3]))
    if backwards:
        rep.problems.append("video timestamps go backwards near " + ", ".join(_hms(t) for t in backwards[:3]))
    if no_key:
        rep.problems.append(f"no keyframes for over {int(NO_KEYFRAME)} s near " +
                            ", ".join(_hms(t) for t in no_key[:3]))
    end = _video_end(ffprobe, path, duration, v_index, a_index)
    if end is not None:
        v_end, a_end = end
        ref = a_end if a_end is not None else duration
        if ref - v_end > max(EARLY_END, 0.02 * ref):
            rep.problems.append(f"the video stops at {_hms(v_end)} but the "
                                f"{'sound' if a_end is not None else 'file'} runs to {_hms(ref)}")
    return rep


def _merge(spans):
    """Overlapping / repeated (start, end) spans (sample windows overlap in short files) as one."""
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 1.0:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _video_end(ffprobe: str, path: str, duration: float, v_index: int, a_index):
    """Last video and audio timestamps, read from the file's final minute (or None)."""
    start = max(0.0, duration - 60.0)
    pk = _packets(ffprobe, path, start, 120.0, v_index, a_index)
    vid = [p[1] for p in pk if p[0] == v_index and p[1] is not None]
    aud = [p[1] for p in pk if p[0] == a_index and p[1] is not None]
    if not vid and not aud:
        return None
    v_end = max(vid) if vid else start
    return v_end, (max(aud) if aud else None)
