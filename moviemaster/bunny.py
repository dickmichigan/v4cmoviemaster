"""bunny.net Edge Storage uploads.

Upload:  PUT https://{region-host}/{storage-zone}/{path}   header AccessKey: <storage zone password>
Public:  https://{pull-zone-hostname}/{path}   (pull zone linked to the storage zone)
"""

from __future__ import annotations

import os
import socket
import threading
import time
from typing import Callable, Optional
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter

from .config import BUNNY_REGIONS
from .ffmpeg_tools import Cancelled, PauseGate

UPLOAD_PAUSE = PauseGate()          # the Library's Pause button: uploads hold between chunks

CHUNK = 1024 * 1024


class BunnyError(RuntimeError):
    pass


class _ProgressFile:
    """An upload body: the file in 1 MiB pieces, with progress, pause and cancel between pieces.

    It deliberately has no ``read()``: given a file-like object, the HTTP library reads it 8–16 KiB
    at a time (tens of thousands of tiny socket writes, and as many progress updates, for one movie).
    As an iterable with a length it sends these 1 MiB pieces as they are, with a Content-Length."""

    def __init__(self, path: str, on_progress, cancel):
        self._f = open(path, "rb")
        self._size = os.path.getsize(path)
        self._done = 0
        self._on_progress = on_progress
        self._cancel = cancel
        self._last = 0.0

    def __len__(self):
        return self._size

    def _next(self) -> bytes:
        UPLOAD_PAUSE.wait(self._cancel)            # paused: hold the stream here
        if self._cancel is not None and self._cancel.is_set():
            raise Cancelled()
        data = self._f.read(CHUNK)
        self._done += len(data)
        now = time.monotonic()
        # progress at most ~10 times a second (each one is a repaint in the Library)
        if self._on_progress and self._size and (now - self._last >= 0.1 or self._done >= self._size):
            self._last = now
            self._on_progress(self._done / self._size)
        return data

    def __iter__(self):
        while True:
            chunk = self._next()
            if not chunk:
                break
            yield chunk

    def close(self):
        self._f.close()


SEND_BUFFER = 8 * 1024 * 1024


class _UploadAdapter(HTTPAdapter):
    """Connections with a large socket send buffer. Windows gives a plain socket a small one (64 KiB),
    and an upload can't have more than that in flight: across the ocean to a storage region, that caps
    one upload at a few MB/s however fast the line is. Browsers use far bigger buffers."""

    def _opts(self, kw):
        from urllib3.connection import HTTPConnection
        kw["socket_options"] = list(HTTPConnection.default_socket_options) + [
            (socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER)]
        return kw

    def init_poolmanager(self, *args, **kw):
        super().init_poolmanager(*args, **self._opts(kw))

    def proxy_manager_for(self, proxy, **kw):
        return super().proxy_manager_for(proxy, **self._opts(kw))


_local = threading.local()


def _session() -> requests.Session:
    """One kept-alive session per thread (no new TLS handshake for every file of a movie)."""
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.mount("https://", _UploadAdapter())
        s.mount("http://", _UploadAdapter())
        _local.session = s
    return s


def _encode_path(path: str) -> str:
    return "/".join(quote(p) for p in path.strip("/").split("/") if p)


PURGE_API = "https://api.bunny.net/purge"
CHECK_API = "https://api.bunny.net/pullzone"      # any read-only account call: is the key accepted?
_key_checks: dict[str, str] = {}                  # sha256(key) -> result, for this session


