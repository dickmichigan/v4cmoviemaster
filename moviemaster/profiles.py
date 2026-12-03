"""Saved presets ("profiles"): logins for Bunny.net, OMDb and OpenSubtitles, and colour themes.

Each preset is a small JSON file in the app-data folder:

    %APPDATA%\\V4CMovieMaster\\profiles\\bunny\\<name>.json
    %APPDATA%\\V4CMovieMaster\\profiles\\metadata\\<name>.json

    {"kind": "bunny", "name": "Movie night", "values": {"bunny_storage_zone": "…", …}}

Login presets (Bunny.net, OMDb, OpenSubtitles) are stored encrypted (see vault.py):

    {"kind": "bunny", "name": "Movie night", "sealed": "v4c1:…"}

They can still be copied between PCs and imported there, but only V4C Movie Master can read them.
Theme presets hold no secrets and stay plain JSON. Older plain login files are encrypted the first
time the app starts.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Optional

from .config import app_data_dir

KINDS = {
    "bunny": ("Bunny.net", ["bunny_storage_zone", "bunny_storage_password", "bunny_region",
                            "bunny_cdn_hostname", "bunny_base_path", "bunny_api_key"]),
    "metadata": ("OMDb", ["omdb_api_key"]),
    "opensubtitles": ("OpenSubtitles", ["opensubtitles_api_key", "opensubtitles_username",
                                        "opensubtitles_password"]),
    "theme": ("Theme", []),          # colour roles: filled in below from theme.PALETTE_KEYS
}


def _theme_keys():
    from .theme import PALETTE_KEYS
    KINDS["theme"] = ("Theme", list(PALETTE_KEYS))


_theme_keys()


class ProfileError(RuntimeError):
    pass


SECRET_KINDS = {"bunny", "metadata", "opensubtitles"}


def _values_of(kind: str, data: dict) -> dict:
    """The values in a preset file, decrypting sealed ones."""
    if "sealed" in data:
        from .vault import VaultError, unseal
        try:
            v = json.loads(unseal(data["sealed"]))
        except (VaultError, ValueError) as e:
            raise ProfileError(f"Can't open this preset: {e}") from e
        return v if isinstance(v, dict) else {}
    return data.get("values") if isinstance(data.get("values"), dict) else {}


def _file_data(kind: str, name: str, values: dict) -> dict:
    if kind in SECRET_KINDS:
        from .vault import seal
        return {"kind": kind, "name": name, "sealed": seal(json.dumps(values))}
    return {"kind": kind, "name": name, "values": values}


def encrypt_plain_files() -> int:
    """Encrypt login presets saved in plain text by older versions. Returns how many."""
    n = 0
    for kind in SECRET_KINDS:
        for f in folder(kind).glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                if data.get("kind") == kind and "values" in data and "sealed" not in data:
                    f.write_text(json.dumps(_file_data(kind, data.get("name") or f.stem, data["values"]),
                                            indent=2), encoding="utf-8")
                    n += 1
            except (OSError, ValueError):
                continue
    return n


def folder(kind: str) -> Path:
    d = app_data_dir() / "profiles" / kind
    d.mkdir(parents=True, exist_ok=True)
    return d


def _file_name(name: str) -> str:
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not safe:
        raise ProfileError("Give the preset a name.")
    return safe + ".json"


def list_profiles(kind: str) -> list[str]:
    names = []
    for f in sorted(folder(kind).glob("*.json"), key=lambda p: p.stem.lower()):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if data.get("kind") == kind:
                names.append(data.get("name") or f.stem)
        except (OSError, ValueError):
            continue
    return names


def _path_for(kind: str, name: str) -> Optional[Path]:
    for f in folder(kind).glob("*.json"):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("kind") == kind and (data.get("name") or f.stem) == name:
            return f
    return None


def load(kind: str, name: str) -> dict:
    p = _path_for(kind, name)
    if p is None:
        raise ProfileError(f"Preset '{name}' not found.")
    values = _values_of(kind, json.loads(p.read_text(encoding="utf-8")))
    keys = KINDS[kind][1]
    return {k: values[k] for k in keys if k in values}


def save(kind: str, name: str, values: dict) -> Path:
    keys = KINDS[kind][1]
    data = _file_data(kind, name.strip(), {k: values[k] for k in keys if k in values})
    old = _path_for(kind, name.strip())
    target = old or folder(kind) / _file_name(name)
    target.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return target


def delete(kind: str, name: str) -> None:
    p = _path_for(kind, name)
    if p:
        p.unlink()


def import_file(kind: str, path: str | Path) -> str:
    """Copy a preset file into the presets folder. Returns its name."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ProfileError(f"Not a valid preset file: {e}") from e
    if data.get("kind") != kind or not (isinstance(data.get("values"), dict) or "sealed" in data):
        raise ProfileError(f"This isn't a {KINDS[kind][0]} preset file.")
    values = _values_of(kind, data)               # also checks a sealed file opens
    name = data.get("name") or Path(path).stem
    target = folder(kind) / _file_name(name)
    if Path(path).resolve() != target.resolve():
        if kind in SECRET_KINDS:                  # store it encrypted, whatever it came as
            keys = KINDS[kind][1]
            target.write_text(json.dumps(_file_data(kind, name, {k: values[k] for k in keys if k in values}),
                                         indent=2), encoding="utf-8")
        else:
            shutil.copyfile(path, target)
    return name


