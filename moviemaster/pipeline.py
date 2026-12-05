"""The per-movie encode job: probe -> metadata -> encode x2 -> subtitles -> package folder.

Uploading is a separate step (library.upload_package): running the queue uploads each movie once it's encoded.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from . import bitmap_subs as bs
from . import encoding as enc
from . import ffmpeg_tools as ff
from . import library as lib
from . import metadata as md
from .analysis import analyze_file, lookup_metadata, resolve_sub_streams, resolve_video_streams
from .config import preset_has_subtitles


class Job:
    """One dropped file. ``search_title``/``search_year`` may be edited before it starts."""

    def __init__(self, path: str, preset_name: str):
        self.path = path
        self.preset_name = preset_name
        guess = md.parse_filename(path)
        self.search_title: str = guess["title"]
        self.search_year = guess["year"]
        self.imdb_hint = guess["imdb_id"]
        self.title_override: str | None = None    # renamed on its queue card (wins over metadata)
        self.status = "Queued"
        self.state = "ready"
        self.progress = 0.0
        self.result: dict | None = None
        self.error: str | None = None
        self.overrides: dict | None = None      # per-job tweaks from the preview panel
        self.analysis = None                    # analysis.Analysis, filled in the background
        self.analysis_error: str | None = None
        self.log: list[str] = []
        self.video_streams: list[dict] | None = None   # per-job output streams (None = preset defaults)
        self.sub_streams: list[dict] | None = None
        self.copy_n = 0                         # 2, 3… = encode as "Title Year (2)" next to an existing copy


class Reporter:
    def __init__(self, log: Callable[[str], None], stage: Callable[[str, float], None]):
        self.log = log
        self.stage = stage


# Share of the job's progress bar for each stage (encoding is split evenly between versions).
W_PROBE, W_ENC, W_SUBS, W_PACK = 0.02, 0.84, 0.13, 0.01


def encode_segments(versions: list[dict]) -> list[tuple[str, float]]:
    """Progress-bar segments for one job: one per video stream (both passes, with the short analysis
    step folded into the first), then one for all subtitle streams plus packaging. The weights match
    exactly how process() reports progress."""
    span = W_ENC / max(1, len(versions))
    segs = [(v.get("label", f"video {i + 1}"), span + (W_PROBE if i == 0 else 0.0))
            for i, v in enumerate(versions)]
    if not segs:
        segs = [("Analyze", W_PROBE)]
    return segs + [("Subtitles", W_SUBS + W_PACK)]


# Running the queue, one bar covers the whole trip: the encode fills the first ENCODE_SHARE of it and
# the upload the rest (the queue card hands its bar on to the encoded movie's card).
ENCODE_SHARE = 0.72


def combine_segments(encode: list[tuple[str, float]], upload: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """One bar's segments: the encode's, scaled to ENCODE_SHARE, then the upload's, scaled to the rest."""
    def scaled(segs, share):
        total = sum(max(w, 0.0) for _, w in segs) or 1.0
        return [(label, share * max(w, 0.0) / total) for label, w in segs]
    return scaled(encode, ENCODE_SHARE) + scaled(upload, 1.0 - ENCODE_SHARE)


def planned_upload_segments(versions: list[dict]) -> list[tuple[str, float]]:
    """Before a movie is encoded: its upload's segments, guessed from the versions' bitrates (the
    encoded card's own segments, from the real file sizes, come out almost the same)."""
    segs = [(f"Upload {v.get('label', f'video {i + 1}')}",
             float(v.get("video_bitrate_kbps") or 2000) + float(v.get("audio_bitrate_kbps") or 128))
            for i, v in enumerate(versions)]
    total = sum(w for _, w in segs) or 1.0
    return [(label, 0.98 * w / total) for label, w in segs] + [("Subtitles & manifest", 0.02)]


