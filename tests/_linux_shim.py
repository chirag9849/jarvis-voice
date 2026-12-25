"""Test-only shim so that Windows-only imports do not break the tests on Linux / macOS.

Does NOTHING on Windows (`install()` returns at once when sys.platform == "win32").

Where it is loaded from (whichever comes first; it is safe to load twice):
  * `tests/__init__.py`     - `python -m unittest tests/test_x.py` (imports `tests.test_x`)
  * `jarvis/__init__.py`    - `python -m unittest discover -s tests` (test files are
                              imported as top-level modules there, so no `tests`
                              package is imported; the first `import jarvis` does it)
The shim never touches a real window, key, registry, mic or device: every stub function
returns a harmless default (0 / None / empty) and nothing is ever written anywhere.

What it fakes (only what is missing; a real module that imports fine is left alone):
  ctypes.windll / WinDLL / WINFUNCTYPE / WinError / GetLastError / HRESULT / oledll,
  winreg, comtypes, pycaw, uiautomation, monitorcontrol, sounddevice (when PortAudio is
  absent), subprocess.CREATE_NO_WINDOW & co, os.startfile (no-op), msvcrt,
  os.stat_result.st_file_attributes (via os.stat wrapper is NOT done: see cleanup tests).
"""
import ctypes
import importlib
import os
import subprocess
import sys
import types

_DONE = False


