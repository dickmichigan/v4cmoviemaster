"""Background analysis of a queued file, and the conversion preview built from it.

Analysis (probe, frame-timing scan, audio bitrate measurement, subtitle discovery and
metadata lookup) runs once, when a file is queued. The preview is recomputed instantly
from that analysis whenever the user tweaks a setting, and the pipeline reuses the same
analysis when the job actually runs.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import bitmap_subs as bs
from . import encoding as enc
from . import ffmpeg_tools as ff
from . import metadata as md
from .config import get_preset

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


def default_overrides(settings: dict, preset_name: str) -> dict:
    preset = get_preset(settings, preset_name)
    return {
        "video_kbps": [int(v.get("video_bitrate_kbps", 0)) for v in preset["versions"][:2]],
        "audio_channels": int(settings.get("default_audio_channels",
                                           preset["versions"][0].get("audio_channels", 2))),
        "volume_db": float(settings.get("default_volume_db", 0.0)),
        "drc": float(settings.get("default_drc", 6.0)),
    }


def effective_versions(settings: dict, preset_name: str, overrides: dict | None) -> list[dict]:
    """The preset's two versions with the per-job tweaks applied."""
    versions = copy.deepcopy(get_preset(settings, preset_name)["versions"][:2])
    o = overrides or default_overrides(settings, preset_name)
    for i, v in enumerate(versions):
        if i < len(o.get("video_kbps", [])) and o["video_kbps"][i]:
            v["video_bitrate_kbps"] = int(o["video_kbps"][i])
        v["audio_channels"] = int(o.get("audio_channels", v.get("audio_channels", 2)))
        v["volume_db"] = float(o.get("volume_db", 0))
        v["drc"] = float(o.get("drc", 0))
    return versions


def lookup_metadata(settings: dict, title: str, year, imdb=None) -> tuple[dict, Optional[str]]:
    try:
        return md.lookup(settings, title, year, imdb), None
    except Exception as e:   # never fatal: fall back to the filename
        return md.empty_metadata(title, year), str(e)


def analyze_file(path: str, settings: dict, title: str, year, imdb=None) -> Analysis:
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
    if settings.get("metadata_provider", "tmdb") != "none":
        a.meta, a.meta_error = lookup_metadata(settings, title, year, imdb)
    else:
        a.meta = md.empty_metadata(title, year)
    a.meta_query = (title, year)
    return a


# ============================================================================ preview
@dataclass
class VersionPreview:
    label: str
    plan: Optional[enc.Plan]
    pills: list[tuple[str, str]] = field(default_factory=list)
    detail: list[str] = field(default_factory=list)


@dataclass
class Preview:
    source: list[tuple[str, str]]
    versions: list[VersionPreview]
    audio: list[tuple[str, str]]
    subtitles: list[tuple[str, str]]
    warnings: list[tuple[str, str]]
    summary: list[tuple[str, str]]       # a few compact pills for the queue list


def _fps(f) -> str:
    v = float(f)
    return f"{v:.3f}".rstrip("0").rstrip(".") if abs(v - round(v)) > 0.001 else f"{round(v)}"


