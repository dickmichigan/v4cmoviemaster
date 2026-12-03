"""Output rules and encode planning.

Every output is an .mp4 with H.264 video (8-bit 4:2:0, square pixels, constant
frame rate) and AAC audio.

Both streams are always re-encoded, even when the source already matches, so
every output is produced the same way and behaves predictably.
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
HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}
# Rough bitrates used when a file doesn't report a stream's bitrate (kbps).
FALLBACK_AUDIO_KBPS = {"aac": 96, "ac3": 448, "eac3": 640, "dts": 1509, "truehd": 3500, "flac": 900,
                       "opus": 64, "mp3": 64, "vorbis": 64, "pcm_s16le": 768, "pcm_s24le": 1152}



# x264 speed preset, chosen by the Encode tab's "Slow encoding (higher quality)" box: "slower" (on,
# like HandBrake's slower) gives noticeably better quality per bit than "medium" at two-pass
# bitrates, for roughly twice the encode time. NVENC gets the matching p6 / p4.
X264_PRESET = "slower"
X264_PRESET_FAST = "medium"
NVENC_PRESET, NVENC_PRESET_FAST = "p6", "p4"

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
    interlaced: bool = False
    hdr: bool = False
    v_kbps: float = 0
    v_kbps_estimated: bool = False
    a_index: Optional[int] = None
    a_codec: str = ""
    a_channels: int = 0
    a_kbps: float = 0
    a_lang: str = ""
    # when the first decoded video frame / audio sample plays (s): the encode keeps exactly this gap
    v_first: Optional[float] = None
    a_first: Optional[float] = None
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
            f"{frac:.1%} of {len(deltas)} frame intervals deviate from {d * 1000:.2f} ms",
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
        src.vfr, src.vfr_detail, _jitter, src.median_fps = detect_vfr(ffprobe, path, duration)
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
    if src.v_index is not None and src.a_index is not None:
        src.v_first = first_frame_time(ffprobe, path, src.v_index)
        src.a_first = first_frame_time(ffprobe, path, src.a_index)
        gap = audio_start_gap(src)
        if gap is not None and abs(gap) >= 0.05:     # (smaller: the usual AAC lead-in)
            src.notes.append(f"the sound starts {abs(gap) * 1000:.0f} ms {'after' if gap > 0 else 'before'} "
                             "the picture (kept as is in the encode)")
    return src


MAX_START_GAP = 10.0          # a bigger gap between the first picture and the first sound is not trusted


def first_frame_time(ffprobe: str, path: str, index: int) -> Optional[float]:
    """When the first decoded frame of stream ``index`` plays, in seconds (None if unknown)."""
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-select_streams", str(index), "-read_intervals", "%+#4",
                            "-show_entries", "frame=best_effort_timestamp_time,pts_time", "-of", "csv=p=0",
                            path], capture_output=True, text=True, creationflags=_NO_WINDOW, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    times = []
    for line in r.stdout.splitlines():
        for v in line.split(","):
            try:
                times.append(float(v))
                break
            except ValueError:
                continue
    return min(times) if times else None


def audio_start_gap(src: Source) -> Optional[float]:
    """Seconds from the first picture to the first sound (negative: the sound starts first), when known."""
    if src.v_first is None or src.a_first is None:
        return None
    gap = src.a_first - src.v_first
    return gap if abs(gap) <= MAX_START_GAP else None


def sync_filters(src: Source, delay_ms: float = 0.0) -> tuple[list[str], list[str]]:
    """(video filters, audio filters) that start both at 0 with the source's own gap between them baked
    in (so no player has to honour an edit list), plus ``delay_ms`` more delay on the sound."""
    shift = (audio_start_gap(src) or 0.0) + delay_ms / 1000.0
    af = ["asetpts=PTS-STARTPTS"]
    if shift >= 0.0005:
        af.append(f"adelay={shift * 1000:.1f}:all=1")
    elif shift <= -0.0005:
        af += [f"atrim=start={-shift:.4f}", "asetpts=PTS-STARTPTS"]
    return ["setpts=PTS-STARTPTS"], af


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
    width: int
    height: int
    projected_kbps: float
    projected_gib: float
    reasons: list[str]
    filters: list[str]
    video_kbps: float = 0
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


CHANNEL_CHOICES = {0: "Source (up to 5.1)", 1: "Mono", 2: "Stereo", 6: "5.1 surround"}
# Common AAC bitrates (for mono/stereo; a 5.1 output automatically gets double).
AUDIO_BITRATES = [64, 96, 112, 128, 160, 192, 224, 256, 320]


def audio_bitrate_items(current: int | None = None) -> list[tuple[str, int]]:
    vals = sorted(set(AUDIO_BITRATES) | ({int(current)} if current else set()))
    return [(f"{v} kbps", v) for v in vals]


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


def plan_version(src: Source, v: dict, has_zscale: bool = True) -> Plan:
    """Everything is re-encoded: H.264 video at the target bitrate, AAC audio."""
    if src.v_index is None:
        raise ValueError("The file has no video stream.")
    out_ch = output_channels(src, v) if src.a_index is not None else 0
    target_v = float(v.get("video_bitrate_kbps", 3200))
    target_a = output_audio_kbps(v, out_ch) if src.a_index is not None else 0
    total = target_v + target_a
    reasons: list[str] = []

    w, h, scaled = _target_size(src, int(v.get("max_width", 1920)), int(v.get("max_height", 1080)))
    filters = []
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
    return Plan(w, h, total, kbps_to_gib(total, src.duration), reasons, filters,
                video_kbps=target_v, audio_channels_out=out_ch, audio_kbps=target_a,
                audio_filters=audio_filters(v) if src.a_index is not None else [])


ENCODE_SPEEDS = (("slow", "Slow (High Quality)"), ("fast", "Fast (Medium Quality)"),
                 ("turbo", "Turbo (Crap Quality)"))


def encode_speed(settings: dict) -> str:
    """The Encode tab's speed: "slow" (the default), "fast" or "turbo" (fast, and one pass only)."""
    sp = settings.get("encode_speed")
    if sp in ("slow", "fast", "turbo"):
        return sp
    return "slow" if settings.get("slow_encoding", True) else "fast"


