"""Keeping credentials (storage passwords, API keys) out of plain sight.

Two kinds of protection:

* ``seal`` / ``unseal``: authenticated encryption with a key built into the app. Used for the
  saved-login preset files, so they stay portable between PCs running V4C Movie Master but read
  as noise to anything else (a text editor, a script, a file-sync service). Format:
  ``v4c1:`` + base64(16-byte nonce + ciphertext + 32-byte tag). The cipher is HMAC-SHA256 in
  counter mode (a keyed PRF stream), authenticated with a separate HMAC-SHA256 key over the nonce
  and ciphertext (encrypt-then-MAC), so a tampered file is rejected instead of decoded wrongly.
* ``protect_local`` / ``unprotect_local``: for settings.json. On Windows the value is encrypted
  with DPAPI for the current Windows user, with app-specific entropy, so it opens only for your
  account and only through this app (``dpapi:`` prefix). Elsewhere it falls back to ``seal``.

This is "basic" protection, as asked: it stops casual reading, copying and accidental sharing.
Someone with the app's own code (or, for DPAPI, logged in as you) could still decrypt.

Plain (unencrypted) values from older versions are still read, and are encrypted the next time
they're saved.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import sys

_APP_SECRET = b"V4C-Movie-Master/credentials/2026-12:7f3a91c4e2b8d05a6c1f9e3b2a7d4c80"
_SALT = b"v4c.vault.v1"
SEALED = "v4c1:"
DPAPI = "dpapi:"

# settings.json keys that hold secrets
SECRET_SETTINGS = ("bunny_storage_password", "bunny_api_key", "omdb_api_key", "opensubtitles_api_key",
                   "opensubtitles_password")


class VaultError(ValueError):
    pass


_keys: tuple[bytes, bytes] | None = None


def _derive() -> tuple[bytes, bytes]:
    global _keys
    if _keys is None:
        k = hashlib.pbkdf2_hmac("sha256", _APP_SECRET, _SALT, 120_000, dklen=64)
        _keys = (k[:32], k[32:])
    return _keys


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < n:
        out += hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:n])


def seal(text: str) -> str:
    """Encrypt + authenticate ``text`` with the app's key."""
    enc, mac = _derive()
    nonce = os.urandom(16)
    data = text.encode("utf-8")
    ct = bytes(a ^ b for a, b in zip(data, _stream(enc, nonce, len(data))))
    tag = hmac.new(mac, nonce + ct, hashlib.sha256).digest()
    return SEALED + base64.urlsafe_b64encode(nonce + ct + tag).decode("ascii")


def unseal(token: str) -> str:
    if not token.startswith(SEALED):
        raise VaultError("Not an encrypted value")
    try:
        raw = base64.urlsafe_b64decode(token[len(SEALED):].encode("ascii"))
    except (ValueError, UnicodeError) as e:
        raise VaultError("Damaged encrypted value") from e
    if len(raw) < 48:
        raise VaultError("Damaged encrypted value")
    enc, mac = _derive()
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    if not hmac.compare_digest(tag, hmac.new(mac, nonce + ct, hashlib.sha256).digest()):
        raise VaultError("This file wasn't made by V4C Movie Master, or it has been changed")
    return bytes(a ^ b for a, b in zip(ct, _stream(enc, nonce, len(ct)))).decode("utf-8")


