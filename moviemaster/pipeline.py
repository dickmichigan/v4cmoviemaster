"""The per-movie job: probe -> metadata -> encode x2 -> subtitles -> upload -> manifest."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import ffmpeg_tools as ff
from . import metadata as md
from .bunny import BunnyStorage
from .config import get_preset, load_template_text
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
        self.progress = 0.0
        self.result: dict | None = None
        self.error: str | None = None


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
    preset = get_preset(settings, job.preset_name)
    versions = preset["versions"][:2]

    # Weights of each stage in the overall progress bar.
    W_PROBE, W_ENC, W_SUBS, W_UP = 0.02, 0.70, 0.03, 0.25

    def overall(base: float, span: float):
        return lambda p: rep.stage(job.status, base + span * p)

    # 1. Probe ------------------------------------------------------------
    rep.stage("Probing", 0.0)
    info = ff.probe(ffprobe, str(src))
    duration = ff.runtime_seconds(info)
    rep.log(f"Runtime: {ff.format_hms(duration)} ({duration:.3f} s)")

    # 2. Metadata ---------------------------------------------------------
    rep.stage("Metadata", W_PROBE / 2)
    title, year = job.search_title, job.search_year
    if not title:
        title = ff.embedded_title(info) or src.stem
    try:
        meta = md.lookup(settings, title, year, job.imdb_hint)
        rep.log(f"Metadata ({meta['source']}): {meta['title']} ({meta['year']}) "
                f"imdb={meta['imdb_id']} tmdb={meta['tmdb_id']}")
    except Exception as e:  # metadata is nice-to-have; never fail the job over it
        rep.log(f"WARNING: metadata lookup failed, using filename: {e}")
        meta = md.empty_metadata(title, year)

    slug = md.slugify(f"{meta['title']} {meta['year'] or ''}")
    names = {"title": md.safe_name(meta["title"]), "year": meta["year"] or "", "slug": slug,
             "imdb_id": meta["imdb_id"] or "", "tmdb_id": meta["tmdb_id"] or ""}
    folder_name = md.safe_name(_fmt(settings.get("folder_template", "{title} ({year})"), names)
                               .replace("()", "").strip())
    work = Path(settings.get("output_dir") or src.parent) / folder_name
    work.mkdir(parents=True, exist_ok=True)
    rep.log(f"Working folder: {work}")

    # 3. Encode the two versions -----------------------------------------
    outputs = []
    for i, v in enumerate(versions):
        if cancel.is_set():
            raise ff.Cancelled()
        fname = md.safe_name(_fmt(settings.get("file_template", "{slug}-{suffix}"),
                                  {**names, "suffix": v.get("suffix", f"v{i + 1}"),
                                   "label": v.get("label", "")}))
        dst = work / f"{fname}.{v.get('extension', 'mp4').lstrip('.')}"
        label = f"Encoding {v.get('label', i + 1)} ({i + 1}/{len(versions)})"
        rep.stage(label, W_PROBE + W_ENC * i / len(versions))
        rep.log(f"{label} -> {dst.name}")
        rep.log(f"  ffmpeg -i <src> {v['args']} <dst>")
        job.status = label
        ff.encode(ffmpeg, str(src), str(dst), v["args"], duration,
                  overall(W_PROBE + W_ENC * i / len(versions), W_ENC / len(versions)), cancel)
        w, h = ff.video_dimensions(ffprobe, str(dst))
        outputs.append({"label": v.get("label", ""), "path": dst, "width": w, "height": h,
                        "size_bytes": dst.stat().st_size})
        rep.log(f"  done: {dst.stat().st_size / 1_048_576:.1f} MiB, {w}x{h}")

    # 4. Subtitles --------------------------------------------------------
    subs = []
    base_sub = W_PROBE + W_ENC
    job.status = "Subtitles"
    rep.stage("Subtitles", base_sub)
    used_names: set[str] = set()

    def sub_name(lang: str, forced: bool, sdh: bool) -> Path:
        base = f"{slug}.{lang}" + (".forced" if forced else "") + (".sdh" if sdh else "")
        n, k = base, 2
        while n in used_names:
            n, k = f"{base}.{k}", k + 1
        used_names.add(n)
        return work / f"{n}.vtt"

    if settings.get("extract_subtitles", True):
        streams = ff.subtitle_streams(info)
        if not streams:
            rep.log("No embedded subtitle streams.")
        for s in streams:
            if cancel.is_set():
                raise ff.Cancelled()
            if not s["text_based"]:
                rep.log(f"Skipping subtitle #{s['index']} ({s['label']}, {s['codec']}): image-based "
                        f"subtitles can't be converted to VTT without OCR.")
                continue
            dst = sub_name(s["language"], s["forced"], s["sdh"])
            try:
                ff.extract_subtitle_vtt(ffmpeg, str(src), s["index"], str(dst), duration,
                                        ff.video_start_time(info), cancel)
                subs.append({**s, "path": dst})
                rep.log(f"Subtitle #{s['index']} ({s['label']}, {s['codec']}) -> {dst.name}")
            except ff.FFmpegError as e:
                rep.log(f"WARNING: subtitle #{s['index']} failed: {e}")
    if settings.get("include_sidecar_subtitles", True):
        for s in ff.find_sidecar_subtitles(src):
            dst = sub_name(s["language"], s["forced"], s["sdh"])
            try:
                ff.convert_subtitle_file_vtt(ffmpeg, s["path"], str(dst), cancel)
                subs.append({**s, "path": dst})
                rep.log(f"Sidecar subtitle {Path(s['path']).name} -> {dst.name}")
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
               "size_bytes": o["size_bytes"], "width": o["width"], "height": o["height"]} for o in outputs]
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

