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
import os
import re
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
    """Fill a naming template like "{title} {year}_{suffix}", tidying up empty fields
    (no year -> "Uncle Buck_1080p", not "Uncle Buck _1080p"; "Title ()" -> "Title")."""
    class Safe(dict):
        def __missing__(self, k):
            return ""
    out = template.format_map(Safe({k: ("" if v is None else v) for k, v in values.items()}))
    out = re.sub(r"\(\s*\)|\[\s*\]", "", out)        # empty () / []
    out = re.sub(r"\s+([_.\-])", r"\1", out)           # "Buck _1080p" -> "Buck_1080p"
    out = re.sub(r"([_\-])\1+", r"\1", out)             # "__" -> "_"
    out = re.sub(r"\s{2,}", " ", out).strip(" _-")
    if values.get("style") == SNAKE:
        out = snake_case(out)
    return out


SNAKE = "snake"


def snake_case(name: str) -> str:
    """Shrunk file names: all lowercase, underscores for spaces, a copy number as "_2"
    ("Nght f th Lvng Dd 1968 (2)_1080p.mp4" -> "nght_f_th_lvng_dd_1968_2_1080p.mp4")."""
    out = name.lower()
    out = re.sub(r"\s*\((\d+)\)", r"_\1", out)
    out = re.sub(r"\s+", "_", out)
    out = re.sub(r"_{2,}", "_", out)
    return out.strip("_")


# ============================================================================ naming
# Every file of a movie shares one base name, "Title Year" (+ " (2)" for a second copy):
#   folder  {slug}                     uncle-buck-1989        uncle-buck-1989-2
#   videos  {title} {year}{copy}_{suffix}   Uncle Buck 1989_1080p.mp4
#   subs    {title} {year}{copy}_{lang}     Uncle Buck 1989_eng.vtt
#   json    {title} {year}{copy}.json       Uncle Buck 1989.json
# "Compressed" (Shrink Filename) names drop the vowels from the title part (the year and copy
# number stay) and are all lowercase with underscores (names["style"] == SNAKE):
#   Night of the Living Dead 1968_1080p.mp4  ->  nght_f_th_lvng_dd_1968_1080p.mp4,  nght-f-th-lvng-dd-1968/
# Packages shrunk by older versions ("Nght f th Lvng Dd 1968_1080p.mp4") have no style and keep
# their names.
# Compressing only changes these names; titles in package.json and the manifest stay complete.
BASE_TEMPLATE = "{title} {year}{copy}"
VOWELS = set("aeiouAEIOU")


def copy_tag(n: int) -> str:
    return f" ({n})" if n and n > 1 else ""


def compress_title(title: str) -> str:
    """Remove every vowel (accented ones too: é, ö, …) and tidy the spaces left behind.
    A title with nothing left ("Io") keeps its original name."""
    import unicodedata
    kept = "".join(ch for ch in title if unicodedata.normalize("NFD", ch)[:1] not in VOWELS)
    kept = re.sub(r"\s+", " ", kept).strip(" -_,.:;&'")
    return kept if re.search(r"\w", kept) else title


def is_compressed(title: str) -> bool:
    return compress_title(title) == title


def make_names(title: str, year, compress: bool = False, copy: int = 0, **extra) -> dict:
    """The values every naming template is filled from."""
    from .metadata import safe_name, slugify
    full = safe_name(title)
    shown = compress_title(full) if compress else full
    slug = slugify(f"{shown} {year or ''}") + (f"-{copy}" if copy and copy > 1 else "")
    compressed = bool(compress and shown != full) or is_compressed(shown)
    return {**extra, "title": shown, "full_title": full, "year": year or "", "slug": slug,
            "copy": copy_tag(copy), "copy_n": copy if copy and copy > 1 else 0,
            "compressed": compressed, **({"style": SNAKE} if compress else {})}


def is_copy(pkg: "Package") -> bool:
    """Saved as a copy at the duplicate question ("Title Year (2)"): encoded as one, or uploaded as one."""
    attempt = pkg.data.get("upload_attempt")
    if attempt:                                         # uploading now (or that upload didn't finish)
        return bool(attempt.get("copy_n"))
    up = pkg.data.get("upload")
    names = (up.get("names") if up else None) or pkg.data.get("names") or {}
    return bool(names.get("copy_n"))


_COPY_END = re.compile(r"(?:19|20)\d\d(?:[-_ ]\(?|\()([2-9]|\d{2,})\)?$")


def server_is_copy(entry: "ServerEntry", pkg: "Package | None" = None) -> bool:
    """A server folder saved as a copy: as its local package recorded the upload, else by the "(2)"
    the app puts after the year in the folder and manifest names ("title-1968-2", "Title 1968 (2).json")."""
    up = pkg.upload if pkg is not None else None
    if up and up.get("remote_folder", "").rsplit("/", 1)[-1] == entry.folder:
        names = up.get("names") or pkg.data.get("names") or {}
        return bool(names.get("copy_n"))
    stems = [entry.folder] + [str(f.get("ObjectName", ""))[:-5] for f in entry.files
                              if str(f.get("ObjectName", "")).lower().endswith(".json")]
    return any(_COPY_END.search(n.strip()) for n in stems)


def base_name(names: dict) -> str:
    return fmt_names(BASE_TEMPLATE, names)


def renamer(old: dict, new: dict) -> Callable[[str], str]:
    """Maps a package's file names (built from ``old``) to the names ``new`` would give them."""
    ob, nb = base_name(old), base_name(new)

    def rename(filename: str) -> str:
        if ob and filename.startswith(ob) and filename[len(ob):len(ob) + 1] in ("_", ".", ""):
            return nb + filename[len(ob):]
        return filename
    return rename


def names_compressed(pkg: "Package") -> bool:
    """Were this package's files already saved with compressed names?"""
    names = pkg.data.get("names") or {}
    return bool(names.get("compressed")) or (bool(names.get("title")) and is_compressed(names["title"]))


def upload_names(pkg: "Package", compress: bool = False, copy: int = 0) -> dict:
    """Names an upload will use: the package's own, or compressed ones (unless the package's names
    are compressed already), and/or with a copy number."""
    names = pkg.data.get("names") or {}
    already = names_compressed(pkg)
    if not copy and (not compress or already):
        return names
    meta = pkg.data.get("metadata", {})
    title = names.get("full_title") or meta.get("title") or pkg.title
    year = meta.get("year") if meta.get("year") is not None else names.get("year")
    if already and not compress:          # a copy of a compressed package keeps its names' style
        made = make_names(names.get("title") or title, year, False, copy,
                          imdb_id=names.get("imdb_id", ""), tmdb_id=names.get("tmdb_id", ""))
        made["full_title"] = title
        return made
    return make_names(title, year, compress or already, copy,
                      imdb_id=names.get("imdb_id", ""), tmdb_id=names.get("tmdb_id", ""))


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
def remote_folder(settings: dict, pkg: Package, names: dict | None = None) -> str:
    folder = pkg.name if names is None else (fmt_names(settings.get("folder_template") or "{slug}", names)
                                             or pkg.name)
    return "/".join(p for p in (settings.get("bunny_base_path", "").strip("/"), folder) if p)


