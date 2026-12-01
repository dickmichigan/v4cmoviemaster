"""Progress on the Windows taskbar button (the bar that fills behind the app's icon).

Uses the shell's ITaskbarList3 COM interface directly through ctypes. Anywhere else (or if the
call fails for any reason) every method quietly does nothing.
"""

from __future__ import annotations

import sys
import uuid

NOPROGRESS, INDETERMINATE, NORMAL, ERROR, PAUSED = 0, 1, 2, 4, 8

_CLSID_TASKBARLIST = "56FDF344-FD6D-11d0-958A-006097C9A090"
_IID_ITASKBARLIST3 = "EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF"
# vtable slots: IUnknown 0-2, ITaskbarList 3-7 (HrInit = 3), ITaskbarList2 8, ITaskbarList3 9+
_HRINIT, _SET_VALUE, _SET_STATE = 3, 9, 10
_STEPS = 1000


class TaskbarProgress:
    def __init__(self, hwnd: int):
        self.hwnd = hwnd
        self._obj = None
        self._fns = {}
        self._last = None
        if sys.platform == "win32":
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

    @property
    def available(self) -> bool:
        return self._obj is not None

    def _call(self, state: int, value: float | None = None):
        if self._obj is None:
            return
        key = (state, None if value is None else round(value * _STEPS))
        if key == self._last:                # the taskbar redraws on every call: skip repeats
            return
        self._last = key
        try:
            self._fns["state"](self._obj, self.hwnd, state)
            if value is not None:
                self._fns["value"](self._obj, self.hwnd, key[1], _STEPS)
        except OSError:
            pass

    def set(self, fraction: float):
        """Normal (green) progress, 0..1."""
        self._call(NORMAL, max(0.0, min(1.0, fraction)))

    def error(self, fraction: float = 1.0):
        """Red bar: something failed."""
        self._call(ERROR, max(0.0, min(1.0, fraction)))

    def clear(self):
        self._call(NOPROGRESS)
