"""bunny.net Edge Storage uploads.

Upload:  PUT https://{region-host}/{storage-zone}/{path}   header AccessKey: <storage zone password>
Public:  https://{pull-zone-hostname}/{path}   (pull zone linked to the storage zone)
"""

from __future__ import annotations

import os
import threading
from typing import Callable, Optional
from urllib.parse import quote

import requests

from .config import BUNNY_REGIONS
from .ffmpeg_tools import Cancelled

CHUNK = 1024 * 1024


class BunnyError(RuntimeError):
    pass


class _ProgressFile:
    """File wrapper that reports read progress and supports cancellation."""

    def __init__(self, path: str, on_progress, cancel):
        self._f = open(path, "rb")
        self._size = os.path.getsize(path)
        self._done = 0
        self._on_progress = on_progress
        self._cancel = cancel

    def __len__(self):
        return self._size

    def read(self, n=-1):
        if self._cancel is not None and self._cancel.is_set():
            raise Cancelled()
        data = self._f.read(CHUNK if n is None or n < 0 else min(n, CHUNK))
        self._done += len(data)
        if self._on_progress and self._size:
            self._on_progress(self._done / self._size)
        return data

    def __iter__(self):
        while True:
            chunk = self.read(CHUNK)
            if not chunk:
                break
            yield chunk

    def close(self):
        self._f.close()


def _encode_path(path: str) -> str:
    return "/".join(quote(p) for p in path.strip("/").split("/") if p)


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
            r = requests.put(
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

    def delete(self, remote_path: str, is_dir: bool = False) -> None:
        """Delete a file, or a whole folder recursively when ``is_dir``."""
        if not remote_path.strip("/"):
            raise BunnyError("Refusing to delete the root of the storage zone.")
        url = self.storage_url(remote_path).rstrip("/") + ("/" if is_dir else "")
        try:
            r = requests.delete(url, headers={"AccessKey": self.password}, timeout=60)
        except requests.RequestException as e:
            raise BunnyError(f"Couldn't delete '{remote_path}': {e}") from e
        if r.status_code not in (200, 204, 404):
            raise BunnyError(f"Deleting '{remote_path}' failed: HTTP {r.status_code} {r.text[:200]}")

    def test_connection(self) -> str:
        r = requests.get(f"https://{self.host}/{quote(self.zone)}/",
                         headers={"AccessKey": self.password, "Accept": "application/json"}, timeout=20)
        if r.status_code == 401:
            raise BunnyError("Unauthorized - check the storage zone name, password and region.")
        r.raise_for_status()
        return f"Connected. {len(r.json())} item(s) in the root of '{self.zone}'."
