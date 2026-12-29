"""Jarvis: a local, voice-only assistant for this PC."""
import os as _os
import sys as _sys

# numpy's maths library reserves ~30 MB of memory per processor thread when it is imported (492 MB here), for work
# Jarvis doesn't do. Set before anything imports numpy (2026-12-29).
_os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

if _sys.platform != "win32" and "unittest" in _sys.modules:
    # Test-only Linux shim (tests/_linux_shim.py). Absent in a normal install: then nothing happens.
    try:
        from tests import _linux_shim
        _linux_shim.install()
    except ImportError:
        pass