class _AnyMeta(type):
    """A class that answers every attribute with another harmless stub."""

    def __getattr__(cls, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return _make(name)

    def __call__(cls, *a, **k):
        if not cls.__dict__.get("_stub_root"):                      # a real subclass of a stub: build it normally
            return super().__call__(*a, **k)
        return Any(cls.__name__)               # the stub itself: a harmless fake object


def _make(name):
    return _AnyMeta(name, (), {"_stub_root": True})


class Any:
    """Fake foreign-library object: any attribute is another Any, any call returns 0."""

    def __init__(self, name="fake"):
        object.__setattr__(self, "_name", name)

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        value = Any(self._name + "." + name)
        object.__setattr__(self, name, value)     # same object each time (argtypes etc.)
        return value

    def __call__(self, *a, **k):
        return 0

    def __bool__(self):
        return True

    def __enter__(self):                          # "with auto.UIAutomationInitializerInThread():"
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(())

    def __repr__(self):
        return "<linux-shim %s>" % self._name


class _Fn(Any):
    """A fake DLL function that returns what `make()` says (argtypes / restype may be set)."""

    def __init__(self, name, call):
        super().__init__(name)
        object.__setattr__(self, "_call", call)

    def __call__(self, *a, **k):
        return self._call(*a, **k)


_LAST_ERROR = [0]


class _Kernel32(Any):
    """kernel32 with named mutexes that really exclude each other inside this process
    (a second CreateMutexW of a held name gives ERROR_ALREADY_EXISTS, 183). Nothing else
    is real; nothing outside this process can see them."""

    def __init__(self):
        super().__init__("kernel32")
        handles = {}                                 # handle -> name
        counter = [1000]

        def create(security=None, owned=False, name=None):
            counter[0] += 1
            _LAST_ERROR[0] = 183 if name in handles.values() else 0
            handles[counter[0]] = name
            return counter[0]

        def close(handle):
            handles.pop(handle, None)
            return 1
        for fn, call in (("CreateMutexW", create), ("CloseHandle", close),
                         ("ReleaseMutex", lambda h: 1)):
            object.__setattr__(self, fn, _Fn("kernel32." + fn, call))


class _StubModule(types.ModuleType):
    """A module whose unknown names are stub classes (usable as base classes too)."""

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        value = _make(name)
        setattr(self, name, value)
        return value


def _put_module(name, mod):
    sys.modules[name] = mod
    parent, _, child = name.rpartition(".")
    if parent and parent in sys.modules:
        setattr(sys.modules[parent], child, mod)


def _stub_if_missing(name, factory):
    if name in sys.modules:
        return
    try:
        importlib.import_module(name)
    except Exception:                       # ImportError, OSError (PortAudio), ...
        sys.modules.pop(name, None)
        factory(name)


def _generic(name):
    mod = _StubModule(name)
    mod.__path__ = []                       # lets "from pycaw.x import y" work
    mod.__linux_shim__ = True
    _put_module(name, mod)
    return mod


def _winreg(name):
    mod = _generic(name)
    for i, const in enumerate(["HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE", "HKEY_CLASSES_ROOT",
                               "HKEY_USERS", "HKEY_CURRENT_CONFIG"]):
        setattr(mod, const, 0x80000001 + i)
    for const, v in dict(KEY_READ=0x20019, KEY_WRITE=0x20006, KEY_SET_VALUE=2, KEY_QUERY_VALUE=1,
                         KEY_ALL_ACCESS=0xF003F, KEY_WOW64_64KEY=0x100, REG_SZ=1, REG_EXPAND_SZ=2,
                         REG_BINARY=3, REG_DWORD=4, REG_MULTI_SZ=7).items():
        setattr(mod, const, v)

    def _missing(*a, **k):                  # reads find nothing, writes are refused
        raise FileNotFoundError("winreg is not available on this platform (test shim)")

    for fn in ["OpenKey", "OpenKeyEx", "QueryValueEx", "QueryValue", "EnumKey", "EnumValue",
               "CreateKey", "CreateKeyEx", "SetValueEx", "SetValue", "DeleteKey", "DeleteValue",
               "ConnectRegistry", "QueryInfoKey"]:
        setattr(mod, fn, _missing)
    mod.CloseKey = lambda *a, **k: None
    mod.ExpandEnvironmentStrings = lambda s: s
    mod.error = OSError


def _sounddevice(name):
    mod = _generic(name)

    def _no_devices(*a, **k):
        raise mod.PortAudioError("no audio devices on this platform (test shim)")

    class PortAudioError(Exception):
        pass

    mod.PortAudioError = PortAudioError
    mod.query_devices = lambda *a, **k: []
    mod.query_hostapis = lambda *a, **k: ()
    mod.default = types.SimpleNamespace(device=(-1, -1), samplerate=None, channels=None)
    mod.InputStream = _no_devices
    mod.OutputStream = _no_devices
    mod.RawInputStream = _no_devices
    mod.RawOutputStream = _no_devices
    mod.play = _no_devices
    mod.rec = _no_devices
    mod.check_input_settings = _no_devices
    mod.check_output_settings = _no_devices


def _install_ctypes():
    win = Any("windll")
    win.kernel32 = _Kernel32()
    if not hasattr(ctypes, "windll"):
        ctypes.windll = win
    if not hasattr(ctypes, "oledll"):
        ctypes.oledll = Any("oledll")
    if not hasattr(ctypes, "WinDLL"):
        ctypes.WinDLL = lambda name=None, *a, **k: (
            win.kernel32 if str(name).lower().startswith("kernel32") else Any("WinDLL(%s)" % name))
    if not hasattr(ctypes, "OleDLL"):
        ctypes.OleDLL = lambda name=None, *a, **k: Any("OleDLL(%s)" % name)
    if not hasattr(ctypes, "WINFUNCTYPE"):
        ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE      # type only, never bound to a real DLL
    if not hasattr(ctypes, "WinError"):
        ctypes.WinError = lambda code=0, descr=None: OSError(code, descr or "WinError (test shim)")
    if not hasattr(ctypes, "GetLastError"):
        ctypes.GetLastError = lambda: 0
    if not hasattr(ctypes, "FormatError"):
        ctypes.FormatError = lambda code=0: "error %s (test shim)" % code
    if not hasattr(ctypes, "get_last_error"):
        ctypes.get_last_error = lambda: _LAST_ERROR[0]
    if not hasattr(ctypes, "set_last_error"):
        ctypes.set_last_error = lambda v: 0
    if not hasattr(ctypes, "HRESULT"):
        ctypes.HRESULT = ctypes.c_long
    # The fake DLLs hand back 0 where Windows would hand back a buffer; copying into that null
    # pointer would crash the whole test process. Make a null destination a no-op instead.
    if not getattr(ctypes.memmove, "_linux_shim", False):
        _real_memmove = ctypes.memmove

        def memmove(dst, src, count):
            if dst is None or getattr(dst, "value", dst) in (None, 0):
                return dst
            return _real_memmove(dst, src, count)
        memmove._linux_shim = True
        ctypes.memmove = memmove
    try:                                            # real on Linux (types only)
        importlib.import_module("ctypes.wintypes")
    except Exception:
        pass


def _install_os_subprocess():
    for flag, value in dict(CREATE_NO_WINDOW=0, CREATE_NEW_CONSOLE=0, CREATE_NEW_PROCESS_GROUP=0,
                            DETACHED_PROCESS=0, STARTF_USESHOWWINDOW=0, SW_HIDE=0,
                            BELOW_NORMAL_PRIORITY_CLASS=0, IDLE_PRIORITY_CLASS=0).items():
        if not hasattr(subprocess, flag):
            setattr(subprocess, flag, value)
    if not hasattr(subprocess, "STARTUPINFO"):
        class STARTUPINFO:
            def __init__(self, **k):
                self.dwFlags = 0
                self.wShowWindow = 0
        subprocess.STARTUPINFO = STARTUPINFO
    if not hasattr(os, "startfile"):
        def startfile(path, operation="open", *a, **k):    # never opens anything
            return None
        os.startfile = startfile


def install():
    global _DONE
    if sys.platform == "win32" or _DONE:
        return
    _DONE = True
    _install_ctypes()
    _install_os_subprocess()
    _stub_if_missing("winreg", _winreg)
    _stub_if_missing("msvcrt", _generic)
    _stub_if_missing("sounddevice", _sounddevice)
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:                  # tests import each other as top-level modules
        sys.path.append(here)                 # (discover does this itself; file mode does not)
    # tkinter is not installed in cloud images; no window is ever created through the stub
    for name in ["tkinter", "tkinter.ttk", "tkinter.font", "tkinter.messagebox", "tkinter.filedialog"]:
        _stub_if_missing(name, _generic)
    for name in ["comtypes", "comtypes.client", "comtypes.gen", "comtypes.automation", "pycaw",
                 "pycaw.pycaw", "pycaw.constants", "pycaw.utils", "pycaw.api",
                 "uiautomation", "monitorcontrol", "pythoncom", "pywintypes"]:
        _stub_if_missing(name, _generic)