# Not part of "which login is this": you can browse to another folder and still be on the same login.
_IGNORED_FOR_MATCH = {"bunny_base_path", "bunny_api_key"}


def matching(kind: str, settings: dict) -> Optional[str]:
    """The saved preset whose login values equal the current settings, if any."""
    keys = [k for k in KINDS[kind][1] if k not in _IGNORED_FOR_MATCH]
    for name in list_profiles(kind):
        try:
            vals = load(kind, name)
        except (ProfileError, OSError, ValueError):
            continue
        compared = [k for k in keys if k in vals]
        if compared and all(str(vals[k]) == str(settings.get(k, "")) for k in compared):
            return name
    return None


# ---------------------------------------------------------------- key files (all-in-one credentials)
# A key file bundles one or more login presets (Bunny.net, OMDb, OpenSubtitles) into a single sealed
# file, so a whole setup moves to another PC (or person) in one go:
#
#     {"kind": "v4c-keys", "version": 1, "sealed": "v4c1:…"}   (sealed: {"logins": [{kind, name, values}…]})
#
# Like single presets it's encrypted: only V4C Movie Master can read it. Dropped onto the window or
# picked with "Import Key", a key file (or a single login preset file) is imported automatically.
KEY_EXT = ".v4ckey"
KEY_KIND = "v4c-keys"
LOGIN_KINDS = ("bunny", "metadata", "opensubtitles")


def export_key_file(path: str | Path, logins: list[tuple[str, str, dict]]) -> Path:
    """Write ``logins`` ((kind, name, values) for login kinds) as one sealed key file."""
    from .vault import seal
    items = []
    for kind, name, values in logins:
        if kind not in LOGIN_KINDS:
            continue
        keys = KINDS[kind][1]
        vals = {k: values[k] for k in keys if values.get(k) not in (None, "")}
        if vals:
            items.append({"kind": kind, "name": name or KINDS[kind][0], "values": vals})
    if not items:
        raise ProfileError("Nothing to export: no logins are filled in.")
    path = Path(path)
    if path.suffix.lower() != KEY_EXT:
        path = path.with_suffix(KEY_EXT)
    path.write_text(json.dumps({"kind": KEY_KIND, "version": 1,
                                "sealed": seal(json.dumps({"logins": items}))}, indent=2), encoding="utf-8")
    return path


def read_key_file(path: str | Path) -> list[tuple[str, str, dict]]:
    """The logins in a key file, or in a single login preset file: [(kind, name, values)].
    Raises ProfileError if the file is neither (or can't be opened)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ProfileError(f"Not a key file: {e}") from e
    if not isinstance(data, dict):
        raise ProfileError("Not a key file.")
    if data.get("kind") == KEY_KIND:
        from .vault import VaultError, unseal
        try:
            payload = json.loads(unseal(data.get("sealed", "")))
        except (VaultError, ValueError) as e:
            raise ProfileError(f"This key file can't be opened: {e}") from e
        out = []
        for it in payload.get("logins") or []:
            kind = it.get("kind")
            if kind in LOGIN_KINDS and isinstance(it.get("values"), dict):
                keys = KINDS[kind][1]
                out.append((kind, str(it.get("name") or KINDS[kind][0]),
                            {k: v for k, v in it["values"].items() if k in keys}))
        if not out:
            raise ProfileError("This key file holds no logins.")
        return out
    kind = data.get("kind")
    if kind in LOGIN_KINDS and (isinstance(data.get("values"), dict) or "sealed" in data):
        values = _values_of(kind, data)
        keys = KINDS[kind][1]
        return [(kind, str(data.get("name") or Path(path).stem), {k: values[k] for k in keys if k in values})]
    raise ProfileError("This isn't a V4C Movie Master key or login file.")


def is_key_file(path: str | Path) -> bool:
    """Cheap check for drag & drop: a key file, or a JSON file that's a login preset."""
    p = Path(path)
    if p.suffix.lower() == KEY_EXT:
        return True
    if p.suffix.lower() != ".json" or not p.is_file() or p.stat().st_size > 1_000_000:
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and (data.get("kind") == KEY_KIND or data.get("kind") in LOGIN_KINDS)


def import_key_file(path: str | Path) -> list[tuple[str, str, dict]]:
    """Read a key / login file and save each login as a saved preset (same name: replaced)."""
    logins = read_key_file(path)
    for kind, name, values in logins:
        save(kind, name, values)
    return logins
