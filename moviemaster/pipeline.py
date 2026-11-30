"""The per-movie job: probe -> metadata -> encode x2 -> subtitles -> upload -> manifest."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import bitmap_subs as bs
from . import encoding as enc
from . import ffmpeg_tools as ff
from . import metadata as md
from .bunny import BunnyStorage
from .analysis import analyze_file, effective_versions, lookup_metadata
from .config import load_template_text
from .manifest import render_manifest

MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mkv": "video/x-matroska",
        ".mov": "video/quicktime", ".vtt": "text/vtt", ".json": "application/json"}


class Job:
    """One dropped file. ``search_title``/``search_year`` may be edited before it starts."""

    def __init__(self, path: str, preset_name: str):
        self.path = path
        self.preset_name = preset_name
        guess = md.parse_filename(path)
        self.search_title: str = guess["title"]
        self.search_year = guess["year"]
        self.imdb_hint = guess["imdb_id"]
        self.status = "Queued"
        self.state = "ready"
        self.progress = 0.0
        self.result: dict | None = None
        self.error: str | None = None
        self.overrides: dict | None = None      # per-job tweaks from the preview panel
        self.analysis = None                    # analysis.Analysis, filled in the background
        self.analysis_error: str | None = None
        self.log: list[str] = []


class Reporter:
    def __init__(self, log: Callable[[str], None], stage: Callable[[str, float], None]):
        self.log = log
        self.stage = stage


def _fmt(template: str, values: dict) -> str:
    class Safe(dict):
        def __missing__(self, k):
            return ""
    return template.format_map(Safe(values))


def process(job: Job, settings: dict, rep: Reporter, cancel: threading.Event) -> dict:
    ffmpeg = ff.find_tool("ffmpeg", settings.get("ffmpeg_path", ""))
    ffprobe = ff.find_tool("ffprobe", settings.get("ffprobe_path", ""))
    if not ffmpeg or not ffprobe:
        raise ff.FFmpegError("ffmpeg/ffprobe not found. Put ffmpeg.exe and ffprobe.exe next to the app, "
                             "add them to PATH, or set their paths in Settings.")
    src = Path(job.path)
    versions = effective_versions(settings, job.preset_name, job.overrides)

    # Weights of each stage in the overall progress bar.
    W_PROBE, W_ENC, W_SUBS, W_UP = 0.02, 0.68, 0.05, 0.25

    def overall(base: float, span: float):
        return lambda p: rep.stage(job.status, base + span * p)

    # 1. Probe / analysis (reused from the queue preview when available) ----
    title, year = job.search_title, job.search_year
    a = job.analysis
    if a is None:
        rep.stage("Analyzing", 0.0)
        a = analyze_file(str(src), settings, title, year, job.imdb_hint)
        job.analysis = a
    info, duration, srcinfo, has_zscale = a.info, a.duration, a.source, a.has_zscale
    rep.log(f"Runtime: {ff.format_hms(duration)} ({duration:.3f} s)")
    rep.log("Source " + enc.describe_source(srcinfo))
    for note in srcinfo.notes:
        rep.log("  note: " + note)

    # 2. Metadata ---------------------------------------------------------
    rep.stage("Metadata", W_PROBE / 2)
    if not title:
        title = ff.embedded_title(info) or src.stem
    if a.meta is None or a.meta_query != (title, year):   # search changed after analysis
        a.meta, a.meta_error = lookup_metadata(settings, title, year, job.imdb_hint)
        a.meta_query = (title, year)
    meta = a.meta
    if a.meta_error:
        rep.log(f"WARNING: metadata lookup failed, using filename: {a.meta_error}")
    else:
        rep.log(f"Metadata ({meta['source']}): {meta['title']} ({meta['year']}) "
                f"imdb={meta['imdb_id']} tmdb={meta['tmdb_id']}")

    slug = md.slugify(f"{meta['title']} {meta['year'] or ''}")
    names = {"title": md.safe_name(meta["title"]), "year": meta["year"] or "", "slug": slug,
             "imdb_id": meta["imdb_id"] or "", "tmdb_id": meta["tmdb_id"] or ""}
    folder_name = md.safe_name(_fmt(settings.get("folder_template", "{title} ({year})"), names)
                               .replace("()", "").strip())
    work = Path(settings.get("output_dir") or src.parent) / folder_name
    work.mkdir(parents=True, exist_ok=True)
    rep.log(f"Working folder: {work}")
    o = job.overrides or {}
    rep.log(f"Adjustments: video {', '.join(str(v['video_bitrate_kbps']) + 'k' for v in versions)}, "
            f"audio {enc.CHANNEL_CHOICES.get(int(versions[0]['audio_channels']), '?')}, "
            f"volume {float(o.get('volume_db', 0)):+g} dB, DRC "
            f"{str(versions[0]['drc']) + ':1' if versions[0]['drc'] > 1 else 'off'}")

    # 3. Encode the two versions -----------------------------------------
    outputs = []
    for i, v in enumerate(versions):
        if cancel.is_set():
            raise ff.Cancelled()
        fname = md.safe_name(_fmt(settings.get("file_template", "{slug}-{suffix}"),
                                  {**names, "suffix": v.get("suffix") or v.get("label") or f"v{i + 1}",
                                   "label": v.get("label", "")}))
        dst = work / f"{fname}.mp4"
        plan = enc.plan_version(srcinfo, v, has_zscale)
        mode = (f"video {'COPY' if plan.copy_video else 'ENCODE'} + "
                f"audio {'none' if srcinfo.a_index is None else 'COPY' if plan.copy_audio else 'ENCODE'}")
        rep.log(f"{v.get('label')}: {mode} -> {dst.name} {plan.width}x{plan.height} "
                f"{float(srcinfo.fps):.3f} fps CFR, projected {plan.projected_kbps:.0f} kbps "
                f"= {plan.projected_gib:.2f} GiB (threshold {v.get('max_total_kbps')} kbps)")
        for r in plan.reasons:
            rep.log("  " + r)
        passlog = work / f".{fname}-2pass"
        cmds = enc.build_commands(ffmpeg, str(src), str(dst), srcinfo, v, plan, str(passlog))
        base, span, acc = W_PROBE + W_ENC * i / len(versions), W_ENC / len(versions), 0.0
        try:
            for argv, weight, step in cmds:
                job.status = f"{v.get('label')} {step} ({i + 1}/{len(versions)})"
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
        outputs.append({"label": v.get("label", ""), "path": dst, "width": ov.get("width"),
                        "height": ov.get("height"), "size_bytes": size, "bitrate_kbps": round(kbps),
                        "video_mode": "copy" if plan.copy_video else "encode",
                        "audio_mode": "copy" if plan.copy_audio else "encode"})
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
        base = f"{slug}.{lang}" + (".forced" if forced else "") + (".sdh" if sdh else "")
        n, k = base, 2
        while n in used_names:
            n, k = f"{base}.{k}", k + 1
        used_names.add(n)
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

    if settings.get("extract_subtitles", True):
        streams = ff.subtitle_streams(info)
        if not streams:
            rep.log("No embedded subtitle streams.")
        for s in streams:
            if cancel.is_set():
                raise ff.Cancelled()
            what = f"Subtitle #{s['index']} ({s['codec']})"
            if not s["text_based"]:
                if s["codec"] in bs.SUPPORTED_CODECS:
                    ocr(str(src), s["index"], s, video_start, what)
                else:
                    rep.log(f"Skipping {what} ({s['label']}): this picture format isn't supported for OCR.")
                continue
            dst = sub_name(s["language"], s["forced"], s["sdh"])
            try:
                ff.extract_subtitle_vtt(ffmpeg, str(src), s["index"], str(dst), duration, video_start, cancel)
                subs.append({**s, "path": dst})
                rep.log(f"{what} ({s['label']}) -> {dst.name}")
            except ff.FFmpegError as e:
                rep.log(f"WARNING: subtitle #{s['index']} failed: {e}")
    if settings.get("include_sidecar_subtitles", True):
        for s in ff.find_sidecar_subtitles(src):
            if cancel.is_set():
                raise ff.Cancelled()
            what = f"Sidecar {Path(s['path']).name}"
            if s.get("bitmap"):
                ocr(s["path"], None, s, 0.0, what)
                continue
            dst = sub_name(s["language"], s["forced"], s["sdh"])
            try:
                ff.convert_subtitle_file_vtt(ffmpeg, s["path"], str(dst), cancel)
                subs.append({**s, "path": dst})
                rep.log(f"{what} -> {dst.name}")
            except ff.FFmpegError as e:
                rep.log(f"WARNING: sidecar subtitle {s['path']} failed: {e}")

    # 5. Upload -----------------------------------------------------------
    bunny = BunnyStorage(settings)
    remote_folder = "/".join(p for p in (settings.get("bunny_base_path", "").strip("/"), folder_name) if p)
    files = [o["path"] for o in outputs] + [s["path"] for s in subs]
    total = sum(f.stat().st_size for f in files) or 1
    done = 0
    base_up = W_PROBE + W_ENC + W_SUBS
    for f in files:
        if cancel.is_set():
            raise ff.Cancelled()
        job.status = f"Uploading {f.name}"
        size = f.stat().st_size
        start = done

        def prog(p, start=start, size=size):
            rep.stage(job.status, base_up + W_UP * 0.97 * (start + p * size) / total)

        url = bunny.upload_file(str(f), f"{remote_folder}/{f.name}", prog, cancel,
                                MIME.get(f.suffix.lower(), "application/octet-stream"))
        done += size
        for item in outputs + subs:
            if item["path"] == f:
                item["url"] = url
        rep.log(f"Uploaded -> {url}")

    # 6. Manifest ---------------------------------------------------------
    job.status = "Manifest"
    rep.stage("Manifest", base_up + W_UP * 0.98)
    manifest_name = settings.get("manifest_filename", "movie.json") or "movie.json"
    manifest_name = _fmt(manifest_name, names)
    manifest_remote = f"{remote_folder}/{manifest_name}"
    videos = [{"label": o["label"], "url": o["url"], "filename": o["path"].name,
               "size_bytes": o["size_bytes"], "width": o["width"], "height": o["height"],
               "bitrate_kbps": o["bitrate_kbps"]} for o in outputs]
    subtitles = [{"language": s["language"], "label": s["label"], "url": s["url"],
                  "filename": s["path"].name, "default": s.get("default", False),
                  "forced": s.get("forced", False)} for s in subs]
    values = {
        **meta,
        "slug": slug,
        "source_filename": src.name,
        "runtime_seconds": round(duration, 3),
        "runtime_minutes": int(round(duration / 60)),
        "runtime_hms": ff.format_hms(duration),
        "videos": videos,
        "subtitles": subtitles,
        "subtitle_urls": [s["url"] for s in subtitles],
        "remote_folder": remote_folder,
        "folder_url": bunny.public_url(remote_folder) + "/",
        "manifest_url": bunny.public_url(manifest_remote),
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    for i, v in enumerate(videos, start=1):
        for k, val in v.items():
            values[f"video_{i}_{'size' if k == 'size_bytes' else k}"] = val
    manifest = render_manifest(load_template_text(), values)
    manifest_path = work / manifest_name
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    bunny.upload_file(str(manifest_path), manifest_remote, None, cancel, "application/json")
    rep.log(f"Manifest -> {values['manifest_url']}")

    if settings.get("delete_local_after_upload"):
        for f in files:
            f.unlink(missing_ok=True)
        rep.log("Deleted local encoded files (manifest kept).")

    rep.stage("Done", 1.0)
    return {"manifest_url": values["manifest_url"], "manifest_path": str(manifest_path),
            "folder": str(work), "title": meta["title"], "year": meta["year"]}

