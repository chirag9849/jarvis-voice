"""Make one screen Windows' primary ("main") display (design note: "make my second
monitor my main monitor"). The same change as Settings > Display > "Make this my main
display", done with Windows' display configuration API (QueryDisplayConfig /
SetDisplayConfig) instead of clicking: Windows' primary is the screen at (0, 0), so every
screen moves by the same amount. Resolutions, refresh rates (his screen numbers depend
on them), rotation, scaling and the screens' places next to each other stay as they are.

`set_primary(device)` takes a GDI device name ("\\\\.\\DISPLAY2", `control.monitors()`).
`validate=True` only asks Windows whether the change would be accepted: nothing moves.
Tests pass a fake `api`.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

QDC_ONLY_ACTIVE_PATHS = 0x2
SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x20
SDC_VALIDATE = 0x40
SDC_APPLY = 0x80
SDC_SAVE_TO_DATABASE = 0x200
SDC_ALLOW_CHANGES = 0x400
MODE_SOURCE = 1
GET_SOURCE_NAME = 1


class _Luid(ctypes.Structure):
    _fields_ = [("low", wintypes.DWORD), ("high", wintypes.LONG)]


class _SourceInfo(ctypes.Structure):                      # 20 bytes
    _fields_ = [("adapter", _Luid), ("id", ctypes.c_uint32), ("mode", ctypes.c_uint32),
                ("status", ctypes.c_uint32)]


class _TargetInfo(ctypes.Structure):                      # 48 bytes
    _fields_ = [("adapter", _Luid), ("id", ctypes.c_uint32), ("mode", ctypes.c_uint32),
                ("technology", ctypes.c_uint32), ("rotation", ctypes.c_uint32),
                ("scaling", ctypes.c_uint32), ("rate_num", ctypes.c_uint32),
                ("rate_den", ctypes.c_uint32), ("scanline", ctypes.c_uint32),
                ("available", wintypes.BOOL), ("status", ctypes.c_uint32)]


class _Path(ctypes.Structure):                            # 72 bytes
    _fields_ = [("source", _SourceInfo), ("target", _TargetInfo), ("flags", ctypes.c_uint32)]


class _SourceMode(ctypes.Structure):
    _fields_ = [("width", ctypes.c_uint32), ("height", ctypes.c_uint32),
                ("pixel_format", ctypes.c_uint32), ("x", wintypes.LONG), ("y", wintypes.LONG)]


class _ModeUnion(ctypes.Union):                           # 48 bytes (the target mode's size)
    _fields_ = [("source", _SourceMode), ("raw", ctypes.c_uint64 * 6)]


class _Mode(ctypes.Structure):                            # 64 bytes
    _fields_ = [("type", ctypes.c_uint32), ("id", ctypes.c_uint32), ("adapter", _Luid),
                ("u", _ModeUnion)]


class _Header(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("adapter", _Luid),
                ("id", ctypes.c_uint32)]


class _SourceName(ctypes.Structure):
    _fields_ = [("header", _Header), ("name", ctypes.c_wchar * 32)]


class _Api:
    """The real Windows calls."""

    def query(self):
        """(paths, modes) of the active screens."""
        u = ctypes.windll.user32
        n_paths, n_modes = ctypes.c_uint32(), ctypes.c_uint32()
        err = u.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(n_paths),
                                            ctypes.byref(n_modes))
        if err:
            raise OSError(err, "GetDisplayConfigBufferSizes failed")
        paths = (_Path * n_paths.value)()
        modes = (_Mode * n_modes.value)()
        err = u.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(n_paths), paths,
                                   ctypes.byref(n_modes), modes, None)
        if err:
            raise OSError(err, "QueryDisplayConfig failed")
        return (_Path * n_paths.value).from_buffer(paths), \
            (_Mode * n_modes.value).from_buffer(modes)

    def source_name(self, adapter, source_id) -> str:
        req = _SourceName()
        req.header.type = GET_SOURCE_NAME
        req.header.size = ctypes.sizeof(req)
        req.header.adapter = adapter
        req.header.id = source_id
        if ctypes.windll.user32.DisplayConfigGetDeviceInfo(ctypes.byref(req)):
            return ""
        return req.name

    def apply(self, paths, modes, flags: int) -> int:
        return ctypes.windll.user32.SetDisplayConfig(len(paths), paths, len(modes), modes,
                                                     flags)


def set_primary(device: str, validate: bool = False, api=None) -> str:
    """"done", "already" (it is the main one now), "missing" (no active screen by that
    device name) or "failed <Windows error>"."""
    api = api or _Api()
    paths, modes = api.query()
    sources = [m for m in modes if m.type == MODE_SOURCE]
    origin = None
    for path in paths:
        src = path.source
        if api.source_name(src.adapter, src.id).lower() != device.lower():
            continue
        for m in sources:
            if m.id == src.id and (m.adapter.low, m.adapter.high) == \
                    (src.adapter.low, src.adapter.high):
                origin = (m.u.source.x, m.u.source.y)
        break
    if origin is None:
        return "missing"
    if origin == (0, 0) and not validate:
        return "already"
    for m in sources:                      # one source mode per desktop, cloned or not
        m.u.source.x -= origin[0]
        m.u.source.y -= origin[1]
    flags = SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES
    flags |= SDC_VALIDATE if validate else SDC_APPLY | SDC_SAVE_TO_DATABASE
    err = api.apply(paths, modes, flags)
    return f"failed {err}" if err else "done"
