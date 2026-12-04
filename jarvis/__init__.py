"""Jarvis: a local, voice-only assistant for this PC."""
import sys as _sys

if _sys.platform != "win32" and "unittest" in _sys.modules:
    # Test-only Linux shim (tests/_linux_shim.py). Absent in a normal install: then nothing happens.
    try:
        from tests import _linux_shim
        _linux_shim.install()
    except ImportError:
        pass