# ---------------------------------------------------------------- Windows DPAPI
_ENTROPY = hashlib.sha256(_APP_SECRET + b"/dpapi").digest()


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b: bytes):
        buf = ctypes.create_string_buffer(b, len(b))
        return BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    src, _b1 = blob(data)
    ent, _b2 = blob(_ENTROPY)
    out = BLOB()
    flags = 0x1  # CRYPTPROTECT_UI_FORBIDDEN
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(src), ctypes.c_wchar_p("V4C Movie Master"), ctypes.byref(ent),
                                      None, None, flags, ctypes.byref(out))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(src), None, ctypes.byref(ent), None, None, flags,
                                        ctypes.byref(out))
    if not ok:
        raise VaultError(f"Windows couldn't {'protect' if protect else 'unlock'} the value "
                         f"(error {ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect_local(text: str) -> str:
    """For values stored on this PC only (settings.json)."""
    if not text:
        return text
    if sys.platform == "win32":
        try:
            return DPAPI + base64.urlsafe_b64encode(_dpapi(text.encode("utf-8"), True)).decode("ascii")
        except Exception:
            pass
    return seal(text)


def unprotect_local(value) -> str:
    """Reads protect_local() and seal() values; plain text from older versions passes through."""
    if not isinstance(value, str) or not value:
        return value or ""
    if value.startswith(DPAPI):
        if sys.platform != "win32":
            raise VaultError("This value was protected by Windows for another user or PC")
        return _dpapi(base64.urlsafe_b64decode(value[len(DPAPI):].encode("ascii")), False).decode("utf-8")
    if value.startswith(SEALED):
        return unseal(value)
    return value


def protect_settings(settings: dict) -> dict:
    """A copy of ``settings`` with the secrets encrypted, for writing to disk."""
    out = dict(settings)
    for k in SECRET_SETTINGS:
        if out.get(k):
            out[k] = protect_local(str(out[k]))
    return out


def unprotect_settings(settings: dict) -> dict:
    """Decrypts the secrets in place. A value that can't be opened (e.g. settings.json copied from
    another Windows account) is cleared, so the app asks for it again instead of failing."""
    for k in SECRET_SETTINGS:
        if settings.get(k):
            try:
                settings[k] = unprotect_local(settings[k])
            except (VaultError, ValueError, OSError):
                settings[k] = ""
    return settings


# ---------------------------------------------------------------- redaction
MASK = "••••••"


def redact(text: str, secrets) -> str:
    """Remove secret values from text shown or logged. Covers the exact secret strings, ``apikey=…``
    URL parameters, and the header / dict forms a key appears as in a traceback or ``requests`` repr
    (``AccessKey: …``, ``'AccessKey': '…'``, ``Authorization: Bearer …``)."""
    if not text:
        return text
    out = str(text)
    for s in secrets:
        s = str(s or "")
        if len(s) >= 4:
            out = out.replace(s, MASK)
    out = re.sub(r"(?i)((?:api[_-]?key|apikey|password|token|accesskey)=)[^&\s'\"]+", r"\1" + MASK, out)
    # header / dict / assignment forms: <name> [:=] [Bearer] <value>, quoted or not
    out = re.sub(r"(?i)(['\"]?(?:access[_-]?key|api[_-]?key|apikey|authorization|password|token|secret|"
                 r"storage[_-]?password)['\"]?\s*[:=]\s*)(?:Bearer\s+)?['\"]?[^\s'\",}&)]+",
                 lambda m: m.group(1) + MASK, out)
    return out


def settings_secrets(settings: dict) -> list[str]:
    return [settings.get(k, "") for k in SECRET_SETTINGS]


# ---------------------------------------------------------------- crash safety
# Unhandled errors print a traceback to stderr (a crash log or popup in a packaged build). A
# traceback can carry a secret (a request header dict, a URL, an error message echoing a key), so the
# global handlers below redact it first, using the keys last applied by the running app.
_live_secrets: list[str] = []


def set_live_secrets(secrets) -> None:
    """Tell the crash handlers the current secrets to scrub (called whenever settings are applied)."""
    global _live_secrets
    _live_secrets = [str(s) for s in secrets if s]


def install_excepthook() -> None:
    """Redact tracebacks from unhandled exceptions, in the main thread and in worker threads, before
    they reach stderr. Chains to whatever handler was installed before."""
    import sys
    import threading
    import traceback as _tb

    def hook(exc_type, exc, tb):
        try:
            text = redact("".join(_tb.format_exception(exc_type, exc, tb)), _live_secrets)
        except Exception:
            text = "Unexpected error (details withheld to protect stored credentials).\n"
        try:                                # stderr can be None in a windowed build; never emit raw
            if sys.stderr is not None:
                sys.stderr.write(text)
                sys.stderr.flush()
        except Exception:
            pass

    sys.excepthook = hook
    if hasattr(threading, "excepthook"):   # Python 3.8+: catches errors in threads too
        def thread_hook(args):
            if args.exc_type is SystemExit:
                return
            hook(args.exc_type, args.exc_value, args.exc_traceback)
        threading.excepthook = thread_hook