def build_preview(a: Analysis, settings: dict, preset_name: str, overrides: dict | None) -> Preview:
    s = a.source
    warnings: list[tuple[str, str]] = []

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

    # ---- versions
    versions = effective_versions(settings, preset_name, overrides)
    vps = []
    for v in versions:
        vp = VersionPreview(v.get("label", "?"), None)
        try:
            plan = enc.plan_version(s, v, a.has_zscale)
        except ValueError as e:
            warnings.append((ERROR, str(e)))
            vps.append(vp)
            continue
        vp.plan = plan
        if plan.copy_video:
            vp.pills.append((COPY, "Video copy"))
            vp.pills.append((NEUTRAL, f"{plan.width}×{plan.height}"))
            vp.pills.append((NEUTRAL, f"~{plan.video_kbps:.0f}k"))
        else:
            enc_name = "NVENC" if v.get("encoder") == "h264_nvenc" else "x264"
            vp.pills.append((ENCODE, f"H.264 {enc_name}{' 2-pass' if v.get('two_pass', True) else ''}"))
            vp.pills.append((ENCODE if (plan.width, plan.height) != (s.width, s.height) else NEUTRAL,
                             f"{plan.width}×{plan.height}"))
            vp.pills.append((ENCODE, f"{int(v['video_bitrate_kbps'])}k"))
        vp.pills.append((ENCODE if s.vfr and not plan.copy_video else NEUTRAL,
                         f"{_fps(s.fps)} fps CFR"))
        for f in plan.filters:
            if f.startswith("bwdif"):
                vp.pills.append((ENCODE, "Deinterlace"))
            elif f.startswith("zscale"):
                vp.pills.append((ENCODE, "HDR → SDR"))
        if s.a_index is not None:
            if plan.copy_audio:
                vp.pills.append((COPY, f"Audio copy {_ch_name(plan.audio_channels_out)}"))
            else:
                vp.pills.append((AUDIO, f"AAC {plan.audio_kbps:.0f}k {_ch_name(plan.audio_channels_out)}"))
        vp.pills.append((INFO, f"≈ {plan.projected_gib:.2f} GiB" if plan.projected_gib >= 1
                         else f"≈ {plan.projected_gib * 1024:.0f} MiB"))
        vp.detail = [r for r in plan.reasons if not r.startswith("WARNING")]
        for r in plan.reasons:
            if r.startswith("WARNING"):
                warnings.append((ERROR, r.replace("WARNING: ", "")))
        if not plan.copy_video and s.v_kbps and not s.v_kbps_estimated and \
                v["video_bitrate_kbps"] > s.v_kbps * 1.1 and (plan.width * plan.height) >= s.width * s.height:
            warnings.append((WARN, f"{vp.label}: encoding at {int(v['video_bitrate_kbps'])}k but the source is only "
                                   f"~{s.v_kbps:.0f}k, so the file grows with no quality gain"))
        if (plan.width, plan.height) == (s.width, s.height) and \
                (s.width < int(v.get("max_width", 0)) and s.height < int(v.get("max_height", 0))):
            warnings.append((INFO, f"{vp.label}: source is smaller than {v.get('max_width')}×{v.get('max_height')}, "
                                   f"kept at {s.width}×{s.height} (no upscaling)"))
        vps.append(vp)
    if len(vps) == 2 and vps[0].plan and vps[1].plan and \
            (vps[0].plan.width, vps[0].plan.height) == (vps[1].plan.width, vps[1].plan.height):
        warnings.append((WARN, "Both versions come out at the same resolution"))

    # ---- audio
    audio: list[tuple[str, str]] = []
    o = overrides or default_overrides(settings, preset_name)
    if s.a_index is None:
        warnings.append((WARN, "No audio track"))
    else:
        others = [st for st in a.info.get("streams", []) if st.get("codec_type") == "audio"
                  and st["index"] != s.a_index]
        audio.append((AUDIO, f"Track #{s.a_index}{' · ' + s.a_lang if s.a_lang else ''}"))
        if others:
            audio.append((INFO, f"{len(others)} other track{'s' if len(others) > 1 else ''} dropped"))
        out_ch = enc.output_channels(s, versions[0])
        if out_ch < s.a_channels:
            audio.append((ENCODE, f"Downmix {_ch_name(s.a_channels)} → {_ch_name(out_ch)}"))
        if int(o.get("audio_channels", 2)) > s.a_channels and int(o.get("audio_channels", 2)) != 0:
            audio.append((INFO, f"Source is {_ch_name(s.a_channels)} (no upmix)"))
        drc = float(o.get("drc", 0))
        audio.append((ENCODE, f"DRC {drc:g}:1") if drc > 1 else (NEUTRAL, "DRC off"))
        vol = float(o.get("volume_db", 0))
        if vol:
            audio.append((ENCODE, f"Volume {vol:+g} dB"))
        if (drc > 1 or vol) and s.a_codec == "aac":
            audio.append((INFO, "DRC/volume forces audio re-encode"))

    # ---- subtitles
    subs: list[tuple[str, str]] = []
    for st in a.subtitles:
        name = f"{st.get('label') or st['language']}{' (forced)' if st.get('forced') else ''}"
        where = "" if st["source"] == "embedded" else " · file"
        if st["kind"] == "text":
            subs.append((SUB, f"{name} · {st.get('codec', 'text')} → VTT{where}"))
        elif st["kind"] == "ocr":
            fmt = "PGS" if "pgs" in st.get("codec", "") or st.get("codec") == "sup" else "VobSub"
            if not settings.get("ocr_picture_subtitles", True):
                subs.append((WARN, f"{name} · {fmt} skipped (OCR off)"))
            elif not a.tesseract:
                subs.append((WARN, f"{name} · {fmt} skipped"))
            else:
                lang = bs.TESS_LANG.get(st["language"], st["language"])
                subs.append((SUB, f"{name} · {fmt} → OCR → VTT{where}"))
                if lang not in a.tesseract_langs:
                    warnings.append((WARN, f"OCR language '{lang}' not installed. {name} will be read as English"))
        else:
            subs.append((WARN, f"{name} · {st.get('codec')} unsupported"))
    if any(st["kind"] == "ocr" for st in a.subtitles) and not a.tesseract and \
            settings.get("ocr_picture_subtitles", True):
        warnings.append((WARN, "Picture subtitles found but Tesseract OCR isn't installed"))
    if not a.subtitles:
        subs.append((NEUTRAL, "No subtitles"))

    # ---- global
    if s.vfr:
        warnings.append((WARN, f"Variable frame rate source → converted to {_fps(s.fps)} fps CFR"))
    if a.meta_error:
        warnings.append((WARN, f"Metadata: {a.meta_error}"))
    for key, label in (("bunny_storage_zone", "storage zone"), ("bunny_storage_password", "storage password"),
                       ("bunny_cdn_hostname", "CDN hostname")):
        if not settings.get(key):
            warnings.append((ERROR, f"Bunny.net {label} not set (Settings → Bunny.net)"))
            break

    summary = []
    for vp in vps:
        if vp.plan:
            summary.append((COPY if vp.plan.copy_video else ENCODE,
                            f"{vp.label} {'copy' if vp.plan.copy_video else 'encode'}"))
    n_sub = sum(1 for st in a.subtitles if st["kind"] != "unsupported")
    if n_sub:
        summary.append((SUB, f"{n_sub} sub{'s' if n_sub > 1 else ''}"))
    n_warn = sum(1 for k, _ in warnings if k in (WARN, ERROR))
    if n_warn:
        summary.append((ERROR if any(k == ERROR for k, _ in warnings) else WARN,
                        f"{n_warn} warning{'s' if n_warn > 1 else ''}"))
    return Preview(src_pills, vps, audio, subs, warnings, summary)


def _ch_name(n: int) -> str:
    return {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}.get(n, f"{n}ch")