def manifest_name(settings: dict, pkg: Package, names: dict | None = None) -> str:
    name = fmt_names(settings.get("manifest_filename", "movie.json") or "movie.json",
                     pkg.data.get("names", {}) if names is None else names)
    name = name.replace("/", "_").replace("\\", "_")
    return name if name.lower().endswith(".json") and len(name) > 5 else (name or "movie") + ".json"


QUALITY_SLOTS = (2160, 1080, 720, 480)   # the only "quality" values the player's manifest parser accepts


def quality_slot(width, height) -> int | None:
    """The player's quality slot for a ``width`` x ``height`` picture. Judged by the 16:9 height the
    picture is equivalent to, so a 1920x800 widescreen film is 1080, a 1280x534 one 720 and a
    720x576 PAL DVD (or a custom 576p stream) 480; the nearest slot wins (a tie goes up)."""
    w, h = int(width or 0), int(height or 0)
    eq = max(h, round(w * 9 / 16))
    if eq <= 0:
        return None
    return min(QUALITY_SLOTS, key=lambda s: (abs(s - eq), -s))


def _quality(v: dict) -> Optional[int]:
    """The manifest's quality for a video: one of QUALITY_SLOTS. From the real encoded size when
    package.json has it, else from the version's target height (1080 / 720 / a custom 576 …)."""
    if v.get("width") and v.get("height"):
        return quality_slot(v["width"], v["height"])
    target = v.get("quality")
    if not target:
        m = re.search(r"(\d{3,4})", str(v.get("label", "")))
        target = int(m.group(1)) if m else v.get("height")
    return quality_slot(round(int(target) * 16 / 9), target) if target else None


def _subtitle_name(s: dict) -> str:
    name = ff.LANG_NAMES.get(str(s.get("language", "")).lower()) or s.get("label") or "Unknown"
    if s.get("forced"):
        name += " (Forced)"
    elif s.get("sdh"):
        name += " (SDH)"
    return name


def order_subtitles(subs: list[dict], preferred_lang: str = "eng") -> list[dict]:
    """Main track first: the one picked in the preview if any, else full (not forced/SDH)
    subtitles in the preferred language, the file's default track, then the rest."""
    pref = {preferred_lang.lower()} if preferred_lang else set()
    for group in ({"en", "eng"}, {"es", "spa"}, {"fr", "fre", "fra"}, {"de", "ger", "deu"}):
        if pref & group:
            pref |= group
    if not pref:
        pref = {"en", "eng"}
    def rank(t):
        i, st = t
        main = st.get("main")
        return (0 if main is True else (2 if main is False else 1),   # chosen in the preview wins
                bool(st.get("forced")), str(st.get("language", "")).lower() not in pref,
                bool(st.get("sdh")), not st.get("default"), i)
    return [st for _i, st in sorted(enumerate(subs), key=rank)]


def manifest_values(pkg: Package, bunny: BunnyStorage, remote: str, mname: str,
                    preferred_lang: str = "eng", rename: Callable[[str], str] = lambda n: n,
                    slug: str | None = None) -> dict:
    d = pkg.data
    meta = d.get("metadata", {})
    duration = float(d.get("runtime_seconds", 0))
    videos = [{"label": v["label"], "url": bunny.public_url(f"{remote}/{rename(v['filename'])}"),
               "quality": _quality(v), "filename": rename(v["filename"]), "size_bytes": v.get("size_bytes"),
               "width": v.get("width"), "height": v.get("height"), "bitrate_kbps": v.get("bitrate_kbps")}
              for v in d.get("videos", [])]
    ordered = order_subtitles(d.get("subtitles", []), preferred_lang)
    subtitles = [{"language": s["language"], "name": _subtitle_name(s), "label": s.get("label", ""),
                  "url": bunny.public_url(f"{remote}/{rename(s['filename'])}"), "filename": rename(s["filename"]),
                  "default": i == 0, "forced": bool(s.get("forced"))}
                 for i, s in enumerate(ordered)]
    title = meta.get("title") or pkg.name
    values = {
        **meta,
        "display_title": f"{title} ({meta['year']})" if meta.get("year") else title,
        "slug": slug or d.get("slug", pkg.name),
        "source_filename": d.get("source", {}).get("filename", ""),
        "duration": int(round(duration)),
        "runtime_seconds": round(duration, 3),
        "runtime_minutes": int(round(duration / 60)),
        "runtime_hms": ff.format_hms(duration),
        "videos": videos,
        "sources": [{"url": v["url"], "contentType": "video/mp4", "quality": v["quality"]} for v in videos],
        "subtitles": subtitles,
        "textTracks": [{"url": s["url"], "contentType": "text/vtt", "name": s["name"],
                        "default": s["default"]} for s in subtitles],
        "subtitle_urls": [s["url"] for s in subtitles],
        "remote_folder": remote,
        "folder_url": bunny.public_url(remote) + "/",
        "manifest_url": bunny.public_url(f"{remote}/{mname}"),
        "generated_at": _now(),
    }
    for i, v in enumerate(videos, start=1):
        for k, val in v.items():
            values[f"video_{i}_{'size' if k == 'size_bytes' else k}"] = val
    for i, s in enumerate(subtitles, start=1):
        for k, val in s.items():
            values[f"subtitle_{i}_{k}"] = val
    return values


class UploadFailed(Exception):
    """Some of a movie's files didn't upload (the others did, and stay on the server for a retry).
    ``failed``: the local file names that failed ("manifest" for the manifest)."""

    def __init__(self, failed: list[str], errors: list[str]):
        self.failed, self.errors = failed, errors
        why = "; ".join(dict.fromkeys(errors))
        super().__init__(f"{len(failed)} file(s) didn't upload: {', '.join(failed)} ({why})")


