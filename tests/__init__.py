# Tests import each other as top-level modules ("from test_stress_helpers import ...").
# `discover -s tests` puts this folder on sys.path itself; `python -m unittest tests.test_x`
# does not, so add it here, on every platform (Windows too).
import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.append(_HERE)

# Linux / macOS only: fake the Windows-only pieces (does nothing on Windows). See _linux_shim.py.
from . import _linux_shim  # noqa: E402

_linux_shim.install()

from . import _real_windows  # noqa: E402

_real_windows.install()
