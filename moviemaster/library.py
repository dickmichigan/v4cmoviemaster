"""The local library of encoded movie packages, uploading them, and listing the server.

A *package* is one folder in the output directory holding everything for one movie:

    <output dir>/<movie folder>/
        package.json         all metadata: title, IDs, runtime, versions, subtitles, upload status
        <slug>-1080p.mp4
        <slug>-720p.mp4
        <slug>.eng.vtt …
        movie.json           the manifest, written when the package is uploaded

Encoding writes ``package.json`` last, so a folder without it is an unfinished encode
and is never offered for upload.
"""

from __future__ import annotations

import json
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from . import __version__
from . import ffmpeg_tools as ff
from .bunny import BunnyStorage
from .config import load_template_text
from .manifest import render_manifest

PACKAGE_FILE = "package.json"
MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".vtt": "text/vtt", ".json": "application/json"}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def fmt_names(template: str, values: dict) -> str:
    class Safe(dict):
        def __missing__(self, k):
            return ""
    return template.format_map(Safe(values))


# ============================================================================ packages
@dataclass
class Package:
    folder: Path
    data: dict

    # -- convenience ------------------------------------------------------
    @property
    def name(self) -> str:
        return self.folder.name

    @property
    def title(self) -> str:
        return self.data.get("metadata", {}).get("title") or self.data.get("title") or self.name

    @property
    def year(self):
        return self.data.get("metadata", {}).get("year")

    @property
    def display(self) -> str:
        return f"{self.title} ({self.year})" if self.year else self.title

    @property
    def upload(self) -> Optional[dict]:
        return self.data.get("upload")

    def files(self) -> list[Path]:
        """Every file that belongs on the server (except the manifest, which is generated)."""
        names = [v["filename"] for v in self.data.get("videos", [])] + \
                [s["filename"] for s in self.data.get("subtitles", [])]
        return [self.folder / n for n in names]

    def missing_files(self) -> list[str]:
        return [p.name for p in self.files() if not p.is_file()]

    def size_bytes(self) -> int:
        return sum(p.stat().st_size for p in self.files() if p.is_file())

    def save(self) -> None:
        write_package(self.folder, self.data)