def upload_package(pkg: Package, settings: dict, log: Callable[[str], None],
                   on_progress: Callable[[float], None], cancel: threading.Event,
                   compress: bool = False, copy: int = 0, replacing: bool = False) -> dict:
    """Upload videos + subtitles, then the manifest. Records the result in package.json.

    ``compress`` / ``copy`` upload under compressed (vowel-less) and/or "(2)" names (folder, videos,
    subtitles and JSON alike) without touching the local files; the metadata keeps the complete title."""
    missing = pkg.missing_files()
    if missing:
        raise FileNotFoundError("Files missing from the package folder: " + ", ".join(missing))
    bunny = BunnyStorage(settings)
    partial = pkg.data.get("upload_partial")         # a retry: the files that made it last time stay
    if partial:
        compress, copy = bool(partial.get("compress")), int(partial.get("copy") or 0)
        replacing = bool(partial.get("replacing"))
    names = upload_names(pkg, compress, copy)
    renamed = names is not pkg.data.get("names")
    rename = renamer(pkg.data.get("names") or {}, names) if renamed else (lambda n: n)
    remote = remote_folder(settings, pkg, names if renamed else None)
    mname = manifest_name(settings, pkg, names)
    if renamed:
        log(f"Uploading under the names '{base_name(names)}' (folder {remote.rsplit('/', 1)[-1]})")
    files = pkg.files()
    total = sum(f.stat().st_size for f in files) or 1
    done = 0
    urls = {}
    # Before anything is sent: note which folder and files this upload is about to create, so a
    # cancelled, failed or interrupted upload can be cleaned up (and deleted later) as the app's own.
    pkg.data["upload_attempt"] = {"remote_folder": remote, "files": [rename(f.name) for f in files] + [mname],
                                  "replacing": bool(replacing), "started_at": _now(),
                                  **({"copy_n": names["copy_n"]} if names.get("copy_n") else {})}
    pkg.save()
    log(f"Uploading {pkg.display} → {remote}/")
    have: dict = {}                    # a retry: what's really in the folder now (name -> size)
    if partial and partial.get("remote_folder") == remote:
        try:
            have = {o.get("ObjectName"): int(o.get("Length") or 0) for o in bunny.list_dir(remote)
                    if not o.get("IsDirectory")}
        except Exception:
            have = {}
    current = None
    failed: list[str] = []
    errors: list[str] = []
    try:
        for f in files:
            if cancel.is_set():
                raise ff.Cancelled()
            size = f.stat().st_size
            start = done
            rname = rename(f.name)
            if partial and have.get(rname) == size and rname in (partial.get("urls") or {}):
                urls[rname] = partial["urls"][rname]          # sent last time, still there: kept
                done += size
                on_progress(0.98 * done / total)
                log(f"  {rname}: already on the server")
                continue

            def prog(p, start=start, size=size):
                on_progress(0.98 * (start + p * size) / total)

            current = rname
            try:
                urls[rname] = bunny.upload_file(str(f), f"{remote}/{rname}", prog, cancel,
                                                MIME.get(f.suffix.lower(), "application/octet-stream"))
                log(f"  {rname} ({size / 2**20:.1f} MiB) → {urls[rname]}")
            except ff.Cancelled:
                raise
            except Exception as e:                   # this file failed: carry on with the others
                failed.append(f.name)
                errors.append(str(e))
                log(f"  ✘ {rname}: {e}")
            current = None
            done += size
        if failed:                         # keep what made it; the card offers to retry the rest
            raise UploadFailed(failed, errors)

        values = manifest_values(pkg, bunny, remote, mname, settings.get("preferred_audio_language") or "eng",
                                 rename, names.get("slug") if renamed else None)
        manifest = render_manifest(load_template_text(), values)
        mpath = pkg.folder / mname
        mpath.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        current = mname
        try:
            bunny.upload_file(str(mpath), f"{remote}/{mname}", None, cancel, "application/json")
        except ff.Cancelled:
            raise
        except Exception as e:
            log(f"  ✘ manifest: {e}")
            raise UploadFailed(["manifest"], [str(e)])
        log(f"  manifest → {values['manifest_url']}")
    except UploadFailed as e:          # some files are up: remember them (and the names) for the retry
        pkg.data["upload_partial"] = {"remote_folder": remote, "urls": urls, "failed": e.failed,
                                      "error": "; ".join(dict.fromkeys(e.errors)), "compress": bool(compress),
                                      "copy": int(copy), "replacing": bool(replacing), "at": _now()}
        pkg.save()
        raise
    except BaseException:
        if partial:                  # a retry stopped: what the earlier attempt sent stays for the next
            raise
        if not replacing:            # a new folder: take back what this attempt put there
            _undo_partial_upload(bunny, settings, remote, list(urls) + ([current] if current else []), log)
            pkg.data.pop("upload_attempt", None)
            pkg.save()
        raise
    if replacing:      # files with the same names were already on the CDN: drop the cached old ones
        if bunny.can_purge:
            try:                                  # exactly the files just replaced, nothing else
                for name in list(urls) + [mname]:
                    bunny.purge(f"{remote}/{name}")
                log(f"  cleared {len(urls) + 1} replaced file(s) from the CDN cache")
            except Exception as e:
                log(f"  WARNING: {e}")
        else:
            log("  note: replaced files may play their old cached version until the CDN cache expires "
                "(add the account API key in Settings → Bunny.net to clear it automatically)")
    on_progress(1.0)

    pkg.data.pop("upload_attempt", None)
    pkg.data.pop("upload_partial", None)
    pkg.data["upload"] = {
        "uploaded_at": _now(), "remote_folder": remote, "manifest_url": values["manifest_url"],
        "manifest_file": mname, "urls": urls, "cdn_hostname": settings.get("bunny_cdn_hostname", ""),
        "storage_zone": settings.get("bunny_storage_zone", ""),
        **({"names": {k: names.get(k) for k in ("title", "slug", "copy_n", "compressed", "style")
                      if k != "style" or names.get(k)}} if renamed else {}),
    }
    if settings.get("delete_local_after_upload"):
        for f in files:
            f.unlink(missing_ok=True)
        pkg.data["local_files_removed"] = True
        log("  deleted the local video/subtitle files (package.json and manifest kept)")
    pkg.save()
    return pkg.data["upload"]


def _undo_partial_upload(bunny, settings: dict, remote: str, names: list[str], log) -> None:
    """A cancelled / failed upload into a new folder: delete the files it sent (only those, through
    the guarded delete) and the folder if that leaves it empty, so no half movie stays behind."""
    base = (settings.get("bunny_base_path") or "").strip("/")
    gone = 0
    for n in dict.fromkeys(names):
        try:
            bunny.delete_movie_file(f"{remote}/{n}", base)
            gone += 1
        except Exception as e:
            log(f"  couldn't remove the partial upload's {n}: {e}")
    try:
        bunny.delete_empty_folder(remote, base)
    except Exception:
        pass
    if gone:
        log(f"  removed the {gone} file(s) the unfinished upload had sent")