def _rate_text(v: dict, plan=None) -> str:
    """How a stream's video is rated, for the log: "3200k", or "RF 22" (Constant Quality)."""
    if enc.is_cq(v):
        return f"RF {enc.stream_rf(v)} (constant quality)"
    return f"{(plan.video_kbps if plan else v['video_bitrate_kbps']):.0f}k"


def job_names(job: Job, settings: dict, meta: dict | None = None) -> dict:
    """The names a job's files get (see library.make_names). Without ``meta``, from what the
    analysis found so far: used to spot duplicates before encoding."""
    if meta is None:
        a = job.analysis
        meta = (a.meta if a is not None and a.meta else None) or \
            md.empty_metadata(job.search_title or Path(job.path).stem, job.search_year)
    return lib.make_names(meta["title"], meta.get("year"), bool(settings.get("shrink_filename_encode", True)), job.copy_n,
                          imdb_id=meta.get("imdb_id") or "", tmdb_id=meta.get("tmdb_id") or "")


def output_folder(job: Job, settings: dict) -> Path:
    names = job_names(job, settings)
    folder = md.safe_name(lib.fmt_names(settings.get("folder_template", "{slug}"), names))
    return Path(settings.get("output_dir") or Path(job.path).parent) / folder


def process(job: Job, settings: dict, rep: Reporter, cancel: threading.Event) -> dict:
    ffmpeg = ff.find_tool("ffmpeg", settings.get("ffmpeg_path", ""))
    ffprobe = ff.find_tool("ffprobe", settings.get("ffprobe_path", ""))
    if not ffmpeg or not ffprobe:
        raise ff.FFmpegError("ffmpeg/ffprobe not found. Put ffmpeg.exe and ffprobe.exe next to the app, "
                             "add them to PATH, or set their paths in Settings.")
    src = Path(job.path)
    versions = resolve_video_streams(settings, job.preset_name, job.overrides, job.video_streams)
    if not versions:
        raise ValueError("This movie has no video streams. Add one in the preview before encoding.")


    def overall(base: float, span: float):
        return lambda p: rep.stage(job.status, base + span * p)

    # 1. Probe / analysis (reused from the queue preview when available) ----
    title, year = job.search_title, job.search_year
    a = job.analysis
    if a is None:
        rep.stage("Analyzing", 0.0)
        a = analyze_file(str(src), settings, title, year, job.imdb_hint, job.preset_name)
        job.analysis = a
    info, duration, srcinfo, has_zscale = a.info, a.duration, a.source, a.has_zscale
    rep.log(f"Runtime: {ff.format_hms(duration)} ({duration:.3f} s)")
    rep.log("Source " + enc.describe_source(srcinfo))
    for note in srcinfo.notes:
        rep.log("  note: " + note)
    if getattr(a, "integrity", None) is not None and a.integrity.damaged:
        rep.log("WARNING: " + a.integrity.summary())
    # now that the source is known: bitrates matched to it, same-resolution streams kept once
    versions = resolve_video_streams(settings, job.preset_name, job.overrides, job.video_streams, srcinfo)
    for v in versions:
        for note in v.get("_matched") or []:
            rep.log(f"{v.get('label')}: {note}")
    if any(v.get("_collapsed") for v in versions):
        rep.log("Streams that would come out at the same resolution are encoded once")

    # 2. Metadata ---------------------------------------------------------
    rep.stage("Metadata", W_PROBE / 2)
    if not title:
        title = ff.embedded_title(info) or src.stem
    if a.meta is None or a.meta_query != (title, year):   # search changed after analysis
        a.meta, a.meta_error = lookup_metadata(settings, title, year, job.imdb_hint)
        a.meta_query = (title, year)
    meta = a.meta
    if getattr(job, "title_override", None):         # renamed on its queue card: that title wins
        meta["title"] = job.title_override
    if a.meta_error:
        rep.log(f"WARNING: metadata lookup failed, using filename: {a.meta_error}")
    else:
        rep.log(f"Metadata ({meta['source']}): {meta['title']} ({meta['year']}) "
                f"imdb={meta['imdb_id']}")

    names = job_names(job, settings, meta)
    slug = names["slug"]
    if names["title"] != names["full_title"] or names["copy"]:   # compressed and/or a copy
        rep.log(f"File names: {lib.base_name(names)}  (the metadata keeps \"{meta['title']}\")")
    folder_name = md.safe_name(lib.fmt_names(settings.get("folder_template", "{slug}"), names))
    work = Path(settings.get("output_dir") or src.parent) / folder_name
    work.mkdir(parents=True, exist_ok=True)
    # Re-encoding: drop the old package.json first, so a cancelled or failed run never
    # leaves a package that looks finished but points at half-written files.
    (work / lib.PACKAGE_FILE).unlink(missing_ok=True)
    rep.log(f"Working folder: {work}")
    o = job.overrides or {}
    rep.log(f"Adjustments: video {', '.join(_rate_text(v) for v in versions)}, "
            f"audio {enc.CHANNEL_CHOICES.get(int(versions[0]['audio_channels']), '?')}, "
            f"volume {float(o.get('volume_db', 0)):+g} dB, DRC "
            f"{str(versions[0]['drc']) + ':1' if versions[0]['drc'] > 1 else 'off'}")

    # 3. Encode the video streams ---------------------------------------
    outputs = []
    used_files: set[str] = set()
    for i, v in enumerate(versions):
        if cancel.is_set():
            raise ff.Cancelled()
        fname = md.safe_name(lib.fmt_names(settings.get("file_template", "{slug}-{suffix}"),
                                           {**names, "suffix": v.get("suffix") or v.get("label") or f"v{i + 1}",
                                            "label": v.get("label", "")}))
        base_name, k = fname, 2
        while fname.lower() in used_files:          # two streams with the same label
            fname, k = f"{base_name}_{k}", k + 1
        used_files.add(fname.lower())
        if v.get("_edits"):
            rep.log(f"{v.get('label')}: stream edits: " +
                    ", ".join(f"{key}={v[key]}" for key in sorted(v["_edits"])))
        dst = work / f"{fname}.mp4"
        plan = enc.plan_version(srcinfo, v, has_zscale)
        rep.log(f"{v.get('label')}: encode -> {dst.name} {plan.width}x{plan.height} "
                f"{float(srcinfo.fps):.3f} fps CFR, {_rate_text(v, plan)} video + "
                f"{plan.audio_kbps:.0f}k AAC, projected {plan.projected_gib:.2f} GiB")
        for r in plan.reasons:
            rep.log("  " + r)
        passlog = work / f".{fname}-2pass"
        speed = enc.encode_speed(settings)
        slow = speed == "slow"
        vv = {**v, "two_pass": False} if speed == "turbo" else v     # turbo: one pass, every stream
        want_gpu = speed in ("fast", "turbo") and bool(settings.get("gpu_acceleration", True))
        gpu = want_gpu and vv.get("encoder", "libx264") == "libx264" and enc.nvenc_available(ffmpeg)
        if gpu:                                  # Fast/Turbo, GPU Acceleration on, an NVIDIA GPU: NVENC
            vv = {**vv, "encoder": "h264_nvenc"}
        cmds = enc.build_commands(ffmpeg, str(src), str(dst), srcinfo, vv, plan, str(passlog), slow=slow,
                                  turbo=speed == "turbo")
        if speed != "slow":
            how = ("Fast encoding (medium quality)" if speed == "fast" else "Turbo encoding") + ": "
            how += ("NVENC (NVIDIA GPU)" if vv.get("encoder") == "h264_nvenc"
                    else f'x264 "{enc.X264_PRESET_TURBO if speed == "turbo" else enc.X264_PRESET_FAST}"')
            how += ", two passes" if speed == "fast" and not enc.is_cq(vv) else ", single pass"
            if vv.get("encoder") != "h264_nvenc":
                how += " (GPU Acceleration is off)" if not want_gpu else " (no NVENC GPU found)"
            rep.log("  " + how)
        base, span, acc = W_PROBE + W_ENC * i / len(versions), W_ENC / len(versions), 0.0
        try:
            for argv, weight, step in cmds:
                job.status = f"{v.get('label')} · {step}"
                rep.stage(job.status, base + span * acc)
                rep.log("  ffmpeg " + " ".join(argv[1:]))
                ff.run_ffmpeg(argv, duration, overall(base + span * acc, span * weight), cancel)
                acc += weight
        finally:
            for f in work.glob(passlog.name + "*"):
                f.unlink(missing_ok=True)

        out_info = ff.probe(ffprobe, str(dst))
        ov = next((st for st in out_info.get("streams", []) if st.get("codec_type") == "video"), {})
        oa = next((st for st in out_info.get("streams", []) if st.get("codec_type") == "audio"), {})
        if ov.get("codec_name") != "h264" or (srcinfo.a_index is not None and oa.get("codec_name") != "aac"):
            raise ff.FFmpegError(f"Output check failed: video={ov.get('codec_name')} audio={oa.get('codec_name')}")
        size = dst.stat().st_size
        kbps = size * 8 / duration / 1000 if duration else 0
        outputs.append({"label": v.get("label", ""), "quality": int(v.get("max_height") or 0) or ov.get("height"),
                        "path": dst, "width": ov.get("width"),
                        "height": ov.get("height"), "size_bytes": size, "bitrate_kbps": round(kbps),
                        "fps": ov.get("r_frame_rate"), "audio_channels": oa.get("channels")})
        rep.log(f"  done: {size / 2**30:.2f} GiB, {kbps:.0f} kbps average, "
                f"{ov.get('width')}x{ov.get('height')} {ov.get('profile', '')} {ov.get('r_frame_rate')} fps")

    # 4. Subtitles --------------------------------------------------------
    subs = []
    base_sub = W_PROBE + W_ENC
    job.status = "Subtitles"
    rep.stage("Subtitles", base_sub)
    used_names: set[str] = set()
    video_start = ff.video_start_time(info)
    tesseract = None
    if settings.get("ocr_picture_subtitles", True):
        tesseract = bs.find_tesseract(settings.get("tesseract_path", ""))

    def sub_name(lang: str, forced: bool, sdh: bool) -> Path:
        base = md.safe_name(lib.fmt_names(settings.get("subtitle_template", "{slug}.{lang}"),
                                          {**names, "lang": lang}))
        base += ("_forced" if forced else "") + ("_sdh" if sdh else "")
        n, k = base, 2
        while n.lower() in used_names:
            n, k = f"{base}_{k}", k + 1
        used_names.add(n.lower())
        return work / f"{n}.vtt"

    def ocr(path: str, stream_index, s: dict, offset: float, what: str) -> bool:
        if not settings.get("ocr_picture_subtitles", True):
            rep.log(f"Skipping {what} ({s['label']}): picture subtitles and OCR is turned off in Settings.")
            return False
        if not tesseract:
            rep.log(f"Skipping {what} ({s['label']}): picture subtitles need Tesseract OCR, which wasn't "
                    f"found. Install it or set its path in Settings -> General.")
            return False
        dst = sub_name(s["language"], s["forced"], s["sdh"])
        job.status = f"OCR {what}"
        rep.log(f"{what} ({s['label']}): OCR -> {dst.name}")
        try:
            n = bs.ocr_to_vtt(path, stream_index, str(dst), s["language"], tesseract, offset, cancel,
                              rep.log, lambda p: rep.stage(job.status, base_sub + W_SUBS * 0.9 * p))
        except ff.Cancelled:
            raise
        except Exception as e:
            rep.log(f"WARNING: OCR of {what} failed: {e}")
            return False
        subs.append({**s, "path": dst})
        rep.log(f"  {n} cues written. OCR text can contain errors, so spot-check {dst.name}.")
        return True

    sub_streams = job.sub_streams
    if sub_streams is None and not preset_has_subtitles(settings, job.preset_name):
        sub_streams = []                      # e.g. the Basic preset: no subtitle tracks
    selected = resolve_sub_streams(a, sub_streams)
    if not selected:
        rep.log("No subtitle streams selected.")
    for s in selected:
        if cancel.is_set():
            raise ff.Cancelled()
        s = {**s, "label": s.get("label") or ff.LANG_NAMES.get(s.get("language", ""), "Unknown"),
             "sdh": bool(s.get("sdh")), "forced": bool(s.get("forced"))}
        if s.get("source") == "embedded":
            what = f"Subtitle #{s['index']} ({s.get('codec')})"
            if s["kind"] == "ocr":
                ocr(str(src), s["index"], s, video_start, what)
                continue
            if s["kind"] != "text":
                rep.log(f"Skipping {what} ({s['label']}): this picture format isn't supported for OCR.")
                continue
            dst = sub_name(s["language"], s["forced"], s["sdh"])
            try:
                ff.extract_subtitle_vtt(ffmpeg, str(src), s["index"], str(dst), duration, video_start, cancel)
                subs.append({**s, "path": dst})
                rep.log(f"{what} ({s['label']}) -> {dst.name}")
            except ff.FFmpegError as e:
                rep.log(f"WARNING: subtitle #{s['index']} failed: {e}")
        else:
            what = f"{'Added' if s.get('source') == 'added' else 'Sidecar'} {Path(s['path']).name}"
            if s["kind"] == "ocr":
                ocr(s["path"], None, s, 0.0, what)
                continue
            dst = sub_name(s["language"], s["forced"], s["sdh"])
            try:
                n_src, n_out = ff.convert_subtitle_file_vtt(ffmpeg, s["path"], str(dst), cancel,
                                                              s.get("language", ""))
                if n_out == 0:
                    rep.log(f"WARNING: {what} ({s['label']}) has no readable subtitle lines, so it was left "
                            f"out. Is it really a subtitle file?")
                    dst.unlink(missing_ok=True)
                    used_names.discard(dst.stem.lower())
                    continue
                subs.append({**s, "path": dst})
                lost = f" (of {n_src}: {n_src - n_out} unreadable)" if n_src > n_out else ""
                rep.log(f"{what} -> {dst.name}: {n_out} lines{lost}")
            except ff.FFmpegError as e:
                rep.log(f"WARNING: subtitle file {s['path']} failed: {e}")

    # 5. Package --------------------------------------------------------
    job.status = "Packaging"
    rep.stage("Packaging", 1.0 - W_PACK)
    data = lib.new_package_data(
        folder=folder_name,
        slug=slug,
        names=names,
        metadata={k: v for k, v in meta.items()},
        runtime_seconds=round(duration, 3),
        runtime_hms=ff.format_hms(duration),
        source={"path": str(src), "filename": src.name,
                "summary": enc.describe_source(srcinfo).split(" | frame timing")[0]},
        preset=job.preset_name,
        adjustments=dict(job.overrides or {}),
        videos=[{**{k: v for k, v in o.items() if k != "path"}, "filename": o["path"].name}
                for o in outputs],
        subtitles=[{"language": s["language"], "label": s.get("label", ""), "filename": s["path"].name,
                    "default": bool(s.get("default")), "forced": bool(s.get("forced")),
                    "sdh": bool(s.get("sdh")), "origin": s.get("codec", ""),
                    **({"source": "OpenSubtitles"} if s.get("origin") == "OpenSubtitles" else {}),
                    **({"main": s["main"]} if "main" in s.get("_edits", ()) else {})} for s in subs],
        streams={"video_edits": [sorted(v.get("_edits", ())) for v in versions],
                 "subtitle_edits": [sorted(s.get("_edits", ())) for s in subs]},
    )
    lib.write_package(work, data)
    rep.log(f"Package ready: {work} ({len(outputs)} videos, {len(subs)} subtitles).")
    rep.stage("Done", 1.0)
    return {"folder": str(work), "title": meta["title"], "year": meta["year"]}
