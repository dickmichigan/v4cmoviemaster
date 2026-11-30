"""Output rules and encode planning.

Every output is an .mp4 with H.264 video (8-bit 4:2:0, square pixels, constant
frame rate) and AAC audio.

A stream that already follows these rules is copied untouched instead of
re-encoded, as long as the projected file stays under the version's size
threshold (expressed as an average total bitrate, so it scales with runtime).
The plans are tried in this order, and the first one under the threshold wins:

    copy video + copy audio
    copy video + encode audio
    encode video + copy audio
    encode video + encode audio      (always allowed)
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Optional

from .ffmpeg_tools import _NO_WINDOW

STANDARD_FPS = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30),
                Fraction(48), Fraction(50), Fraction(60000, 1001), Fraction(60)]
COPYABLE_PIX_FMTS = {"yuv420p", "yuvj420p"}
BAD_H264_PROFILES = {"high 10", "high 4:2:2", "high 4:4:4 predictive", "high 10 intra",
                     "high 4:2:2 intra", "high 4:4:4 intra", "cavlc 4:4:4"}
HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}
# Rough bitrates used when a file doesn't report a stream's bitrate (kbps).
FALLBACK_AUDIO_KBPS = {"aac": 96, "ac3": 448, "eac3": 640, "dts": 1509, "truehd": 3500, "flac": 900,
                       "opus": 64, "mp3": 64, "vorbis": 64, "pcm_s16le": 768, "pcm_s24le": 1152}


def kbps_to_gib(kbps: float, seconds: float) -> float:
    return kbps * 1000 * seconds / 8 / 2**30


# ============================================================================ source analysis
@dataclass
class Source:
    duration: float
    v_index: Optional[int] = None
    v_codec: str = ""
    v_profile: str = ""
    pix_fmt: str = ""
    width: int = 0
    height: int = 0
    sar: Fraction = Fraction(1)
    fps: Fraction = Fraction(24000, 1001)
    avg_fps: Optional[Fraction] = None
    vfr: bool = False
    vfr_detail: str = ""
    median_fps: Optional[float] = None
    ts_jitter: bool = False      # CFR but timestamps rounded by the container (e.g. MKV milliseconds)
    interlaced: bool = False
    hdr: bool = False
    v_kbps: float = 0
    v_kbps_estimated: bool = False
    a_index: Optional[int] = None
    a_codec: str = ""
    a_channels: int = 0
    a_kbps: float = 0
    a_lang: str = ""
    notes: list[str] = field(default_factory=list)


def _frac(s) -> Optional[Fraction]:
    try:
        f = Fraction(str(s))
        return f if f > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def _stream_kbps(s: dict) -> Optional[float]:
    for v in (s.get("bit_rate"),
              *(val for k, val in s.get("tags", {}).items() if k.upper() in ("BPS", "BPS-ENG"))):
        try:
            if v and float(v) > 0:
                return float(v) / 1000
        except ValueError:
            pass
    return None


def measure_kbps(ffprobe: str, path: str, index: int, seconds: int = 120) -> Optional[float]:
    """Average bitrate of one stream, measured from packet sizes over the first ``seconds``."""
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", str(index), "-read_intervals", f"%+{seconds}",
             "-show_entries", "packet=size,pts_time", "-of", "csv=p=0", path],
            capture_output=True, text=True, creationflags=_NO_WINDOW, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    total, times = 0, []
    for line in r.stdout.split():
        parts = line.split(",")
        try:
            times.append(float(parts[0]))
            total += int(parts[1])
        except (ValueError, IndexError):
            pass
    if len(times) < 20:
        return None
    span = max(times) - min(times)
    return total * 8 / span / 1000 if span > 1 else None


def detect_vfr(ffprobe: str, path: str, duration: float) -> tuple[bool, str, bool, Optional[float]]:
    """Look at real frame timestamps in two 90 s windows (start and middle of the file)."""
    mid = max(0.0, duration / 2 - 45)
    intervals = "%+90" + (f",{mid:.0f}%+90" if duration > 300 else "")
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-read_intervals", intervals,
             "-show_entries", "packet=pts_time", "-of", "csv=p=0", path],
            capture_output=True, text=True, creationflags=_NO_WINDOW, timeout=180)
    except (OSError, subprocess.SubprocessError):
        return False, "timestamp check failed", True, None
    pts = sorted(float(x) for x in r.stdout.split() if x.replace(".", "", 1).replace("-", "", 1).isdigit())
    deltas = [b - a for a, b in zip(pts, pts[1:]) if 0 < b - a < 1.0]
    if len(deltas) < 50:
        return False, "too few timestamps to judge", True, None
    d = sorted(deltas)[len(deltas) // 2]
    odd = sum(1 for x in deltas if abs(x - d) > max(0.0025, 0.1 * d))
    frac = odd / len(deltas)
    jitter = max(abs(x - d) for x in deltas) > 0.0002
    return (frac > 0.02,
            f"{frac:.1%} of {len(deltas)} frame intervals deviate from {d * 1000:.2f} ms"
            + (", timestamps jitter (will be snapped to an exact frame grid)" if jitter and frac <= 0.02 else ""),
            jitter, 1 / d)


def snap_fps(f: Fraction) -> Fraction:
    best = min(STANDARD_FPS, key=lambda s: abs(float(s) - float(f)))
    return best if abs(float(best) - float(f)) / float(f) < 0.03 else f.limit_denominator(1001)


def analyze(ffprobe: str, path: str, info: dict, duration: float, preferred_lang: str = "") -> Source:
    src = Source(duration=duration)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    audio_kbps = {}
    for a in audios:
        audio_kbps[a["index"]] = (_stream_kbps(a) or measure_kbps(ffprobe, path, a["index"])
                                  or FALLBACK_AUDIO_KBPS.get(a.get("codec_name", ""), 192))

    if video:
        src.v_index = video["index"]
        src.v_codec = video.get("codec_name", "")
        src.v_profile = (video.get("profile") or "").lower()
        src.pix_fmt = video.get("pix_fmt", "")
        src.width, src.height = video.get("width", 0), video.get("height", 0)
        sar = video.get("sample_aspect_ratio", "1:1").replace(":", "/")
        src.sar = _frac(sar) or Fraction(1)
        r = _frac(video.get("r_frame_rate"))
        avg = _frac(video.get("avg_frame_rate"))
        src.avg_fps = avg
        src.interlaced = video.get("field_order", "progressive") in ("tt", "bb", "tb", "bt")
        src.hdr = video.get("color_transfer", "") in HDR_TRANSFERS
        src.vfr, src.vfr_detail, src.ts_jitter, src.median_fps = detect_vfr(ffprobe, path, duration)
        if r and avg and abs(float(r) - float(avg)) / float(avg) > 0.01:
            src.notes.append(f"container frame rates disagree (r={float(r):.3f}, avg={float(avg):.3f})")
        if src.vfr:
            # Use the dominant real frame rate (most common frame interval), never less than the
            # average, so a 24/30 fps mix becomes 30 fps CFR (frames duplicated, none dropped).
            avg_f = float(avg or r or 24)
            dominant = snap_fps(Fraction(src.median_fps or avg_f).limit_denominator(1001))
            if float(dominant) >= avg_f * 0.97:
                src.fps = dominant
            else:
                src.fps = next((f for f in STANDARD_FPS if float(f) >= avg_f * 0.97), Fraction(60))
        else:
            base = avg if (not r or (avg and float(r) > 1.5 * float(avg))) else r
            src.fps = snap_fps(base or Fraction(24000, 1001))
        if float(src.fps) > 60:
            src.fps = Fraction(60)
        kb = _stream_kbps(video)
        if kb is None:
            try:
                total = float(info.get("format", {}).get("bit_rate", 0)) / 1000
            except ValueError:
                total = 0
            if not total and duration:
                total = os.path.getsize(path) * 8 / duration / 1000
            others = sum(audio_kbps.values())
            kb = max(0.0, total - others)
            src.v_kbps_estimated = True
        src.v_kbps = kb

    if audios:
        def score(a):
            tags = {k.lower(): v for k, v in a.get("tags", {}).items()}
            lang = (tags.get("language") or "").lower()
            return (bool(preferred_lang) and lang in _lang_variants(preferred_lang),
                    bool(a.get("disposition", {}).get("default")),
                    -a["index"])
        a = max(audios, key=score)
        src.a_index = a["index"]
        src.a_codec = a.get("codec_name", "")
        src.a_channels = int(a.get("channels") or 2)
        src.a_lang = {k.lower(): v for k, v in a.get("tags", {}).items()}.get("language", "")
        src.a_kbps = audio_kbps[a["index"]]
    return src


def _lang_variants(lang: str) -> set[str]:
    lang = lang.lower().strip()
    groups = [{"en", "eng"}, {"es", "spa"}, {"fr", "fre", "fra"}, {"de", "ger", "deu"}, {"it", "ita"},
              {"pt", "por"}, {"nl", "dut", "nld"}, {"ja", "jpn"}, {"ko", "kor"}, {"zh", "chi", "zho"},
              {"ru", "rus"}, {"sv", "swe"}, {"da", "dan"}, {"no", "nor", "nob"}, {"fi", "fin"}, {"pl", "pol"}]
    for g in groups:
        if lang in g:
            return g
    return {lang}


def describe_source(s: Source) -> str:
    v = (f"video #{s.v_index}: {s.v_codec} {s.v_profile or ''} {s.pix_fmt} {s.width}x{s.height}"
         f"{' SAR ' + str(s.sar) if s.sar != 1 else ''} "
         f"{'VFR' if s.vfr else 'CFR'} {float(s.fps):.3f} fps{' interlaced' if s.interlaced else ''}"
         f"{' HDR' if s.hdr else ''} ~{s.v_kbps:.0f} kbps{' (estimated)' if s.v_kbps_estimated else ''}")
    a = (f"audio #{s.a_index}: {s.a_codec} {s.a_channels}ch ~{s.a_kbps:.0f} kbps {s.a_lang}"
         if s.a_index is not None else "no audio")
    return f"{v} | {a} | frame timing: {s.vfr_detail}"


# ============================================================================ planning
@dataclass
class Plan:
    copy_video: bool
    copy_audio: bool
    width: int
    height: int
    projected_kbps: float
    projected_gib: float
    reasons: list[str]
    filters: list[str]
    video_kbps: float = 0          # copied stream's bitrate, or the encode target
    audio_channels_out: int = 0
    audio_kbps: float = 0
    audio_filters: list[str] = field(default_factory=list)


def _target_size(src: Source, max_w: int, max_h: int) -> tuple[int, int, bool]:
    """Display size in square pixels, fitted inside max_w x max_h, even dimensions."""
    disp_w = src.width * float(src.sar)
    disp_h = float(src.height)
    scale = min(1.0, max_w / disp_w if disp_w else 1, max_h / disp_h if disp_h else 1)
    w = max(2, int(round(disp_w * scale / 2)) * 2)
    h = max(2, int(round(disp_h * scale / 2)) * 2)
    return w, h, (w, h) != (src.width, src.height)


def video_copy_blockers(src: Source, v: dict) -> list[str]:
    max_w, max_h = int(v.get("max_width", 1920)), int(v.get("max_height", 1080))
    b = []
    if src.v_codec != "h264":
        b.append(f"codec is {src.v_codec}, not H.264")
    if src.pix_fmt not in COPYABLE_PIX_FMTS:
        b.append(f"pixel format {src.pix_fmt} (needs 8-bit 4:2:0)")
    if src.v_profile in BAD_H264_PROFILES:
        b.append(f"profile {src.v_profile} doesn't play in browsers")
    if src.vfr:
        b.append("variable frame rate")
    if src.interlaced:
        b.append("interlaced")
    if src.sar != 1:
        b.append("non-square pixels")
    if src.width > max_w or src.height > max_h:
        b.append(f"{src.width}x{src.height} is larger than {max_w}x{max_h}")
    if src.hdr:
        b.append("HDR")
    return b


CHANNEL_CHOICES = {0: "Source (up to 5.1)", 1: "Mono", 2: "Stereo", 6: "5.1 surround"}


def output_channels(src: Source, v: dict) -> int:
    """Channels of the output audio: never upmixes, 0 = keep the source layout (max 5.1)."""
    want = int(v.get("audio_channels", 2))
    src_ch = src.a_channels or 2
    return min(src_ch, 6) if want == 0 else min(src_ch, want)


def output_audio_kbps(v: dict, channels: int) -> float:
    """The configured AAC bitrate is for stereo/mono. Surround gets twice that."""
    base = float(v.get("audio_bitrate_kbps", 192))
    return base * 2 if channels > 2 else base


def audio_filters(v: dict) -> list[str]:
    """DRC (compressor ratio N:1, 0/1 = off) followed by a volume boost and a safety limiter."""
    out = []
    drc = float(v.get("drc", 0) or 0)
    boost = float(v.get("volume_db", 0) or 0)
    if drc > 1:
        # Night-mode style: compress everything above -24 dBFS, then win back part of the
        # reduction as make-up gain so dialogue ends up louder rather than explosions quieter.
        makeup_db = 0.4 * 24 * (1 - 1 / drc)
        out.append(f"acompressor=threshold=-24dB:ratio={drc:g}:attack=20:release=250:"
                   f"makeup={10 ** (makeup_db / 20):.3f}")
    if boost:
        out.append(f"volume={boost:+g}dB")
    if out:
        out.append("alimiter=limit=0.97:level=disabled")
    return out


def audio_copy_blockers(src: Source, v: dict) -> list[str]:
    b = []
    if src.a_codec != "aac":
        b.append(f"codec is {src.a_codec}, not AAC")
    want = int(v.get("audio_channels", 2))
    if src.a_channels > (6 if want == 0 else want):
        b.append(f"{src.a_channels} channels → {CHANNEL_CHOICES.get(want, want)}")
    if audio_filters(v):
        b.append("volume boost / DRC needs re-encoding")
    return b


def plan_version(src: Source, v: dict, has_zscale: bool = True) -> Plan:
    if src.v_index is None:
        raise ValueError("The file has no video stream.")
    out_ch = output_channels(src, v) if src.a_index is not None else 0
    target_v = float(v.get("video_bitrate_kbps", 3200))
    target_a = output_audio_kbps(v, out_ch) if src.a_index is not None else 0
    limit = float(v.get("max_total_kbps", 0)) or float("inf")
    allow = bool(v.get("allow_copy", True))

    vb = video_copy_blockers(src, v)
    ab = audio_copy_blockers(src, v) if src.a_index is not None else ["no audio"]
    reasons = []
    if not allow:
        reasons.append("stream copy disabled for this version")

    candidates = []
    for cv in (True, False):
        for ca in (True, False):
            if (cv and (vb or not allow)) or (ca and (ab or not allow)):
                continue
            total = (src.v_kbps if cv else target_v) + (src.a_kbps if ca else target_a)
            candidates.append((cv, ca, total))
    chosen = None
    for cv, ca, total in candidates:
        if total <= limit or (not cv and not ca):
            chosen = (cv, ca, total)
            break
        reasons.append(f"rejected {'copy' if cv else 'encode'} video + {'copy' if ca else 'encode'} audio: "
                       f"{total:.0f} kbps > {limit:.0f} kbps threshold")
    cv, ca, total = chosen  # type: ignore[misc]
    if vb and allow:
        reasons.insert(0, "video must be re-encoded: " + "; ".join(vb))
    if ab and allow and src.a_index is not None:
        reasons.insert(0, "audio must be re-encoded: " + "; ".join(ab))

    w, h, scaled = _target_size(src, int(v.get("max_width", 1920)), int(v.get("max_height", 1080)))
    filters = []
    if not cv:
        if src.interlaced:
            filters.append("bwdif=mode=send_frame")
        if src.hdr:
            if has_zscale:
                filters.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                               "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv")
            else:
                reasons.append("WARNING: HDR source but this ffmpeg has no zscale filter; colors will look washed out")
        if scaled or src.sar != 1:
            filters.append(f"scale={w}:{h}:flags=lanczos")
        filters.append("setsar=1")
        filters.append("format=yuv420p")
    else:
        w, h = src.width, src.height
    return Plan(cv, ca, w, h, total, kbps_to_gib(total, src.duration), reasons, filters,
                video_kbps=src.v_kbps if cv else target_v,
                audio_channels_out=(src.a_channels if ca else out_ch),
                audio_kbps=(src.a_kbps if ca else target_a),
                audio_filters=[] if ca else audio_filters(v))


def build_commands(ffmpeg: str, src_path: str, dst: str, src: Source, v: dict, plan: Plan,
                   passlog: str) -> list[tuple[list[str], float, str]]:
    """Return [(argv, progress_weight, label)]."""
    maps = ["-map", f"0:{src.v_index}"]
    if src.a_index is not None:
        maps += ["-map", f"0:{src.a_index}"]
    common_out = ["-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn"]

    if plan.copy_video:
        vargs = ["-c:v", "copy", "-tag:v", "avc1"]
        if src.ts_jitter:
            # MKV stores times in whole milliseconds, so a copied 23.976 fps stream would carry
            # 41/42 ms frame gaps into the MP4. Snap every timestamp to the exact frame grid.
            f = f"({src.fps})"
            vargs += ["-bsf:v", f"setts=time_base=1/{f}:pts=round(PTS*TB*{f}):dts=round(DTS*TB*{f}):duration=1"]
    else:
        br = int(v.get("video_bitrate_kbps", 3200))
        vargs = []
        if plan.filters:
            vargs += ["-vf", ",".join(plan.filters)]
        vargs += ["-fps_mode", "cfr", "-r", str(src.fps)]
        if v.get("encoder", "libx264") == "h264_nvenc":
            vargs += ["-c:v", "h264_nvenc", "-preset", "p6", "-tune", "hq", "-rc", "vbr",
                      "-b:v", f"{br}k", "-maxrate", f"{br * 2}k", "-bufsize", f"{br * 2}k",
                      "-profile:v", "high"]
            if v.get("two_pass", True):
                vargs += ["-multipass", "fullres"]
        else:
            vargs += ["-c:v", "libx264", "-preset", v.get("x264_preset", "medium"),
                      "-b:v", f"{br}k", "-profile:v", "high"]
        extra = (v.get("extra_video_args") or "").strip()
        if extra:
            from .ffmpeg_tools import split_args
            vargs += split_args(extra)

    if src.a_index is None:
        aargs = ["-an"]
    elif plan.copy_audio:
        aargs = ["-c:a", "copy"]
    else:
        aargs = []
        if plan.audio_filters:
            aargs += ["-af", ",".join(plan.audio_filters)]
        aargs += ["-c:a", "aac", "-b:a", f"{int(plan.audio_kbps)}k", "-ac", str(plan.audio_channels_out)]

    tail = ["-movflags", "+faststart", "-f", "mp4", dst]
    two_pass_x264 = (not plan.copy_video and v.get("two_pass", True)
                     and v.get("encoder", "libx264") == "libx264")
    if two_pass_x264:
        p1 = [ffmpeg, "-i", src_path, "-map", f"0:{src.v_index}", *vargs,
              "-pass", "1", "-passlogfile", passlog, "-an", "-sn", "-dn", "-f", "null", os.devnull]
        p2 = [ffmpeg, "-i", src_path, *maps, *vargs, "-pass", "2", "-passlogfile", passlog,
              *aargs, *common_out, *tail]
        return [(p1, 0.45, "pass 1/2"), (p2, 0.55, "pass 2/2")]
    return [([ffmpeg, "-i", src_path, *maps, *vargs, *aargs, *common_out, *tail], 1.0,
             "remux" if plan.copy_video else "encode")]


def ffmpeg_has_filter(ffmpeg: str, name: str) -> bool:
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True,
                           creationflags=_NO_WINDOW, timeout=30)
        return any(line.split()[1:2] == [name] for line in r.stdout.splitlines() if line.strip())
    except (OSError, subprocess.SubprocessError):
        return False