def preview_manifest(settings: dict, template_text: str) -> tuple[dict, str]:
    """Render the template for a sample movie exactly as an upload would (no network)."""
    names = {"title": "Uncle Buck", "year": 1989, "slug": "uncle-buck-1989", "imdb_id": "tt0098554",
             "tmdb_id": 2918}

    def fname(tpl_key: str, default: str, **extra) -> str:
        return fmt_names(settings.get(tpl_key) or default, {**names, **extra})

    folder = fmt_names(settings.get("folder_template") or "{slug}", names)
    pkg = Package(Path(folder), new_package_data(
        folder=folder, slug=names["slug"], names=names, runtime_seconds=5980.0,
        metadata={"title": "Uncle Buck", "original_title": "Uncle Buck", "year": 1989,
                  "imdb_id": "tt0098554", "tmdb_id": 2918, "genres": ["Comedy", "Family"]},
        source={"filename": "Uncle.Buck.1989.1080p.BluRay.mkv"},
        videos=[{"label": "1080p", "quality": 1080, "filename": fname("file_template", "{slug}-{suffix}",
                                                                      suffix="1080p") + ".mp4",
                 "width": 1920, "height": 1038, "size_bytes": 2_536_000_000, "bitrate_kbps": 3390},
                {"label": "720p", "quality": 720, "filename": fname("file_template", "{slug}-{suffix}",
                                                                    suffix="720p") + ".mp4",
                 "width": 1280, "height": 692, "size_bytes": 1_291_000_000, "bitrate_kbps": 1726}],
        subtitles=[{"language": "eng", "label": "English", "default": True, "forced": False,
                    "filename": fname("subtitle_template", "{slug}.{lang}", lang="eng") + ".vtt"}]))

    class _Cdn:
        cdn = "https://" + (settings.get("bunny_cdn_hostname") or "yourzone.b-cdn.net").replace(
            "https://", "").replace("http://", "").rstrip("/")

        def public_url(self, path: str) -> str:
            from .bunny import _encode_path
            return f"{self.cdn}/{_encode_path(path)}"

    remote = remote_folder(settings, pkg)
    mname = manifest_name(settings, pkg)
    values = manifest_values(pkg, _Cdn(), remote, mname,  # type: ignore[arg-type]
                             settings.get("preferred_audio_language") or "eng")
    return render_manifest(template_text, values), mname


# ============================================================================ server listing
MOVIE_FILE_EXTS = (".mp4", ".vtt", ".json")     # what a movie folder on the server is made of


@dataclass
class ServerEntry:
    folder: str                     # folder name under the base path
    remote: str                     # full remote path
    files: list[dict] = field(default_factory=list)
    manifest: Optional[dict] = None
    manifest_url: str = ""
    error: str = ""
    local_title: str = ""            # from the local package that uploaded this folder (full metadata)
    local_year: object = None
    subdirs: int = 0                 # folders inside it (the app never makes any)
    subdir_names: list[str] = field(default_factory=list)
    app_folder: bool = False         # made with "New folder" (its signed marker checks out): deletable
    bad_marker: bool = False         # a marker that doesn't check out: never empty, never deletable
    app_root: str = ""               # the New-folder folder this one is inside (everything in it is editable)

    @property
    def is_folder(self) -> bool:
        """Just a folder to open, not a movie: none of a movie's files (videos, subtitles, a JSON
        manifest) are in it, e.g. a folder of movie folders, or an empty one."""
        return not self.error and self.manifest is None and not any(
            str(f.get("ObjectName", "")).lower().endswith(MOVIE_FILE_EXTS) for f in self.files)

    @property
    def deletable_folder(self) -> bool:
        """A folder card that may be deleted: one made by this app, or an empty one."""
        return self.app_folder or bool(self.app_root) or self.is_empty

    @property
    def is_empty(self) -> bool:
        """Nothing in it at all (e.g. left by a cancelled upload), as of the last listing."""
        return not self.files and not self.subdirs and not self.error and not self.bad_marker

    @property
    def size_bytes(self) -> int:
        return sum(int(f.get("Length") or 0) for f in self.files)

    @property
    def title(self) -> str:
        """The movie's real title: its package's metadata, else the manifest's, else the folder name
        (which may be a shrunk, vowel-less one)."""
        m = self.manifest or {}                  # what's live on the server comes first
        for k in MANIFEST_TITLE_KEYS:
            if isinstance(m.get(k), str) and m[k].strip():
                return m[k].strip()
        if self.local_title:
            return self.local_title
        return self.folder

    @property
    def year(self):
        if self.local_title:
            y = self.local_year
        else:
            y = (self.manifest or {}).get("year")
        if not isinstance(y, (int, str)) or not str(y).strip():
            return None
        return None if f"({y})" in self.title else y        # "Title (1968)" already shows it

    @property
    def last_changed(self) -> str:
        return max((f.get("LastChanged") or "" for f in self.files), default="")


def download_media(entry: ServerEntry) -> list[dict]:
    """The files a download of ``entry`` brings to this PC: its videos, subtitles and manifest."""
    from urllib.parse import unquote
    mname = unquote(entry.manifest_url.rsplit("/", 1)[-1]) if entry.manifest_url else ""
    return [f for f in entry.files if str(f.get("ObjectName", "")).lower().endswith((".mp4", ".vtt"))
            or str(f.get("ObjectName", "")) == mname]


def _utc(stamp: str) -> str:
    """Bunny's LastChanged times are UTC without a zone: mark them so they show in local time."""
    return stamp + "Z" if stamp and not re.search(r"(Z|[+-]\d\d:?\d\d)$", stamp) else stamp


def _split_title(title: str, year) -> tuple[str, object]:
    m = re.fullmatch(r"(.*\S)\s*\((\d{4})\)\s*", title or "")
    if m:
        return m.group(1), year or int(m.group(2))
    return title, year


def download_package(entry: ServerEntry, settings: dict, log: Callable[[str], None],
                     on_progress: Callable[[float], None], cancel: threading.Event,
                     ffprobe: str | None = None) -> Package:
    """Download a server movie's files into a new package folder in the output folder, and write a
    package.json that records it as uploaded to that folder: the local card and the server card are
    linked again. package.json is written last, so a cancelled download never shows as a package
    (and its folder is removed)."""
    out = Path(settings.get("output_dir") or "")
    if not str(out) or not out.is_dir():
        raise FileNotFoundError("Set an output folder first (Settings → General)")
    folder = out / entry.folder
    if folder.exists():
        raise FileExistsError(f"A folder named '{entry.folder}' is already in the output folder")
    files = download_media(entry)
    total = sum(int(f.get("Length") or 0) for f in files) or 1
    free = shutil.disk_usage(out).free
    if free < total + 200 * 2**20:
        raise OSError(f"Not enough free space: needs {total / 2**30:.1f} GB, {free / 2**30:.1f} GB free")
    bunny = BunnyStorage(settings)
    folder.mkdir(parents=True)
    done = 0
    try:
        for f in files:
            name = str(f["ObjectName"])
            size = int(f.get("Length") or 0)
            if cancel.is_set():
                raise ff.Cancelled()
            start = done

            def prog(p, start=start, size=size):
                on_progress(0.99 * (start + p * size) / total)
            bunny.download_file(f"{entry.remote}/{name}", str(folder / name), prog, cancel, size)
            done += size
            log(f"  {name} ({size / 2**20:.1f} MiB)")
        data = _package_from_server(entry, folder, settings, ffprobe)
        write_package(folder, data)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    on_progress(1.0)
    return Package(folder, data)