def build_commands(ffmpeg: str, src_path: str, dst: str, src: Source, v: dict, plan: Plan,
                   passlog: str, slow: bool = True, audio_delay_ms: float = 0.0) -> list[tuple[list[str], float, str]]:
    """Return [(argv, progress_weight, label)]. ``audio_delay_ms`` delays the sound (negative: earlier)."""
    maps = ["-map", f"0:{src.v_index}"]
    if src.a_index is not None:
        maps += ["-map", f"0:{src.a_index}"]
    common_out = ["-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn"]

    br = int(v.get("video_bitrate_kbps", 3200))
    vsync, async_ = sync_filters(src, audio_delay_ms) if src.a_index is not None else ([], [])
    vargs = []
    if vsync or plan.filters:
        vargs += ["-vf", ",".join(vsync + plan.filters)]
    vargs += ["-fps_mode", "cfr", "-r", str(src.fps)]
    if v.get("encoder", "libx264") == "h264_nvenc":
        vargs += ["-c:v", "h264_nvenc", "-preset", NVENC_PRESET if slow else NVENC_PRESET_FAST, "-tune", "hq", "-rc", "vbr",
                  "-b:v", f"{br}k", "-maxrate", f"{br * 2}k", "-bufsize", f"{br * 2}k",
                  "-profile:v", "high"]
        if v.get("two_pass", True):
            vargs += ["-multipass", "fullres"]
    else:
        vargs += ["-c:v", "libx264", "-preset", X264_PRESET if slow else X264_PRESET_FAST,
                  "-b:v", f"{br}k", "-profile:v", "high"]
    extra = (v.get("extra_video_args") or "").strip()
    if extra:
        from .ffmpeg_tools import split_args
        vargs += split_args(extra)

    if src.a_index is None:
        aargs = ["-an"]
    else:
        aargs = []
        if async_ or plan.audio_filters:
            aargs += ["-af", ",".join(async_ + plan.audio_filters)]
        aargs += ["-c:a", "aac", "-b:a", f"{int(plan.audio_kbps)}k", "-ac", str(plan.audio_channels_out)]

    tail = ["-movflags", "+faststart", "-f", "mp4", dst]    # = HandBrake's "Web Optimized"
    if v.get("two_pass", True) and v.get("encoder", "libx264") == "libx264":
        p1 = [ffmpeg, "-i", src_path, "-map", f"0:{src.v_index}", *vargs,
              "-pass", "1", "-passlogfile", passlog, "-an", "-sn", "-dn", "-f", "null", os.devnull]
        p2 = [ffmpeg, "-i", src_path, *maps, *vargs, "-pass", "2", "-passlogfile", passlog,
              *aargs, *common_out, *tail]
        return [(p1, 0.45, "pass 1/2"), (p2, 0.55, "pass 2/2")]
    return [([ffmpeg, "-i", src_path, *maps, *vargs, *aargs, *common_out, *tail], 1.0, "encode")]


def ffmpeg_has_filter(ffmpeg: str, name: str) -> bool:
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True,
                           creationflags=_NO_WINDOW, timeout=30)
        return any(line.split()[1:2] == [name] for line in r.stdout.splitlines() if line.strip())
    except (OSError, subprocess.SubprocessError):
        return False
