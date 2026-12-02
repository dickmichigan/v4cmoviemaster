"""The app's taskbar / dock entry: a progress bar behind its icon, and a flash when work is done.

``TaskbarProgress(window)`` picks a backend for the platform and quietly does nothing where none
works:

* **Windows**: the shell's ITaskbarList3 COM interface (progress, red when something failed) and
  FlashWindowEx (the taskbar button flashes until the window is brought to the front).
* **Linux**: the freedesktop / Unity launcher API (``com.canonical.Unity.LauncherEntry`` over
  D-Bus), which KDE Plasma, Ubuntu Dock, Dash to Dock, Plank and others read for a progress bar and
  an "urgent" highlight; plus Qt's own attention request (the window manager's urgency hint).
  Docks match it by the app's desktop file (see ``desktop.DESKTOP_ID``).
* **Anything else**: Qt's attention request only.

API: ``set(fraction)``, ``error(fraction)``, ``clear()``, ``attention(on)``.
"""

from __future__ import annotations

import uuid

from . import desktop

NOPROGRESS, INDETERMINATE, NORMAL, ERROR, PAUSED = 0, 1, 2, 4, 8

_CLSID_TASKBARLIST = "56FDF344-FD6D-11d0-958A-006097C9A090"
_IID_ITASKBARLIST3 = "EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF"
# vtable slots: IUnknown 0-2, ITaskbarList 3-7 (HrInit = 3), ITaskbarList2 8, ITaskbarList3 9+
_HRINIT, _SET_VALUE, _SET_STATE = 3, 9, 10
_STEPS = 1000

# FlashWindowEx flags
FLASHW_STOP, FLASHW_TRAY, FLASHW_TIMERNOFG = 0x0, 0x2, 0xC


class _WindowsBackend:
    def __init__(self, hwnd: int):
        self.hwnd = hwnd
        self._obj = None
        self._fns = {}
        try:
            self._init()
        except Exception:
            self._obj = None

    def _init(self):
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                        ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

        def guid(s):
            return GUID.from_buffer_copy(uuid.UUID(s).bytes_le)

        ole32 = ctypes.OleDLL("ole32")
        try:
            ole32.CoInitialize(None)            # Qt has normally done this already (then S_FALSE)
        except OSError:
            pass
        clsid, iid = guid(_CLSID_TASKBARLIST), guid(_IID_ITASKBARLIST3)
        obj = ctypes.c_void_p()
        ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(obj))
        if not obj.value:
            return
        vtbl = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        HR = ctypes.HRESULT
        self._fns = {
            "init": ctypes.WINFUNCTYPE(HR, ctypes.c_void_p)(vtbl[_HRINIT]),
            "value": ctypes.WINFUNCTYPE(HR, ctypes.c_void_p, wintypes.HWND, ctypes.c_ulonglong,
                                        ctypes.c_ulonglong)(vtbl[_SET_VALUE]),
            "state": ctypes.WINFUNCTYPE(HR, ctypes.c_void_p, wintypes.HWND, ctypes.c_int)(vtbl[_SET_STATE]),
        }
        self._fns["init"](obj)
        self._obj = obj

    def progress(self, state: int, steps: int | None):
        if self._obj is None:
            return
        try:
            self._fns["state"](self._obj, self.hwnd, state)
            if steps is not None:
                self._fns["value"](self._obj, self.hwnd, steps, _STEPS)
        except OSError:
            pass

    def attention(self, on: bool, window=None) -> bool:
        """Flash the taskbar button until the window comes to the front (or stop it)."""
        try:
            import ctypes
            from ctypes import wintypes

            class FLASHWINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                            ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]

            fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), self.hwnd,
                            (FLASHW_TRAY | FLASHW_TIMERNOFG) if on else FLASHW_STOP, 0, 0)
            ctypes.windll.user32.FlashWindowEx(ctypes.byref(fi))
            return True
        except Exception:
            return False


class _LauncherBackend:
    """freedesktop / Unity LauncherEntry over the D-Bus session bus (Linux docks and panels)."""
    PATH = "/com/canonical/unity/launcherentry/v4cmoviemaster"
    IFACE = "com.canonical.Unity.LauncherEntry"

    def __init__(self):
        self._bus = None
        try:
            from PySide6.QtDBus import QDBusConnection
            bus = QDBusConnection.sessionBus()
            self._bus = bus if bus.isConnected() else None
        except Exception:
            self._bus = None

    @property
    def available(self) -> bool:
        return self._bus is not None

    def _update(self, props: dict) -> bool:
        if self._bus is None:
            return False
        try:
            from PySide6.QtDBus import QDBusMessage
            msg = QDBusMessage.createSignal(self.PATH, self.IFACE, "Update")
            msg.setArguments([desktop.launcher_uri(), props])
            return bool(self._bus.send(msg))
        except Exception:
            return False

    def progress(self, state: int, steps: int | None):
        if state == NOPROGRESS:
            self._update({"progress-visible": False})
        else:
            self._update({"progress": (steps or 0) / _STEPS, "progress-visible": True})

    def attention(self, on: bool, window=None) -> bool:
        sent = self._update({"urgent": bool(on)})
        if on and window is not None:
            _qt_alert(window)                # the window manager's own "demands attention" hint
        return sent


def _qt_alert(window) -> bool:
    try:
        from PySide6.QtWidgets import QApplication
        QApplication.alert(window, 0)        # 0 = until the window is activated
        return True
    except Exception:
        return False


class TaskbarProgress:
    def __init__(self, hwnd: int, window=None):
        self.hwnd = hwnd
        self.window = window
        self._last = None
        self._flashing = False
        self._backend = None
        try:
            if desktop.IS_WINDOWS:
                self._backend = _WindowsBackend(hwnd)
            elif desktop.IS_LINUX:
                self._backend = _LauncherBackend()
        except Exception:
            self._backend = None

    @property
    def available(self) -> bool:
        b = self._backend
        if isinstance(b, _WindowsBackend):
            return b._obj is not None
        return bool(b is not None and getattr(b, "available", False))

    @property
    def flashing(self) -> bool:
        return self._flashing

    def _call(self, state: int, value: float | None = None):
        if self._backend is None:
            return
        key = (state, None if value is None else round(value * _STEPS))
        if key == self._last:                # the taskbar redraws on every call: skip repeats
            return
        self._last = key
        self._backend.progress(state, key[1])

    def set(self, fraction: float):
        """Normal (green) progress, 0..1."""
        self._call(NORMAL, max(0.0, min(1.0, fraction)))

    def error(self, fraction: float = 1.0):
        """Red bar: something failed."""
        self._call(ERROR, max(0.0, min(1.0, fraction)))

    def clear(self):
        self._call(NOPROGRESS)

    def attention(self, on: bool = True):
        """Flash / highlight the app's taskbar entry until it's focused (``on``), or stop."""
        if on == self._flashing:
            return
        self._flashing = on
        done = False
        if self._backend is not None:
            done = self._backend.attention(on, self.window)
        if on and not done and self.window is not None:
            _qt_alert(self.window)