def _package_from_server(entry: ServerEntry, folder: Path, settings: dict, ffprobe: str | None) -> dict:
    """package.json for a downloaded movie, from its manifest and the files themselves."""
    from urllib.parse import unquote
    m = entry.manifest or {}
    title, year = _split_title(entry.title, entry.year)
    names = None
    for compress in (False, True):          # the names that give this folder (plain or shrunk)
        n = make_names(title, year, compress)
        if (fmt_names(settings.get("folder_template") or "{slug}", n) or "") == entry.folder:
            names = n
            break
    if names is None:
        names = {**make_names(title, year), "slug": entry.folder}

    def url_name(u) -> str:
        return unquote(str(u)).rsplit("/", 1)[-1] if u else ""
    quality = {url_name(x.get("url")): x.get("quality") for x in m.get("sources") or [] if isinstance(x, dict)}
    track_names = {url_name(x.get("url")): x.get("name") for x in m.get("textTracks") or [] if isinstance(x, dict)}
    duration = 0.0
    try:
        duration = float(m.get("duration") or m.get("runtime_seconds") or 0)
    except (TypeError, ValueError):
        pass
    videos, subtitles, urls = [], [], {}
    cdn = BunnyStorage(settings)
    for f in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        urls[f.name] = cdn.public_url(f"{entry.remote}/{f.name}")
        if f.suffix.lower() == ".mp4":
            v = {"filename": f.name, "size_bytes": f.stat().st_size}
            if ffprobe:
                try:
                    info = ff.probe(ffprobe, str(f))
                    vs = next(s for s in info.get("streams", []) if s.get("codec_type") == "video")
                    v.update(width=vs.get("width"), height=vs.get("height"))
                    secs = ff.runtime_seconds(info)
                    duration = duration or secs
                    if secs:
                        v["bitrate_kbps"] = round(v["size_bytes"] * 8 / secs / 1000)
                except Exception:
                    pass
            q = quality.get(f.name)
            h = v.get("height")
            tag = re.search(r"[-_.](\d{3,4}p)$", f.stem, re.I)      # "..._720p": the label it was saved under
            v["label"] = tag.group(1).lower() if tag else f"{q}p" if str(q or "").isdigit() else (
                f"{h}p" if h else f"video {len(videos) + 1}")
            videos.append(v)
        elif f.suffix.lower() == ".vtt":
            subtitles.append({**_vtt_track(f.name, track_names.get(f.name) or ""), "default": not subtitles})
    videos.sort(key=lambda v: -(v.get("height") or int(re.sub(r"\D", "", v["label"]) or 0)))
    mname = url_name(entry.manifest_url)
    meta = {"title": title, "year": year}
    for k in ("original_title", "imdb_id", "tmdb_id", "overview", "tagline", "genres"):
        if isinstance(m.get(k), (str, int)) and str(m.get(k)).strip():
            meta[k] = m[k]
    return new_package_data(
        folder=folder.name, slug=names.get("slug", folder.name), names=names, metadata=meta,
        runtime_seconds=round(duration, 3), runtime_hms=ff.format_hms(duration),
        source={"filename": "", "summary": f"Downloaded from the server (/{entry.remote})"},
        videos=videos, subtitles=subtitles,
        downloaded_from={"remote_folder": entry.remote, "downloaded_at": _now()},
        upload={"uploaded_at": _utc(entry.last_changed) or _now(), "remote_folder": entry.remote,
                "manifest_url": entry.manifest_url, "manifest_file": mname,
                "urls": {k: u for k, u in urls.items() if k != mname},
                "cdn_hostname": settings.get("bunny_cdn_hostname", ""),
                "storage_zone": settings.get("bunny_storage_zone", "")})


def guess_title(entry: ServerEntry) -> tuple[str, object]:
    """A first guess at a folder's movie title and year for a new manifest: the local package that
    uploaded it, else the folder name ("night-of-the-living-dead-1968" -> "Night of the Living Dead",
    1968). Shrunk (vowel-less) names can't be undone, so those need typing in."""
    if entry.local_title:
        return entry.local_title, entry.local_year
    name = entry.folder
    m = re.fullmatch(r"(.*?)[-_. ]+\(?((?:19|20)\d\d)\)?(?:[-_. ].*)?", name)
    words, year = (m.group(1), int(m.group(2))) if m else (name, None)
    small = {"a", "an", "and", "at", "by", "for", "in", "of", "on", "or", "the", "to", "vs"}
    parts = [w for w in re.split(r"[-_. ]+", words) if w]
    title = " ".join(w if i and w.lower() in small else w[:1].upper() + w[1:] for i, w in enumerate(parts))
    return title or name, year


def _vtt_track(name: str, label: str = "") -> dict:
    """Language / forced / SDH of a subtitle file from its name ("…_eng_forced.vtt")."""
    stem = Path(name).stem.lower()
    lang = re.search(r"[._]([a-z]{2,3})(?:_forced|_sdh|_\d+)*$", stem)
    return {"language": lang.group(1) if lang else "und", "label": label, "filename": name,
            "forced": "_forced" in stem, "sdh": "_sdh" in stem, "origin": "webvtt"}


