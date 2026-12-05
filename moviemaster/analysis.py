"""Background analysis of a queued file, and the conversion preview built from it.

Analysis (probe, frame-timing scan, audio bitrate measurement, subtitle discovery and
metadata lookup) runs once, when a file is queued. The preview is recomputed instantly
from that analysis whenever the user tweaks a setting, and the pipeline reuses the same
analysis when the job actually runs.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import bitmap_subs as bs
from . import encoding as enc
from . import ffmpeg_tools as ff
from . import metadata as md
from .config import get_preset, preset_has_subtitles

# Pill kinds -> colours are defined in theme.py
COPY, ENCODE, INFO, WARN, ERROR, SUB, AUDIO, NEUTRAL = (
    "copy", "encode", "info", "warn", "error", "sub", "audio", "neutral")


@dataclass
class Analysis:
    info: dict
    duration: float
    source: enc.Source
    subtitles: list[dict]
    has_zscale: bool
    tesseract: Optional[str]
    tesseract_langs: set[str]
    meta: Optional[dict] = None
    meta_query: tuple = ()
    meta_error: Optional[str] = None
    tess_can_add: bool = False       # missing OCR languages can be downloaded automatically
    auto_subs: list = field(default_factory=list)   # streams fetched from OpenSubtitles (file_sub_stream)
    subs_note: str = ""              # what happened with the OpenSubtitles auto-download
    integrity: object = None         # integrity.Report: signs that the source file is damaged
    sub_limit: int = 3               # Settings → General: subtitle tracks added automatically (the best ones)
    sub_lang: str = "eng"            # preferred language: picks the main track first


def default_overrides(settings: dict, preset_name: str) -> dict:
    preset = get_preset(settings, preset_name)
    return {
        "video_kbps": [int(v.get("video_bitrate_kbps", 0)) for v in preset["versions"][:2]],
        "audio_channels": int(settings.get("default_audio_channels",
                                           preset["versions"][0].get("audio_channels", 2))),
        "volume_db": float(settings.get("default_volume_db", 0.0)),
        "drc": float(settings.get("default_drc", 6.0)),
    }


# ============================================================================ streams
# A job's output streams are stored on the job and edited from the preview:
#
#   job.video_streams = [{"preset_index": 0, "edits": {...}},           # a preset version
#                        {"custom": {...version dict...}, "edits": {...}}]  # an added one
#   job.sub_streams   = [{"key": "e3", "edits": {...}},                 # track from analysis
#                        {"key": "x:C:/subs/movie.srt", "file": {...}, "edits": {...}}]
#
# None means "the defaults": every preset version / every usable subtitle track.
# Edits are per stream and never touch the preset; the bottom "defaults" zone (job.overrides)
# still applies to every stream except where a stream overrides the same setting.

VIDEO_FIELDS = ("max_height", "video_bitrate_kbps", "rate_mode", "rf", "encoder", "two_pass",
                "audio_bitrate_kbps", "audio_channels", "drc", "volume_db")
RESOLUTIONS = [2160, 1440, 1080, 720, 576, 480, 360]
CUSTOM_BITRATES = {2160: (12000, 256), 1440: (6000, 192), 1080: (3200, 192), 720: (1600, 128),
                   576: (1200, 128), 480: (900, 128), 360: (600, 96)}


def _even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def size_text(n: float) -> str:
    """A file size as the cards show it: "2.06 GiB", "850 MiB" (Explorer's "GB" / "MB")."""
    return f"{n / 2**30:.2f} GiB" if n >= 2**30 else f"{n / 2**20:.0f} MiB"


def default_video_streams(settings: dict, preset_name: str) -> list[dict]:
    return [{"preset_index": i, "edits": {}}
            for i in range(len(get_preset(settings, preset_name)["versions"][:2]))]


def custom_video_stream(settings: dict, preset_name: str, height: int) -> dict:
    """A new output version at ``height`` (added from the preview's + card)."""
    base = copy.deepcopy(get_preset(settings, preset_name)["versions"][0])
    vk, ak = CUSTOM_BITRATES.get(height, (int(height * 3), 128))
    base.update(label=f"{height}p", suffix=f"{height}p", max_height=height, max_width=_even(height * 16 / 9),
                video_bitrate_kbps=vk, audio_bitrate_kbps=ak)
    return {"custom": base, "edits": {}}


VIDEO_STEP = 100                                     # kbps: video bitrates match the source in these steps
AAC_RATES = (64, 80, 96, 112, 128, 160, 192, 224, 256, 320)   # the usual AAC bitrates (kbps)


def _source_video_cap(kbps: float) -> int:
    """The video bitrate that matches a ``kbps`` source: to the nearest 100k (at least 300k)."""
    return max(300, int(round(kbps / VIDEO_STEP)) * VIDEO_STEP)


def _source_audio_cap(kbps: float) -> int:
    """The AAC bitrate that matches a ``kbps`` source: the nearest usual rate."""
    return min(AAC_RATES, key=lambda r: abs(r - kbps))


def match_source(versions: list[dict], source) -> list[dict]:
    """Fit the streams to the source (``source``: encoding.Source):

    * a preset / default bitrate above the source's is lowered to the source's (to the nearest
      reasonable step: re-encoding can't add quality, it would only make the file bigger). A bitrate
      you set on the stream yourself is left alone.
    * streams that would come out at the same resolution (e.g. a 720p source with a 1080p + 720p
      preset) are kept once: the first one.

    Each changed stream notes what happened in "_matched" (for the preview)."""
    if source is None:
        return versions
    v_src = float(getattr(source, "v_kbps", 0) or 0)
    a_src = float(getattr(source, "a_kbps", 0) or 0)
    for v in versions:
        notes = []
        ed = v.get("_edits", set())
        if v_src > 0 and "video_bitrate_kbps" not in ed:
            cap = _source_video_cap(v_src)
            if int(v["video_bitrate_kbps"]) > cap:
                notes.append(f"video {int(v['video_bitrate_kbps'])}k -> {cap}k to match the source (~{v_src:.0f}k)")
                v["video_bitrate_kbps"] = cap
        if a_src > 0 and getattr(source, "a_index", None) is not None and "audio_bitrate_kbps" not in ed:
            cap = _source_audio_cap(a_src)
            if int(v.get("audio_bitrate_kbps", 0)) > cap:
                notes.append(f"audio {int(v['audio_bitrate_kbps'])}k -> {cap}k to match the source (~{a_src:.0f}k)")
                v["audio_bitrate_kbps"] = cap
        v["_matched"] = notes
    groups: dict = {}                       # output size -> the streams that come out at it
    order = []
    for v in versions:
        try:
            plan = enc.plan_version(source, v, True)
            size = (plan.width, plan.height)
        except Exception:
            size = None
        key = size if size is not None else ("?", id(v))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(v)
    out = []
    for key in order:
        g = groups[key]
        if len(g) == 1:
            out.append(g[0])
            continue
        # one stream at this size: the best bitrate, named after the smallest preset box it fits in
        keep = max(g, key=lambda v: int(v.get("video_bitrate_kbps", 0)))
        w, h = key
        fits = [v for v in g if int(v.get("max_width", 0)) >= w and int(v.get("max_height", 0)) >= h]
        name = min(fits, key=lambda v: int(v.get("max_height", 0))) if fits else keep
        if name is not keep:
            keep["label"], keep["suffix"] = name.get("label"), name.get("suffix")
        keep["_collapsed"] = len(g) - 1
        out.append(keep)
    if len(out) < len(versions) and not out[0].get("_collapsed"):
        out[0]["_collapsed"] = len(versions) - len(out)
    return out


def resolve_video_streams(settings: dict, preset_name: str, overrides: dict | None,
                          streams: list[dict] | None, source=None) -> list[dict]:
    """Effective version dicts for a job: preset/custom base -> job defaults -> stream edits, and
    (with the analysed ``source``) fitted to it (see match_source).

    Each dict also carries "_edits" (set of edited keys) and "_stream" (index in ``streams``).
    """
    preset = get_preset(settings, preset_name)["versions"][:2]
    o = overrides or default_overrides(settings, preset_name)
    streams = default_video_streams(settings, preset_name) if streams is None else streams
    out = []
    for n, st in enumerate(streams):
        if "preset_index" in st:
            i = st["preset_index"]
            if i >= len(preset):
                continue
            v = copy.deepcopy(preset[i])
            kb = o.get("video_kbps", [])
            if i < len(kb) and kb[i]:
                v["video_bitrate_kbps"] = int(kb[i])
        else:
            v = copy.deepcopy(st.get("custom", {}))
        v["audio_channels"] = int(o.get("audio_channels", v.get("audio_channels", 2)))
        v["volume_db"] = float(o.get("volume_db", 0))
        v["drc"] = float(o.get("drc", 0))
        edits = st.get("edits", {})
        v.update(edits)
        if "max_height" in edits:
            h = int(edits["max_height"])
            v["max_width"] = _even(h * 16 / 9)
            v["label"] = v["suffix"] = f"{h}p"
        v["_edits"] = set(edits)
        v["_stream"] = n
        out.append(v)
    return match_source(out, source)


DEFAULT_CONTROLLED = ("audio_channels", "volume_db", "drc")   # set by the defaults zone for every stream


def clear_default_edits(video_streams: list[dict] | None) -> None:
    """Make the defaults zone win again: drop per-stream edits of the settings it controls
    (audio channels, volume, DRC, and the video bitrate of preset streams)."""
    for st in video_streams or []:
        edits = st.get("edits", {})
        for k in DEFAULT_CONTROLLED:
            edits.pop(k, None)
        if "preset_index" in st:
            edits.pop("video_bitrate_kbps", None)


def effective_versions(settings: dict, preset_name: str, overrides: dict | None,
                       streams: list[dict] | None = None) -> list[dict]:
    return resolve_video_streams(settings, preset_name, overrides, streams)


SUB_FIELDS = ("language", "forced", "main")


def sub_key(st: dict) -> str:
    return f"e{st['index']}" if st.get("source") == "embedded" else f"f:{st.get('path')}"


def default_sub_streams(a: "Analysis") -> list[dict]:
    """The subtitle tracks a new movie starts with: the best ``a.sub_limit`` usable ones (main track
    first, then the file's default, then the rest; see library.order_subtitles), in the file's order.
    The others stay available under "+ Add subtitle stream"."""
    from .library import order_subtitles
    usable = [st for st in a.subtitles if st["kind"] != "unsupported"]
    limit = max(0, int(getattr(a, "sub_limit", 3)))
    keep = {id(st) for st in order_subtitles(usable, getattr(a, "sub_lang", "eng") or "eng")[:limit]}
    return [{"key": sub_key(st), "edits": {}} for st in usable if id(st) in keep]


def file_sub_stream(path: str, language: str | None = None, origin: str = "",
                    sdh: bool | None = None, forced: bool | None = None, title: str = "") -> dict:
    """A subtitle file the user added from the preview's + card (or downloaded from OpenSubtitles)."""
    p = Path(path)
    info = {"language": "und", "forced": False, "sdh": False}
    for part in [x.lower() for x in p.stem.split(".")[1:]]:
        if part in ("sdh", "cc") or (part == "hi" and info["language"] != "und"):
            info["sdh"] = True
        elif ff.norm_lang(part) in ff.LANG_NAMES:
            info["language"] = ff.norm_lang(part)
        elif part == "forced":
            info["forced"] = True
    if language:
        info["language"] = ff.norm_lang(language)
    if sdh is not None:
        info["sdh"] = sdh
    if forced is not None:
        info["forced"] = forced
    ext = p.suffix.lower().lstrip(".")
    bitmap = ext in ("sup", "idx")
    return {"key": f"x:{path}", "edits": {}, "file": {
        **info, "path": str(p), "source": "added", "origin": origin, "title": title, "index": None,
        "codec": ext, "default": False, "kind": "ocr" if bitmap else "text", "bitmap": bitmap,
        "label": ff.LANG_NAMES.get(info["language"], "Unknown") if info["language"] != "und" else p.name}}


def resolve_sub_streams(a: "Analysis", streams: list[dict] | None) -> list[dict]:
    """Subtitle tracks the job will produce, with edits applied ("_edits", "_stream" added)."""
    by_key = {sub_key(st): st for st in a.subtitles}
    streams = default_sub_streams(a) if streams is None else streams
    out = []
    for n, st in enumerate(streams):
        base = st.get("file") or by_key.get(st.get("key", ""))
        if not base:
            continue
        sub = dict(base)
        edits = st.get("edits", {})
        sub.update(edits)
        if "language" in edits:
            sub["label"] = ff.LANG_NAMES.get(sub["language"], sub["language"].upper())
        sub["_edits"] = set(edits)
        sub["_stream"] = n
        out.append(sub)
    return out


def lookup_metadata(settings: dict, title: str, year, imdb=None) -> tuple[dict, Optional[str]]:
    try:
        return md.lookup(settings, title, year, imdb), None
    except Exception as e:   # never fatal: fall back to the filename
        return md.empty_metadata(title, year), str(e)


def analyze_file(path: str, settings: dict, title: str, year, imdb=None, preset_name: str | None = None,
                 on_meta=None) -> Analysis:
    # Metadata first (it needs only the name): ``on_meta(meta, error)`` reports it straight away, so the
    # card can say "no metadata" while the slower file checks are still running.
    if settings.get("omdb_api_key", "").strip():
        meta, meta_error = lookup_metadata(settings, title, year, imdb)
    else:
        meta, meta_error = md.empty_metadata(title, year), None
    if on_meta is not None:
        try:
            on_meta(meta, meta_error)
        except Exception:
            pass
    ffmpeg = ff.find_tool("ffmpeg", settings.get("ffmpeg_path", ""))
    ffprobe = ff.find_tool("ffprobe", settings.get("ffprobe_path", ""))
    if not ffmpeg or not ffprobe:
        raise ff.FFmpegError("ffmpeg/ffprobe not found. Set their paths in Settings.")
    info = ff.probe(ffprobe, path)
    duration = ff.runtime_seconds(info)
    src = enc.analyze(ffprobe, path, info, duration, settings.get("preferred_audio_language", ""))
    has_zscale = enc.ffmpeg_has_filter(ffmpeg, "zscale") if src.hdr else True

    tesseract = bs.find_tesseract(settings.get("tesseract_path", "")) \
        if settings.get("ocr_picture_subtitles", True) else None
    langs = bs.tesseract_languages(tesseract) if tesseract else set()

    subs = []
    if settings.get("extract_subtitles", True):
        for s in ff.subtitle_streams(info):
            kind = "text" if s["text_based"] else ("ocr" if s["codec"] in bs.SUPPORTED_CODECS else "unsupported")
            subs.append({**s, "kind": kind, "source": "embedded", "path": path})
    if settings.get("include_sidecar_subtitles", True):
        for s in ff.find_sidecar_subtitles(Path(path)):
            subs.append({**s, "kind": "ocr" if s.get("bitmap") else "text", "source": "sidecar",
                         "codec": Path(s["path"]).suffix.lstrip(".").lower(), "index": None})

    a = Analysis(info, duration, src, subs, has_zscale, tesseract, langs)
    try:
        a.sub_limit = max(0, int(settings.get("max_auto_subtitles", 3)))
    except (TypeError, ValueError):
        a.sub_limit = 3
    a.sub_lang = settings.get("preferred_audio_language") or "eng"
    if settings.get("check_source_damage", True) and src.v_index is not None:
        from . import integrity
        try:
            vids = [st.get("index") for st in info.get("streams", []) if st.get("codec_type") == "video"]
            a.integrity = integrity.check(ffmpeg, ffprobe, path, duration, src.v_index, src.a_index,
                                          vids.index(src.v_index) if src.v_index in vids else 0, info)
        except Exception:
            a.integrity = None          # the check is a courtesy: never let it stop the analysis
    if tesseract and any(st["kind"] == "ocr" for st in subs):
        from .tesseract_setup import can_add_languages
        a.tess_can_add = can_add_languages(tesseract)
    a.meta, a.meta_error = meta, meta_error
    a.meta_query = (title, year)
    if preset_has_subtitles(settings, preset_name):     # (the Basic preset makes no subtitles)
        auto_download_subtitles(a, path, settings)
    return a


def subtitle_video(a: Optional[Analysis], path: str, settings: dict):
    """What OpenSubtitles needs to know about the movie file to rank matches and sync downloads."""
    from . import opensubs
    v = opensubs.Video(path=path, ffmpeg=ff.find_tool("ffmpeg", settings.get("ffmpeg_path", "")) or "")
    if a is not None:
        v.duration = float(a.duration or 0)
        try:
            v.fps = float(a.source.avg_fps or a.source.fps or 0)
        except (TypeError, ValueError, ZeroDivisionError):
            v.fps = 0.0
        v.audio_index = a.source.a_index
    return v


def auto_download_subtitles(a: Analysis, path: str, settings: dict, log=None) -> None:
    """No usable subtitles in or next to the file: fetch the best match from OpenSubtitles for each
    language in Settings → OpenSubtitles (already downloaded files are reused)."""
    from . import opensubs
    if any(st["kind"] != "unsupported" for st in a.subtitles) or not settings.get("extract_subtitles", True):
        return
    if not opensubs.configured(settings):
        a.subs_note = "no-key"
        return
    if not settings.get("opensubtitles_auto", True):
        return
    meta = a.meta or {}
    if not meta or meta.get("source") == "filename":
        # No metadata match: the search would go on the file name alone and could fetch the wrong
        # movie's subtitles. They can still be fetched by hand (+ → Download from OpenSubtitles).
        a.subs_note = "No metadata match, so OpenSubtitles wasn't searched (use + to download subtitles)"
        return
    langs =[ff.norm_lang(x) for x in re.split(r"[,;\s]+", settings.get("opensubtitles_languages") or "eng")
             if x.strip()]
    got, missing, errors = [], [], []
    video = subtitle_video(a, path, settings)
    for lang in dict.fromkeys(langs):
        try:
            r = opensubs.fetch_best(settings, lang, meta.get("imdb_id"), meta.get("title") or "",
                                    meta.get("year"), path, log, video)
        except Exception as e:
            errors.append(str(e))
            break
        if r is None:
            missing.append(ff.LANG_NAMES.get(lang, lang))
            continue
        fpath, res = r
        st = file_sub_stream(str(fpath), res.language, "OpenSubtitles", res.hearing_impaired,
                             res.foreign_parts_only, (res.release or "")[:48])
        a.auto_subs.append(st)
        got.append(f"{ff.LANG_NAMES.get(lang, lang)} ({res.release or res.file_name}"
                   + (f"; {res.note}" if res.note else "") + ")")
    notes = []
    if got:
        notes.append("Downloaded from OpenSubtitles: " + ", ".join(got))
    if missing:
        notes.append("No OpenSubtitles match for " + ", ".join(missing))
    if errors:
        notes.append(errors[0])
    a.subs_note = " · ".join(notes) if notes else ""


# ============================================================================ preview
@dataclass
class PillSpec:
    kind: str
    text: str
    field: Optional[str] = None      # editable setting this pill controls (None = info only)
    edited: bool = False
    tip: str = ""


@dataclass
class VersionPreview:
    index: int                       # position in job.video_streams
    label: str
    plan: Optional[enc.Plan]
    pills: list[PillSpec] = field(default_factory=list)
    detail: list[str] = field(default_factory=list)
    custom: bool = False
    version: dict = field(default_factory=dict)


@dataclass
class SubPreview:
    index: int                       # position in job.sub_streams
    title: str
    pills: list[PillSpec] = field(default_factory=list)
    sub: dict = field(default_factory=dict)


@dataclass
class Preview:
    source: list[tuple[str, str]]
    versions: list[VersionPreview]
    audio: list[tuple[str, str]]
    subtitles: list[SubPreview]
    unused_subs: list[dict]          # source tracks not currently in the output (for the + card)
    warnings: list[tuple[str, str]]
    summary: list[tuple[str, str]]   # a few compact pills for the queue list


def _fps(f) -> str:
    v = float(f)
    return f"{v:.3f}".rstrip("0").rstrip(".") if abs(v - round(v)) > 0.001 else f"{round(v)}"


def sub_format(st: dict) -> str:
    c = str(st.get("codec", ""))
    if st.get("kind") == "ocr":
        return "PGS" if "pgs" in c or c == "sup" else "VobSub"
    return {"subrip": "SRT", "srt": "SRT", "ass": "ASS", "ssa": "SSA", "mov_text": "MP4 text",
            "webvtt": "VTT", "vtt": "VTT"}.get(c, c.upper() or "text")


def build_preview(a: Analysis, settings: dict, preset_name: str, overrides: dict | None,
                  video_streams: list[dict] | None = None, sub_streams: list[dict] | None = None) -> Preview:
    s = a.source
    warnings: list[tuple[str, str]] = []
    if a.integrity is not None and a.integrity.damaged:
        warnings.append((ERROR, a.integrity.summary()))     # elevated (red): output is likely broken

    # ---- source
    src_pills = [(NEUTRAL, ff.format_hms(a.duration))]
    if s.v_index is not None:
        src_pills += [
            (NEUTRAL, f"{s.v_codec.upper()} {s.v_profile.title()}".strip()),
            (NEUTRAL, f"{s.width}×{s.height}"),
            (WARN if s.vfr else NEUTRAL, f"{'VFR ~' if s.vfr else ''}{_fps(s.avg_fps or s.fps) if s.vfr else _fps(s.fps)} fps"),
            (NEUTRAL, s.pix_fmt),
            (NEUTRAL, f"~{s.v_kbps / 1000:.1f} Mbps{'*' if s.v_kbps_estimated else ''}"),
        ]
        if s.hdr:
            src_pills.append((WARN, "HDR"))
        if s.interlaced:
            src_pills.append((WARN, "Interlaced"))
        if s.sar != 1:
            src_pills.append((INFO, f"Anamorphic {s.sar}"))
    if s.a_index is not None:
        src_pills.append((AUDIO, f"{s.a_codec.upper()} {_ch_name(s.a_channels)} ~{s.a_kbps:.0f}k"
                                 + (f" · {s.a_lang}" if s.a_lang else "")))

    # ---- video streams
    versions = resolve_video_streams(settings, preset_name, overrides, video_streams, a.source)
    if any(v.get("_collapsed") for v in versions):
        warnings.append((INFO, "Some streams would come out at the same resolution (the source is "
                               "smaller), so each resolution is encoded once"))
    vps = []
    for v in versions:
        ed = v["_edits"]
        vp = VersionPreview(v["_stream"], v.get("label", "?"), None, version=v,
                            custom="custom" in ((video_streams or [{}])[v["_stream"]] if video_streams else {}))
        try:
            plan = enc.plan_version(s, v, a.has_zscale)
        except ValueError as e:
            warnings.append((ERROR, str(e)))
            vps.append(vp)
            continue
        vp.plan = plan

        def pill(kind, text, fld=None, keys=(), tip=""):
            vp.pills.append(PillSpec(kind, text, fld, any(k in ed for k in (keys or (fld,))), tip))

        scaled = (plan.width, plan.height) != (s.width, s.height)
        pill(ENCODE if scaled else NEUTRAL, f"{plan.width}×{plan.height}", "max_height",
             tip=f"Fits inside {v.get('max_width')}×{v.get('max_height')}")
        pill(ENCODE, f"{int(v['video_bitrate_kbps'])}k video", "video_bitrate_kbps")
        # "x\u200c264": the zero-width non-joiner stops the UI font's contextual alternates from
        # drawing the x between numbers as a multiplication sign ("H.264 ×264").
        enc_name = "NVENC" if v.get("encoder") == "h264_nvenc" else "x\u200c264"
        pill(ENCODE, f"H.264 {enc_name}{' 2-pass' if v.get('two_pass', True) else ''}", "encoder",
             keys=("encoder", "two_pass"))
        pill(ENCODE if s.vfr else NEUTRAL, f"{_fps(s.fps)} fps CFR")
        for f in plan.filters:
            if f.startswith("bwdif"):
                pill(ENCODE, "Deinterlace")
            elif f.startswith("zscale"):
                pill(ENCODE, "HDR → SDR")
        if s.a_index is not None:
            pill(AUDIO, f"AAC {plan.audio_kbps:.0f}k", "audio_bitrate_kbps")
            want = int(v.get("audio_channels", 2))
            out = plan.audio_channels_out
            want_name = "Source layout" if want == 0 else _ch_name(want).capitalize()
            if want == 0:
                text = f"Source layout ({_ch_name(out)})"
            elif out < want:
                text = f"{want_name} → {_ch_name(out)}"      # the source has fewer channels: never upmixed
            else:
                text = want_name
            pill(AUDIO, text, "audio_channels",
                 tip=f"The source only has {_ch_name(s.a_channels)} audio, so it stays {_ch_name(out)} "
                     f"(never upmixed)" if out < (want or 6) and want != 0 else "")
            drc = float(v.get("drc", 0))
            pill(ENCODE if drc > 1 else NEUTRAL, f"DRC {drc:g}:1" if drc > 1 else "DRC off", "drc")
            vol = float(v.get("volume_db", 0))
            pill(ENCODE if vol else NEUTRAL, f"Vol {vol:+g} dB", "volume_db")
        pill(INFO, f"≈ {plan.projected_gib:.2f} GiB" if plan.projected_gib >= 1
             else f"≈ {plan.projected_gib * 1024:.0f} MiB")
        vp.detail = [r for r in plan.reasons if not r.startswith("WARNING")]
        for note in v.get("_matched") or []:          # bitrate lowered to the source's: a note, not a warning
            vp.detail.append(note[0].upper() + note[1:])
        for r in plan.reasons:
            if r.startswith("WARNING"):
                warnings.append((ERROR, r.replace("WARNING: ", "")))
        if s.v_kbps and not s.v_kbps_estimated and \
                v["video_bitrate_kbps"] > s.v_kbps * 1.1 and (plan.width * plan.height) >= s.width * s.height:
            warnings.append((WARN, f"{vp.label}: encoding at {int(v['video_bitrate_kbps'])}k but the source is only "
                                   f"~{s.v_kbps:.0f}k, so the file grows with no quality gain"))
        if (plan.width, plan.height) == (s.width, s.height) and \
                (s.width < int(v.get("max_width", 0)) and s.height < int(v.get("max_height", 0))):
            warnings.append((INFO, f"{vp.label}: source is smaller than {v.get('max_width')}×{v.get('max_height')}, "
                                   f"kept at {s.width}×{s.height} (no upscaling)"))
        vps.append(vp)
    if not vps:
        warnings.append((ERROR, "No video streams: add one before encoding"))
    sizes = [(vp.plan.width, vp.plan.height) for vp in vps if vp.plan]
    if len(sizes) != len(set(sizes)):
        warnings.append((WARN, "Two video streams come out at the same resolution"))

    # ---- audio (source track; per-stream audio settings live on the video cards)
    audio: list[tuple[str, str]] = []
    if s.a_index is None:
        warnings.append((WARN, "No audio track"))
    else:
        others = [st for st in a.info.get("streams", []) if st.get("codec_type") == "audio"
                  and st["index"] != s.a_index]
        audio.append((AUDIO, f"Track #{s.a_index}{' · ' + s.a_lang if s.a_lang else ''}"))
        audio.append((NEUTRAL, f"{s.a_codec.upper()} {_ch_name(s.a_channels)}"))
        if others:
            audio.append((INFO, f"{len(others)} other track{'s' if len(others) > 1 else ''} dropped"))

    # ---- subtitle streams
    if sub_streams is None and not preset_has_subtitles(settings, preset_name):
        sub_streams = []                    # this preset makes no subtitle tracks
    subs_out = resolve_sub_streams(a, sub_streams)
    if subs_out and not any(st.get("main") is True for st in subs_out):
        from .library import order_subtitles
        auto = order_subtitles(subs_out, settings.get("preferred_audio_language") or "eng")[0]
        if auto.get("main") is not False:
            auto["main"] = True          # shown as main, but not an edit (no thick outline)
    used = {sub_key(st) for st in subs_out if st.get("source") != "added"}
    unused = [st for st in a.subtitles if st["kind"] != "unsupported" and sub_key(st) not in used]
    sps = []
    for st in subs_out:
        ed = st["_edits"]
        lang_name = ff.LANG_NAMES.get(str(st.get("language", "")).lower(), "Unknown language")
        where = {"embedded": f"track #{st.get('index')}", "sidecar": "file next to movie",
                 "added": "added file"}.get(st.get("source"), "")
        if st.get("origin"):
            where = st["origin"]
        sp = SubPreview(st["_stream"], f"{lang_name}" + (f"  ·  {st.get('title')}" if st.get("title") else ""),
                        sub=st)
        sp.pills.append(PillSpec(SUB, lang_name, "language", "language" in ed,
                                 f"Language code: {st.get('language')}"))
        sp.pills.append(PillSpec(WARN if st.get("forced") else NEUTRAL,
                                 "Forced only" if st.get("forced") else "Full", "forced", "forced" in ed,
                                 "Forced = only the lines for foreign dialogue/signs"))
        if st.get("main"):
            sp.pills.append(PillSpec("accent", "Main track", "main", "main" in ed,
                                     "Listed first (subtitle_1) and marked default in the manifest"))
        else:
            sp.pills.append(PillSpec(NEUTRAL, "Extra track", "main", "main" in ed,
                                     "Click to make this the main (default) track"))
        fmt = sub_format(st)
        if st["kind"] == "ocr":
            if not settings.get("ocr_picture_subtitles", True):
                sp.pills.append(PillSpec(WARN, f"{fmt} · OCR is off, will be skipped"))
            elif not a.tesseract:
                sp.pills.append(PillSpec(WARN, f"{fmt} · needs Tesseract, will be skipped"))
            else:
                sp.pills.append(PillSpec(INFO, f"{fmt} → OCR → VTT"))
                lang = bs.TESS_LANG.get(st["language"], st["language"])
                if lang not in a.tesseract_langs:
                    if a.tess_can_add:
                        warnings.append((INFO, f"OCR language '{lang}' will be downloaded automatically "
                                               f"for {lang_name}"))
                    else:
                        warnings.append((WARN, f"OCR language '{lang}' not installed. {lang_name} will be read "
                                               f"as English (Settings → Subtitle OCR → Add OCR languages)"))
        else:
            sp.pills.append(PillSpec(INFO, f"{fmt} → VTT"))
        sp.pills.append(PillSpec(NEUTRAL, where, tip=str(st.get("path", ""))))
        sps.append(sp)
    if any(st["kind"] == "ocr" for st in subs_out) and not a.tesseract and \
            settings.get("ocr_picture_subtitles", True):
        warnings.append((WARN, "Picture subtitles selected but Tesseract OCR isn't installed"))
    for st in a.subtitles:
        if st["kind"] == "unsupported":
            warnings.append((INFO, f"Subtitle track #{st.get('index')} ({st.get('codec')}) can't be converted"))

    no_subs_preset = not preset_has_subtitles(settings, preset_name)
    if no_subs_preset:
        warnings.append((INFO, "This preset makes no subtitle tracks (add one with + if you want it)"))
    elif not subs_out and not any(st["kind"] != "unsupported" for st in a.subtitles):
        if a.subs_note == "no-key":
            warnings.append((INFO, "No subtitles in this file. Add an OpenSubtitles API key "
                                   "(Settings → OpenSubtitles) to download them automatically"))
        elif not a.subs_note:
            warnings.append((INFO, "No subtitles in this file"))
    if a.subs_note and a.subs_note != "no-key" and not no_subs_preset:
        bad = a.subs_note.startswith("OpenSubtitles") or "No OpenSubtitles match" in a.subs_note
        warnings.append((WARN if bad and not a.auto_subs else INFO, a.subs_note))

    # ---- global
    if s.vfr:
        warnings.append((WARN, f"Variable frame rate source → converted to {_fps(s.fps)} fps CFR"))
    if a.meta_error:
        warnings.append((WARN, f"Metadata: {a.meta_error}"))

    summary = []
    for vp in vps:
        if vp.plan:
            edited = bool(vp.version.get("_edits"))
            if enc.is_cq(vp.version):            # Constant Quality: the size depends on the movie (no guess yet)
                rate = f"RF {enc.stream_rf(vp.version)} ~?? GiB"
            else:                                # the bitrate, and about how big the file comes out
                rate = f"{vp.plan.video_kbps:.0f}k ~{size_text(vp.plan.projected_gib * 2**30)}"
            summary.append((ENCODE, f"{vp.label} {rate}" + (" *" if edited else "")))
    if sps:
        summary.append((SUB, f"{len(sps)} sub{'s' if len(sps) > 1 else ''}"))
    else:
        summary.append((ERROR, "no subs"))      # no subtitle track chosen (none found, removed, or a no-subtitle preset)
    # (a metadata miss has its own pill on the card: not counted here; the preview still lists it)
    counted = [(k, t) for k, t in warnings if k in (WARN, ERROR) and not str(t).startswith("Metadata:")]
    n_warn = len(counted)
    if n_warn:
        summary.append((ERROR if any(k == ERROR for k, _ in counted) else WARN,
                        f"{n_warn} warning{'s' if n_warn > 1 else ''}"))
    return Preview(src_pills, vps, audio, sps, unused, warnings, summary)


def _ch_name(n: int) -> str:
    return {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}.get(n, f"{n}ch")