def write_package(folder: Path, data: dict) -> Path:
    """Atomically write package.json (a crash never leaves a half-written file)."""
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / (PACKAGE_FILE + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(folder / PACKAGE_FILE)
    return folder / PACKAGE_FILE


def load_package(folder: Path) -> Optional[Package]:
    try:
        data = json.loads((folder / PACKAGE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return Package(folder, data) if isinstance(data, dict) else None


def scan(output_dir: str | Path) -> list[Package]:
    """All finished packages in the output folder, newest first."""
    root = Path(output_dir)
    if not root.is_dir():
        return []
    pkgs = [p for p in (load_package(d) for d in sorted(root.iterdir()) if d.is_dir()) if p]
    pkgs.sort(key=lambda p: p.data.get("encoded_at", ""), reverse=True)
    return pkgs


def delete_package(pkg: Package) -> None:
    shutil.rmtree(pkg.folder)


def new_package_data(**kw) -> dict:
    return {"schema": 1, "app_version": __version__, "encoded_at": _now(), "upload": None, **kw}


# ============================================================================ upload
def remote_folder(settings: dict, pkg: Package) -> str:
    return "/".join(p for p in (settings.get("bunny_base_path", "").strip("/"), pkg.name) if p)


def manifest_name(settings: dict, pkg: Package) -> str:
    return fmt_names(settings.get("manifest_filename", "movie.json") or "movie.json",
                     pkg.data.get("names", {})) or "movie.json"


def manifest_values(pkg: Package, bunny: BunnyStorage, remote: str, mname: str) -> dict:
    d = pkg.data
    duration = float(d.get("runtime_seconds", 0))
    videos = [{"label": v["label"], "url": bunny.public_url(f"{remote}/{v['filename']}"),
               "filename": v["filename"], "size_bytes": v.get("size_bytes"), "width": v.get("width"),
               "height": v.get("height"), "bitrate_kbps": v.get("bitrate_kbps")} for v in d.get("videos", [])]
    subtitles = [{"language": s["language"], "label": s["label"],
                  "url": bunny.public_url(f"{remote}/{s['filename']}"), "filename": s["filename"],
                  "default": s.get("default", False), "forced": s.get("forced", False)}
                 for s in d.get("subtitles", [])]
    values = {
        **d.get("metadata", {}),
        "slug": d.get("slug", pkg.name),
        "source_filename": d.get("source", {}).get("filename", ""),
        "runtime_seconds": round(duration, 3),
        "runtime_minutes": int(round(duration / 60)),
        "runtime_hms": ff.format_hms(duration),
        "videos": videos,
        "subtitles": subtitles,
        "subtitle_urls": [s["url"] for s in subtitles],
        "remote_folder": remote,
        "folder_url": bunny.public_url(remote) + "/",
        "manifest_url": bunny.public_url(f"{remote}/{mname}"),
        "generated_at": _now(),
    }
    for i, v in enumerate(videos, start=1):
        for k, val in v.items():
            values[f"video_{i}_{'size' if k == 'size_bytes' else k}"] = val
    return values


def upload_package(pkg: Package, settings: dict, log: Callable[[str], None],
                   on_progress: Callable[[float], None], cancel: threading.Event) -> dict:
    """Upload videos + subtitles, then the manifest. Records the result in package.json."""
    missing = pkg.missing_files()
    if missing:
        raise FileNotFoundError("Files missing from the package folder: " + ", ".join(missing))
    bunny = BunnyStorage(settings)
    remote = remote_folder(settings, pkg)
    mname = manifest_name(settings, pkg)
    files = pkg.files()
    total = sum(f.stat().st_size for f in files) or 1
    done = 0
    urls = {}
    log(f"Uploading {pkg.display} → {remote}/")
    for f in files:
        if cancel.is_set():
            raise ff.Cancelled()
        size = f.stat().st_size
        start = done

        def prog(p, start=start, size=size):
            on_progress(0.98 * (start + p * size) / total)

        urls[f.name] = bunny.upload_file(str(f), f"{remote}/{f.name}", prog, cancel,
                                         MIME.get(f.suffix.lower(), "application/octet-stream"))
        done += size
        log(f"  {f.name} ({size / 2**20:.1f} MiB) → {urls[f.name]}")

    values = manifest_values(pkg, bunny, remote, mname)
    manifest = render_manifest(load_template_text(), values)
    mpath = pkg.folder / mname
    mpath.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    bunny.upload_file(str(mpath), f"{remote}/{mname}", None, cancel, "application/json")
    log(f"  manifest → {values['manifest_url']}")
    on_progress(1.0)

    pkg.data["upload"] = {
        "uploaded_at": _now(), "remote_folder": remote, "manifest_url": values["manifest_url"],
        "manifest_file": mname, "urls": urls, "cdn_hostname": settings.get("bunny_cdn_hostname", ""),
        "storage_zone": settings.get("bunny_storage_zone", ""),
    }
    if settings.get("delete_local_after_upload"):
        for f in files:
            f.unlink(missing_ok=True)
        pkg.data["local_files_removed"] = True
        log("  deleted the local video/subtitle files (package.json and manifest kept)")
    pkg.save()
    return pkg.data["upload"]


# ============================================================================ server listing
@dataclass
class ServerEntry:
    folder: str                     # folder name under the base path
    remote: str                     # full remote path
    files: list[dict] = field(default_factory=list)
    manifest: Optional[dict] = None
    manifest_url: str = ""
    error: str = ""

    @property
    def size_bytes(self) -> int:
        return sum(int(f.get("Length") or 0) for f in self.files)

    @property
    def title(self) -> str:
        m = self.manifest or {}
        t = m.get("title") if isinstance(m.get("title"), str) else None
        return t or self.folder

    @property
    def year(self):
        y = (self.manifest or {}).get("year")
        return y if isinstance(y, (int, str)) and str(y).strip() else None

    @property
    def last_changed(self) -> str:
        return max((f.get("LastChanged") or "" for f in self.files), default="")


def list_server(settings: dict, local: list[Package] | None = None) -> list[ServerEntry]:
    """Every movie folder under the base path, with its files and (if present) its manifest."""
    bunny = BunnyStorage(settings)
    base = settings.get("bunny_base_path", "").strip("/")
    folders = [o["ObjectName"] for o in bunny.list_dir(base) if o.get("IsDirectory")]
    local_by_name = {p.name: p for p in (local or [])}

    def one(name: str) -> ServerEntry:
        remote = "/".join(p for p in (base, name) if p)
        e = ServerEntry(name, remote)
        try:
            e.files = [o for o in bunny.list_dir(remote) if not o.get("IsDirectory")]
            names = {f.get("ObjectName") for f in e.files}
            pkg = local_by_name.get(name)
            candidates = [manifest_name(settings, pkg)] if pkg else []
            candidates += [settings.get("manifest_filename", "movie.json"), "movie.json"]
            mname = next((c for c in candidates if c in names), None)
            if mname is None:
                mname = next((n for n in names if n and n.endswith(".json")), None)
            if mname:
                raw = bunny.get_bytes(f"{remote}/{mname}")
                if raw:
                    try:
                        e.manifest = json.loads(raw.decode("utf-8"))
                    except ValueError:
                        e.error = f"{mname} isn't valid JSON"
                e.manifest_url = bunny.public_url(f"{remote}/{mname}")
        except Exception as ex:      # one bad folder shouldn't hide the rest
            e.error = str(ex)
        return e

    with ThreadPoolExecutor(max_workers=6) as pool:
        entries = list(pool.map(one, folders))
    entries.sort(key=lambda e: e.title.lower())
    return entries