def create_server_manifest(entry: ServerEntry, settings: dict, title: str, year=None,
                           meta: dict | None = None, ffprobe: str | None = None,
                           log: Callable[[str], None] = lambda m: None) -> str:
    """Write a manifest for a server folder that has videos (and subtitles) but no JSON, e.g. files
    uploaded by hand or copied from another storage zone. Its links point at the files already in the
    folder, through this pull zone. The videos are probed over the CDN for their size and running time
    when ffprobe is available. Returns the new manifest URL."""
    import tempfile
    if entry.manifest is not None:
        raise RuntimeError("This folder already has a manifest.")
    names_in = sorted((str(f.get("ObjectName", "")) for f in entry.files), key=str.lower)
    mp4 = [n for n in names_in if n.lower().endswith(".mp4")]
    vtt = [n for n in names_in if n.lower().endswith(".vtt")]
    if not mp4:
        raise RuntimeError("There are no .mp4 videos in this folder to link.")
    bunny = BunnyStorage(settings)
    sizes = {str(f.get("ObjectName", "")): int(f.get("Length") or 0) for f in entry.files}
    duration, videos = 0.0, []
    for n in mp4:
        v = {"filename": n, "size_bytes": sizes.get(n)}
        if ffprobe:
            try:
                info = ff.probe(ffprobe, bunny.public_url(f"{entry.remote}/{n}"))
                vs = next(st for st in info.get("streams", []) if st.get("codec_type") == "video")
                v.update(width=vs.get("width"), height=vs.get("height"))
                secs = ff.runtime_seconds(info)
                duration = duration or secs
                if secs and v["size_bytes"]:
                    v["bitrate_kbps"] = round(v["size_bytes"] * 8 / secs / 1000)
            except Exception as e:
                log(f"  couldn't read {n} over the CDN ({e}); its quality is taken from the file name")
        tag = re.search(r"[-_.](\d{3,4}p)$", Path(n).stem, re.I)
        h = v.get("height")
        v["label"] = tag.group(1).lower() if tag else (f"{h}p" if h else f"video {len(videos) + 1}")
        videos.append(v)
    videos.sort(key=lambda v: -(v.get("height") or int(re.sub(r"\D", "", v["label"]) or 0)))
    subtitles = [_vtt_track(n) for n in vtt]
    if subtitles:
        subtitles[0]["default"] = True
    names = None
    for compress in (False, True):           # the names that give this folder (plain or shrunk)
        cand = make_names(title, year, compress)
        if (fmt_names(settings.get("folder_template") or "{slug}", cand) or "") == entry.folder:
            names = cand
            break
    if names is None:
        names = {**make_names(title, year), "slug": entry.folder}
    metadata = {k: v for k, v in (meta or {}).items() if v not in (None, "", [])}
    metadata.update(title=title, year=year)
    pkg = Package(Path(tempfile.gettempdir()) / entry.folder, new_package_data(
        folder=entry.folder, slug=names.get("slug", entry.folder), names=names, metadata=metadata,
        runtime_seconds=round(duration, 3), runtime_hms=ff.format_hms(duration),
        source={"filename": ""}, videos=videos, subtitles=subtitles))
    mname = manifest_name(settings, pkg, names)
    if mname in sizes:
        mname = next_manifest_name(mname, set(sizes))
    values = manifest_values(pkg, bunny, entry.remote, mname, settings.get("preferred_audio_language") or "eng")
    manifest = render_manifest(load_template_text(), values)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(manifest, tf, indent=2, ensure_ascii=False)
        tmp = tf.name
    try:
        log(f"Uploading {mname} to /{entry.remote}/ ({len(videos)} video(s), {len(subtitles)} subtitle(s))…")
        bunny.upload_file(tmp, f"{entry.remote}/{mname}", content_type="application/json")
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if bunny.can_purge:                      # a 404 for this address may be cached from before
        try:
            bunny.purge(f"{entry.remote}/{mname}")
        except Exception:
            pass
    return values["manifest_url"]


@dataclass
class RemovalPlan:
    """What "Remove from server" may delete in one movie folder."""
    entry: ServerEntry
    delete: list[str] = field(default_factory=list)   # file names in the folder, app-made movie files
    keep: list[str] = field(default_factory=list)     # everything else: left alone
    empty: bool = False                               # an empty folder: the folder itself may go
    why: str = ""                                     # how the files were recognised (or why none were)


def removal_plan(entry: ServerEntry, settings: dict, local: list[Package] | None = None) -> RemovalPlan:
    """Only files that provably belong to a movie this app uploaded are ever deleted:

    * files this PC's upload record lists for that exact server folder, and/or
    * files linked by the folder's manifest, when the manifest is the app's own: its name follows
      the app's naming (or this PC uploaded it) and its links point into this folder on this
      CDN host. A stray .json from something else is never trusted.

    Of those, only .mp4 / .vtt files and the manifest itself, and only ones the folder really has.
    """
    from urllib.parse import unquote, urlparse
    plan = RemovalPlan(entry)
    if entry.is_empty:
        # Nothing in it to own or not own: the folder may go (delete_empty_folder checks again that
        # it's still empty right before deleting it).
        plan.empty, plan.why = True, "an empty folder"
        return plan
    present = [str(f.get("ObjectName", "")) for f in entry.files if f.get("ObjectName")]
    have = set(present)
    owned: set[str] = set()
    reasons = []

    # 1. this PC's upload record for exactly this folder
    for p in local or []:
        up = p.upload or {}
        if up.get("remote_folder") == entry.remote:
            owned |= set((up.get("urls") or {}).keys())
            if up.get("manifest_file"):
                owned.add(up["manifest_file"])
            reasons.append("uploaded from this PC")

    # 1b. an unfinished upload from this PC into exactly this folder (cancelled, failed, app closed)
    for p in local or []:
        att = p.data.get("upload_attempt") or {}
        if att.get("remote_folder") == entry.remote:
            owned |= set(att.get("files") or [])
            reasons.append("an unfinished upload from this PC")

    # 1c. no record (e.g. left by an older version): the files are exactly what uploading a movie in
    # this PC's library to this folder would have created (same folder, same file names)
    lib_owned: set[str] = set()
    if not owned and not entry.manifest:
        lib_owned = _library_match(entry, settings, local or [], present, reasons)
        owned |= lib_owned

    # 2. the folder's manifest, if it's verifiably the app's
    mname = entry.manifest_url.rsplit("/", 1)[-1] if entry.manifest_url else ""
    mname = unquote(mname)
    cdn = (settings.get("bunny_cdn_hostname") or "").strip().lower()
    cdn = urlparse(cdn if "://" in cdn else "https://" + cdn).netloc
    folder_path = "/" + entry.remote.strip("/") + "/"
    if entry.manifest and mname and mname in have:
        # the app's own manifest: uploaded from here, or named and shaped like the app makes them
        names_ok = mname in owned or _looks_like_app_manifest(mname, entry.manifest)
        linked = []

        def walk(v):
            if isinstance(v, dict):
                for x in v.values():
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
            elif isinstance(v, str) and v.startswith(("http://", "https://")):
                u = urlparse(v)
                path = unquote(u.path)
                if u.netloc.lower() == cdn and path.startswith(folder_path):
                    name = path[len(folder_path):]
                    if name and "/" not in name:
                        linked.append(name)
        walk(entry.manifest)
        if names_ok and linked:
            owned |= set(linked) | {mname}
            reasons.append("listed in its V4C manifest")
            # The manifest may link only the main subtitle; the app names every file of a movie
            # "<manifest base>_<suffix>", so videos/subtitles with exactly that prefix are its too.
            stem = mname[:-5]
            owned |= {n for n in present if n.startswith(stem + "_") and n.lower().endswith((".mp4", ".vtt"))}

    allowed = (".mp4", ".vtt")
    for n in present:
        low = n.lower()
        own_json = {mname} | {(p.upload or {}).get("manifest_file") for p in local or []} | \
            {f for p in local or [] for f in ((p.data.get("upload_attempt") or {}).get("files") or [])
             if f.lower().endswith(".json")} | {n for n in lib_owned if n.lower().endswith(".json")}
        if n in owned and (low.endswith(allowed) or (low.endswith(".json") and n in own_json)):
            plan.delete.append(n)
        else:
            plan.keep.append(n)
    plan.why = " and ".join(dict.fromkeys(reasons)) if plan.delete else \
        "no files uploaded by V4C Movie Master were found in it"
    return plan