class BunnyStorage:
    def __init__(self, settings: dict):
        self.zone = settings.get("bunny_storage_zone", "").strip()
        self.password = settings.get("bunny_storage_password", "").strip()
        region = settings.get("bunny_region", "")
        self.host = BUNNY_REGIONS.get(region, region or "storage.bunnycdn.com")
        cdn = settings.get("bunny_cdn_hostname", "").strip().rstrip("/")
        if cdn and not cdn.startswith(("http://", "https://")):
            cdn = "https://" + cdn
        self.cdn = cdn
        self.api_key = settings.get("bunny_api_key", "").strip()     # account key: only for cache purges
        if not (self.zone and self.password and self.cdn):
            raise BunnyError("Bunny storage zone, password and CDN hostname must be set in Settings -> Bunny.net.")

    def storage_url(self, remote_path: str) -> str:
        return f"https://{self.host}/{quote(self.zone)}/{_encode_path(remote_path)}"

    def public_url(self, remote_path: str) -> str:
        return f"{self.cdn}/{_encode_path(remote_path)}"

    def upload_file(self, local: str, remote_path: str,
                    on_progress: Callable[[float], None] | None = None,
                    cancel: threading.Event | None = None,
                    content_type: str = "application/octet-stream") -> str:
        body = _ProgressFile(local, on_progress, cancel)
        try:
            r = _session().put(
                self.storage_url(remote_path),
                data=body,
                headers={"AccessKey": self.password, "Content-Type": content_type,
                         "Content-Length": str(len(body))},
                timeout=(30, 600),
            )
        except Cancelled:
            raise
        except requests.RequestException as e:
            if cancel is not None and cancel.is_set():
                raise Cancelled() from e
            raise BunnyError(f"Upload of {os.path.basename(local)} failed: {e}") from e
        finally:
            body.close()
        if r.status_code not in (200, 201):
            raise BunnyError(f"Upload of {os.path.basename(local)} failed: HTTP {r.status_code} {r.text[:300]}")
        return self.public_url(remote_path)

    def list_dir(self, remote_path: str = "") -> list[dict]:
        """Directory listing: [{ObjectName, IsDirectory, Length, LastChanged, ...}]. [] if missing."""
        url = self.storage_url(remote_path).rstrip("/") + "/"
        try:
            r = requests.get(url, headers={"AccessKey": self.password, "Accept": "application/json"},
                             timeout=30)
        except requests.RequestException as e:
            raise BunnyError(f"Couldn't list '{remote_path or '/'}': {e}") from e
        if r.status_code == 404:
            return []
        if r.status_code == 401:
            raise BunnyError("Unauthorized - check the storage zone name, password and region.")
        if r.status_code != 200:
            raise BunnyError(f"Listing '{remote_path or '/'}' failed: HTTP {r.status_code} {r.text[:200]}")
        data = r.json()
        return data if isinstance(data, list) else []

    def get_bytes(self, remote_path: str, max_bytes: int = 5_000_000) -> Optional[bytes]:
        """Download a small file (e.g. a manifest). None if it doesn't exist."""
        try:
            r = requests.get(self.storage_url(remote_path), headers={"AccessKey": self.password},
                             timeout=30, stream=True)
        except requests.RequestException as e:
            raise BunnyError(f"Couldn't read '{remote_path}': {e}") from e
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise BunnyError(f"Reading '{remote_path}' failed: HTTP {r.status_code}")
        data = r.raw.read(max_bytes + 1, decode_content=True)
        return data[:max_bytes]

    def download_file(self, remote_path: str, local: str,
                      on_progress: Callable[[float], None] | None = None,
                      cancel: threading.Event | None = None, size: int = 0) -> None:
        """Download a file from the storage zone to ``local`` (via a .part file, so a broken download
        never looks finished)."""
        part = local + ".part"
        try:
            r = requests.get(self.storage_url(remote_path), headers={"AccessKey": self.password},
                             timeout=(30, 600), stream=True)
        except requests.RequestException as e:
            raise BunnyError(f"Download of {os.path.basename(local)} failed: {e}") from e
        try:
            if r.status_code != 200:
                raise BunnyError(f"Download of {os.path.basename(local)} failed: HTTP {r.status_code}")
            total = size or int(r.headers.get("Content-Length") or 0)
            got = 0
            with open(part, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    f.write(chunk)
                    got += len(chunk)
                    if on_progress and total:
                        on_progress(min(1.0, got / total))
            os.replace(part, local)
        except requests.RequestException as e:
            raise BunnyError(f"Download of {os.path.basename(local)} failed: {e}") from e
        finally:
            r.close()
            if os.path.exists(part):
                os.remove(part)

    # -- deleting: guarded ------------------------------------------------------------------
    # The app only ever deletes single movie files (videos, subtitles, its manifest) that sit
    # exactly one folder below the base folder, and a movie folder once it is empty. Anything else
    # is refused here, whatever the caller asks for, so a bug elsewhere can't wipe other files.
    DELETABLE = (".mp4", ".vtt", ".json")

    @staticmethod
    def _check_movie_path(remote_path: str, base: str, is_file: bool) -> list[str]:
        base_parts = [p for p in (base or "").strip("/").split("/") if p]
        parts = [p for p in remote_path.strip("/").split("/") if p]
        want = len(base_parts) + (2 if is_file else 1)
        if any(p in (".", "..") or "\\" in p for p in parts) or "//" in remote_path.strip("/"):
            raise BunnyError(f"Refusing to delete '{remote_path}': not a plain path.")
        if parts[:len(base_parts)] != base_parts or len(parts) != want:
            raise BunnyError(f"Refusing to delete '{remote_path}': it isn't a movie "
                             f"{'file' if is_file else 'folder'} inside '/{'/'.join(base_parts)}'.")
        if is_file and not parts[-1].lower().endswith(BunnyStorage.DELETABLE):
            raise BunnyError(f"Refusing to delete '{remote_path}': only movie files (.mp4, .vtt, .json) "
                             "are ever deleted.")
        return parts

    def delete_movie_file(self, remote_path: str, base: str) -> None:
        """Delete one movie file (.mp4 / .vtt / .json) in a movie folder under ``base``."""
        self._check_movie_path(remote_path, base, is_file=True)
        self._delete(remote_path, is_dir=False)

    def delete_empty_folder(self, remote_path: str, base: str) -> bool:
        """Delete a movie folder under ``base`` only if it's empty right now. Returns True if deleted."""
        self._check_movie_path(remote_path, base, is_file=False)
        if self.list_dir(remote_path):
            return False
        self._delete(remote_path, is_dir=True)
        return True

    def _delete(self, remote_path: str, is_dir: bool = False) -> None:
        if not remote_path.strip("/"):
            raise BunnyError("Refusing to delete the root of the storage zone.")
        url = self.storage_url(remote_path).rstrip("/") + ("/" if is_dir else "")
        try:
            r = requests.delete(url, headers={"AccessKey": self.password}, timeout=60)
        except requests.RequestException as e:
            raise BunnyError(f"Couldn't delete '{remote_path}': {e}") from e
        if r.status_code not in (200, 204, 404):
            raise BunnyError(f"Deleting '{remote_path}' failed: HTTP {r.status_code} {r.text[:200]}")

    # -- folders made by this app: deletable ----------------------------------------------------
    # "New folder" writes a small marker file into the new folder, signed (HMAC-SHA256) with a key
    # derived from the storage zone's password, over the zone and the folder's exact path. Only such a
    # folder may be deleted with everything in it. The app writes a marker only into a folder it has
    # just created (never into one that already exists), and a marker copied into another folder
    # doesn't match that folder's path, so an existing folder can't be turned into a deletable one.
    FOLDER_MARKER = ".v4c-folder"

    def _marker_sig(self, remote: str, created: str) -> str:
        import hashlib
        import hmac
        key = hashlib.sha256(b"v4c-folder-marker-v1\0" + self.password.encode()).digest()
        msg = f"{self.zone}\n{remote.strip('/')}\n{created}".encode()
        return hmac.new(key, msg, hashlib.sha256).hexdigest()

    def marker_valid(self, remote: str, raw: bytes | None) -> bool:
        """Is ``raw`` (the marker file's content) this app's signed marker for exactly ``remote``?"""
        import hmac
        import json
        try:
            m = json.loads((raw or b"").decode("utf-8"))
            if not isinstance(m, dict) or m.get("folder") != remote.strip("/"):
                return False
            return hmac.compare_digest(str(m.get("sig", "")), self._marker_sig(remote, str(m.get("created", ""))))
        except (ValueError, UnicodeDecodeError):
            return False

    def folder_is_app_made(self, remote: str) -> bool:
        """Read the folder's marker from the server now and check its signature."""
        try:
            raw = self.get_bytes(f"{remote.strip('/')}/{self.FOLDER_MARKER}", max_bytes=4096)
        except BunnyError:
            return False
        return self.marker_valid(remote, raw)

    @staticmethod
    def check_folder_name(name: str) -> str:
        """A new folder's name, cleaned up; raises BunnyError when it can't be used."""
        name = (name or "").strip()
        if not name:
            raise BunnyError("Type a name for the folder.")
        if len(name) > 100:
            raise BunnyError("That name is too long (100 characters at most).")
        if name in (".", "..") or name.startswith(".") or any(c in name for c in '/\\:*?"<>|') \
                or any(ord(c) < 32 for c in name):
            raise BunnyError('A folder name can\'t start with a dot or contain / \\ : * ? " < > |')
        return name

    def create_app_folder(self, parent: str, name: str) -> str:
        """Make a new, empty folder ``name`` inside ``parent`` with this app's signed marker in it.
        Refused when anything of that name is already there. Returns the new folder's path."""
        import json
        from datetime import datetime, timezone
        name = self.check_folder_name(name)
        parent = parent.strip("/")
        existing = {str(o.get("ObjectName", "")).lower() for o in self.list_dir(parent)}
        if name.lower() in existing:
            raise BunnyError(f"'{name}' already exists in /{parent}. Pick another name.")
        remote = "/".join(p for p in (parent, name) if p)
        if self.list_dir(remote):          # (belt and braces: never sign a folder that has anything in it)
            raise BunnyError(f"/{remote} already exists. Pick another name.")
        created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        body = json.dumps({"app": "V4C Movie Master", "folder": remote, "created": created,
                           "sig": self._marker_sig(remote, created)}).encode()
        try:
            r = _session().put(self.storage_url(f"{remote}/{self.FOLDER_MARKER}"), data=body,
                               headers={"AccessKey": self.password, "Content-Type": "application/json"},
                               timeout=(30, 60))
        except requests.RequestException as e:
            raise BunnyError(f"Couldn't create /{remote}: {e}") from e
        if r.status_code not in (200, 201):
            raise BunnyError(f"Couldn't create /{remote}: HTTP {r.status_code} {r.text[:200]}")
        return remote

    def walk(self, remote: str, limit: int = 3000) -> list[tuple[str, dict]]:
        """Every file under ``remote`` as (path relative to it, listing entry), folders first-level
        down to the bottom; stops after ``limit`` files."""
        out: list[tuple[str, dict]] = []
        todo = [""]
        while todo and len(out) < limit:
            rel = todo.pop(0)
            for o in self.list_dir("/".join(p for p in (remote.strip("/"), rel) if p)):
                name = str(o.get("ObjectName", ""))
                path = f"{rel}/{name}" if rel else name
                if o.get("IsDirectory"):
                    todo.append(path)
                else:
                    out.append((path, o))
        return out

    def delete_app_folder(self, remote: str, base: str, root: str = "") -> None:
        """Delete a folder (a card under ``base``) with everything in it: one this app made, or, with
        ``root``, any folder inside the app-made folder ``root``. The deciding marker (the folder's own,
        or ``root``'s) is read from the server and checked again first: anything else is refused."""
        self._check_movie_path(remote, base, is_file=False)
        root = root.strip("/")
        if root:
            if not remote.strip("/").startswith(root + "/"):
                raise BunnyError(f"Refusing to delete '/{remote}': it isn't inside '/{root}'.")
            if not self.folder_is_app_made(root):
                raise BunnyError(f"Refusing to delete '/{remote}': '/{root}' wasn't made by this app (it's locked).")
        elif not self.folder_is_app_made(remote):
            raise BunnyError(f"Refusing to delete '/{remote}': it wasn't made by this app (it's locked).")
        self._delete(remote, is_dir=True)

    @property
    def can_purge(self) -> bool:
        return bool(self.api_key)

    def purge(self, remote_path: str, folder: bool = False) -> str:
        """Clear the CDN cache for a file, or with ``folder`` everything under a folder.

        Deleting or replacing files in storage doesn't clear the pull zone's cache (the CDN doesn't
        watch the storage zone), so without this a removed movie could keep playing until its cache
        lifetime runs out. Uses the account API key (Settings → Bunny.net → Account API key):
        POST https://api.bunny.net/purge?url=<public URL>, where a URL ending in * purges a prefix."""
        if not self.api_key:
            raise BunnyError("No account API key set (Settings → Bunny.net), so the CDN cache wasn't cleared.")
        url = self.public_url(remote_path).rstrip("/") + ("/*" if folder else "")
        try:
            r = requests.post(PURGE_API, params={"url": url},
                              headers={"AccessKey": self.api_key, "Accept": "application/json"}, timeout=30)
        except requests.RequestException as e:
            raise BunnyError(f"Couldn't reach the bunny.net API to clear the cache: {type(e).__name__}") from None
        if r.status_code in (401, 403):
            raise BunnyError("bunny.net rejected the account API key, so the CDN cache wasn't cleared.")
        if r.status_code not in (200, 204):
            raise BunnyError(f"Clearing the CDN cache failed: HTTP {r.status_code} {r.text[:200]}")
        return url

    def cached_key_state(self) -> str | None:
        """check_api_key()'s answer if it's already known this session (no request), else None."""
        if not self.api_key:
            return "none"
        import hashlib
        return _key_checks.get(hashlib.sha256(self.api_key.encode()).hexdigest())

    def check_api_key(self, timeout: float = 4.0) -> str:
        """Can this key purge the cache? "ok", "rejected", "none" (no key) or "unknown" (bunny.net
        couldn't be reached). One small read-only request, remembered for the session."""
        if not self.api_key:
            return "none"
        import hashlib
        h = hashlib.sha256(self.api_key.encode()).hexdigest()
        if h in _key_checks:
            return _key_checks[h]
        try:
            r = requests.get(CHECK_API, params={"page": 1, "perPage": 1},
                             headers={"AccessKey": self.api_key, "Accept": "application/json"}, timeout=timeout)
        except requests.RequestException:
            return "unknown"                     # not cached: try again next time
        result = "ok" if r.status_code == 200 else "rejected" if r.status_code in (401, 403) else "unknown"
        if result != "unknown":
            _key_checks[h] = result
        return result

    def test_connection(self) -> str:
        r = requests.get(f"https://{self.host}/{quote(self.zone)}/",
                         headers={"AccessKey": self.password, "Accept": "application/json"}, timeout=20)
        if r.status_code == 401:
            raise BunnyError("Unauthorized - check the storage zone name, password and region.")
        r.raise_for_status()
        return f"Connected. {len(r.json())} item(s) in the root of '{self.zone}'."