def _library_match(entry: ServerEntry, settings: dict, local: list[Package], present: list[str],
                   reasons: list[str]) -> set[str]:
    """Files in ``entry``'s folder named exactly as uploading one of ``local``'s movies there would
    name them (with or without shrunk names, any copy number)."""
    tpl = settings.get("folder_template") or "{slug}"
    for p in local:
        for compress in (False, True):
            for copy in (0, 2, 3, 4, 5):
                try:
                    names = upload_names(p, compress, copy)
                except Exception:
                    continue
                if (fmt_names(tpl, names) or p.name) != entry.folder:
                    continue
                stem = base_name(names)
                mine = {n for n in present if n.startswith(stem + "_") and n.lower().endswith((".mp4", ".vtt"))}
                mname = manifest_name(settings, p, names)
                if mname in present:
                    mine.add(mname)
                if mine:
                    reasons.append(f"its files match {p.display} in this PC's library")
                    return mine
    return set()


MANIFEST_TITLE_KEYS = ("title", "display_title", "name")     # where a manifest's title may be


def next_manifest_name(name: str, taken: set[str]) -> str:
    """``chrd_1963.json`` -> ``chrd_1963_2.json``, ``chrd_1963_2.json`` -> ``chrd_1963_3.json``
    (skipping names already in ``taken``): a renamed movie's manifest gets a new file name, so the
    CDN never serves a cached copy of the old one under the same address."""
    stem = name[:-5] if name.lower().endswith(".json") else name
    m = re.fullmatch(r"(.*?)_(\d+)", stem)
    base, n = (m.group(1), int(m.group(2))) if m and int(m.group(2)) < 100 else (stem, 1)
    while True:
        n += 1
        cand = f"{base}_{n}.json"
        if cand not in taken:
            return cand


def retitle_manifest(manifest: dict, new_title: str, old_url: str = "", new_url: str = "") -> dict:
    """A copy of ``manifest`` with its title fields set to ``new_title`` (a "Title (Year)" field keeps
    its year) and any link to the manifest itself pointing at ``new_url``."""
    import copy as _copy
    out = _copy.deepcopy(manifest)
    for k in MANIFEST_TITLE_KEYS:
        v = out.get(k)
        if isinstance(v, str) and v.strip():
            m = re.fullmatch(r".*\s\((\d{4})\)\s*", v)
            out[k] = f"{new_title} ({m.group(1)})" if m else new_title

    def swap(v):
        if isinstance(v, dict):
            return {k: swap(x) for k, x in v.items()}
        if isinstance(v, list):
            return [swap(x) for x in v]
        return new_url if old_url and isinstance(v, str) and v == old_url else v
    return swap(out) if old_url and new_url else out


def rename_on_server(entry: "ServerEntry", new_title: str, settings: dict,
                     local: list[Package] | None = None, log=lambda m: None) -> str:
    """Rename a movie on the server: its manifest is rewritten with the new title and uploaded under a
    new numbered file name, the old manifest is deleted (and purged from the CDN cache when the
    account API key is set), and this PC's upload record follows. Videos and subtitles are untouched.
    Returns the new manifest URL. Raises on failure (the old manifest stays until the new one is up)."""
    import tempfile
    from urllib.parse import unquote
    if not entry.manifest or not entry.manifest_url:
        raise RuntimeError("This folder has no manifest to rename.")
    bunny = BunnyStorage(settings)
    base = settings.get("bunny_base_path", "").strip("/")
    old_name = unquote(entry.manifest_url.rsplit("/", 1)[-1])
    taken = {str(f.get("ObjectName", "")) for f in entry.files}
    new_name = next_manifest_name(old_name, taken)
    new_url = bunny.public_url(f"{entry.remote}/{new_name}")
    data = retitle_manifest(entry.manifest, new_title, entry.manifest_url, new_url)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(data, tf, indent=2, ensure_ascii=False)
        tmp = tf.name
    try:
        log(f"Uploading {new_name}…")
        bunny.upload_file(tmp, f"{entry.remote}/{new_name}", content_type="application/json")
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if not bunny.get_bytes(f"{entry.remote}/{new_name}"):
        raise RuntimeError("The new manifest didn't arrive on the server; the old one was kept.")
    bunny.delete_movie_file(f"{entry.remote}/{old_name}", base)
    log(f"Deleted the old manifest {old_name}")
    if bunny.can_purge:
        try:
            bunny.purge(f"{entry.remote}/{old_name}")
        except Exception as e:
            log(f"Couldn't clear {old_name} from the CDN cache: {e}")
    for p in local or []:
        up = p.data.get("upload") or {}
        if up.get("remote_folder") == entry.remote:
            up["manifest_file"], up["manifest_url"] = new_name, new_url
            p.data.setdefault("metadata", {})["title"] = new_title
            p.save()
    return new_url


def _looks_like_app_manifest(name: str, manifest) -> bool:
    """The app's manifests are '<Title> <Year>.json' (optionally ' (2)') or movie.json and hold a
    title plus video sources (the default template) or video_/subtitle_ fields."""
    if not isinstance(manifest, dict):
        return False
    if name.lower() != "movie.json" and not re.fullmatch(r".+? \d{4}( \(\d+\))?\.json|[^/]+\.json", name):
        return False
    has_title = any(isinstance(manifest.get(k), str) for k in MANIFEST_TITLE_KEYS)
    has_media = isinstance(manifest.get("sources"), list) or any(
        str(k).startswith(("video_", "videos", "subtitle")) for k in manifest)
    return has_title and has_media


FOLDER_SCAN_LIMIT = 200           # subfolders looked into per folder card (one listing each)


def _is_movie_files(files: list[dict]) -> bool:
    names = [str(f.get("ObjectName", "")).lower() for f in files]
    return any(n.endswith(".mp4") for n in names) and any(n.endswith(".json") for n in names)


def count_movies(settings: dict, remote: str, names: list[str],
                 cancel: threading.Event | None = None) -> tuple[dict[str, int], bool]:
    """The movie folders (an .mp4 and a .json) among ``remote``'s subfolders, {remote path: bytes}: one
    listing per subfolder, six at a time, at most FOLDER_SCAN_LIMIT of them. Also whether every
    subfolder was looked at (none skipped or failed)."""
    from concurrent.futures import ThreadPoolExecutor
    bunny = BunnyStorage(settings)

    def look(name: str):
        if cancel is not None and cancel.is_set():
            return name, None
        try:
            files = [o for o in bunny.list_dir(f"{remote}/{name}") if not o.get("IsDirectory")]
        except Exception:
            return name, None
        return name, (sum(int(f.get("Length") or 0) for f in files) if _is_movie_files(files) else -1)
    with ThreadPoolExecutor(max_workers=6) as pool:
        got = list(pool.map(look, names[:FOLDER_SCAN_LIMIT]))
    movies = {f"{remote}/{n}": size for n, size in got if size is not None and size >= 0}
    complete = len(names) <= FOLDER_SCAN_LIMIT and all(size is not None for _, size in got)
    return movies, complete


class ServerCatalog:
    """Every movie folder this PC has seen in a storage zone ({remote path: bytes}), remembered between
    runs in server_catalog.json, so the server's movie count and size read the same whichever folder
    is open. Listings update it: a folder's listing is the truth about what's directly inside it."""

    def __init__(self, zone: str):
        self.zone = zone or ""
        self.movies: dict[str, int] = {}
        try:
            data = json.loads(self._path().read_text(encoding="utf-8"))
            self.movies = {str(k): int(v) for k, v in (data.get(self.zone) or {}).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            pass

    @staticmethod
    def _path() -> Path:
        from .config import app_data_dir
        return app_data_dir() / "server_catalog.json"

    def save(self):
        if not self.zone:
            return
        try:
            p = self._path()
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    data = {}
            except (OSError, ValueError):
                data = {}
            data[self.zone] = self.movies
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(tmp, p)
        except OSError:
            pass

    @staticmethod
    def _parent(remote: str) -> str:
        return remote.rsplit("/", 1)[0] if "/" in remote else ""

    def _under(self, remote: str) -> list[str]:
        pre = remote + "/" if remote else ""
        return [k for k in self.movies if k.startswith(pre)]

    def seen_listing(self, base: str, entries: list["ServerEntry"]):
        """A listing of ``base``: its movie folders are as listed, and anything remembered inside a
        folder that's no longer there is gone."""
        here = {e.remote: e for e in entries}
        for k in self._under(base):
            child = (base + "/" if base else "") + k[len(base) + 1 if base else 0:].split("/", 1)[0]
            e = here.get(child)
            if e is None:
                del self.movies[k]                           # the folder is gone
            elif k == child and (e.error or not _is_movie_files(e.files)):
                del self.movies[k]                           # no longer a movie
            elif k != child and self._parent(k) == child and k.rsplit("/", 1)[-1] not in e.subdir_names:
                del self.movies[k]                           # gone from a folder card's folder
        for e in entries:
            if not e.error and _is_movie_files(e.files):
                self.movies[e.remote] = e.size_bytes
        self.save()

    def seen_folder(self, remote: str, movies: dict[str, int], complete: bool):
        """A folder card's subfolders were looked into (count_movies)."""
        if complete:
            for k in [k for k in self.movies if self._parent(k) == remote and k not in movies]:
                del self.movies[k]
        self.movies.update(movies)
        self.save()

    def movies_in(self, remote: str) -> int:
        return sum(1 for k in self.movies if self._parent(k) == remote)

    def total(self) -> tuple[int, int]:
        return len(self.movies), sum(self.movies.values())


def _server_entry(bunny: BunnyStorage, settings: dict, base: str, name: str, local_by_name: dict) -> ServerEntry:
    """One movie folder on the server: its files, its manifest, and whether the app made it."""
    remote = "/".join(p for p in (base, name) if p)
    e = ServerEntry(name, remote)
    try:
        listing = bunny.list_dir(remote)
        e.files = [o for o in listing if not o.get("IsDirectory")
                   and o.get("ObjectName") != BunnyStorage.FOLDER_MARKER]     # (never shown or counted)
        if any(o.get("ObjectName") == BunnyStorage.FOLDER_MARKER for o in listing if not o.get("IsDirectory")):
            e.app_folder = bunny.folder_is_app_made(remote)
            e.bad_marker = not e.app_folder
        e.subdir_names = [str(o.get("ObjectName", "")) for o in listing if o.get("IsDirectory")]
        e.subdirs = len(e.subdir_names)
        names = {f.get("ObjectName") for f in e.files}
        pkg = local_by_name.get(name)
        if pkg is not None:
            e.local_title, e.local_year = pkg.title, pkg.year
        candidates = [(pkg.upload or {}).get("manifest_file")] if pkg is not None else []
        candidates += [manifest_name(settings, pkg)] if pkg else []
        candidates += [settings.get("manifest_filename", "movie.json"), "movie.json"]
        mname = next((c for c in candidates if c and c in names), None)
        if mname is not None:
            raw = bunny.get_bytes(f"{remote}/{mname}")
            if raw:
                try:
                    e.manifest = json.loads(raw.decode("utf-8"))
                except ValueError:
                    e.error = f"{mname} isn't valid JSON"
            e.manifest_url = bunny.public_url(f"{remote}/{mname}")
        else:
            # No manifest under the expected name: look at the folder's .json files ("Title Year.json"
            # first) and take the first one shaped like the app's manifest; never just any .json.
            jsons = sorted((n for n in names if n and n.lower().endswith(".json")),
                           key=lambda n: (re.fullmatch(r".+ \d{4}( \(\d+\))?\.json", n) is None, n.lower()))
            for n in jsons[:6]:
                raw = bunny.get_bytes(f"{remote}/{n}", max_bytes=1_000_000)
                try:
                    data = json.loads(raw.decode("utf-8")) if raw else None
                except ValueError:
                    continue
                if _looks_like_app_manifest(n, data):
                    e.manifest, e.manifest_url = data, bunny.public_url(f"{remote}/{n}")
                    break
    except Exception as ex:      # one bad folder shouldn't hide the rest
        e.error = str(ex)
    return e


def _local_by_name(local: list[Package] | None) -> dict:
    out = {p.name: p for p in (local or [])}
    for p in local or []:                       # also the folder it was uploaded as (shrunk / copy names)
        rf = (p.upload or {}).get("remote_folder")
        if rf:
            out.setdefault(rf.rstrip("/").rsplit("/", 1)[-1], p)
    return out


def check_folder(settings: dict, remote: str, local: list[Package] | None = None) -> ServerEntry:
    """Just this one server folder (e.g. a movie that was just uploaded), as list_server sees it."""
    remote = remote.strip("/")
    base, _, name = remote.rpartition("/")
    return _server_entry(BunnyStorage(settings), settings, base, name, _local_by_name(local))


def list_server(settings: dict, local: list[Package] | None = None) -> list[ServerEntry]:
    """Every movie folder under the base path, with its files and (if present) its manifest."""
    bunny = BunnyStorage(settings)
    base = settings.get("bunny_base_path", "").strip("/")
    folders = [o["ObjectName"] for o in bunny.list_dir(base) if o.get("IsDirectory")]
    local_by_name = _local_by_name(local)

    def one(name: str) -> ServerEntry:
        return _server_entry(bunny, settings, base, name, local_by_name)

    with ThreadPoolExecutor(max_workers=6) as pool:
        entries = list(pool.map(one, folders))
    entries.sort(key=lambda e: e.title.lower())
    root = app_root_of(bunny, base)
    for e in entries:
        e.app_root = root
    return entries


def app_root_of(bunny: BunnyStorage, base: str) -> str:
    """The outermost folder made with New folder that ``base`` is (or is inside), "" if none: one
    small read per level of the path."""
    parts = [p for p in base.strip("/").split("/") if p]
    for i in range(1, len(parts) + 1):
        remote = "/".join(parts[:i])
        if bunny.folder_is_app_made(remote):
            return remote
    return ""
