import os
import sys

if sys.platform != "win32":
    # A Mac or Linux Python with tkinter got past the import check below and stopped
    # with "module 'ctypes' has no attribute 'windll'" (2026-12-02).
    print("Jarvis runs on Windows 11 only: it uses Windows' own window, audio and UI "
          "Automation features. See the README's Limits section.", file=sys.stderr)
    raise SystemExit(1)

try:
    # numpy sets aside about 490 MB for 24 maths threads Jarvis never uses (2026-12-25). It
    # reads this once, as it loads; children start clean. scipy does the same, but only one
    # file of it is loaded (jarvis.aec).
    mine = "OPENBLAS_NUM_THREADS" not in os.environ
    if mine:
        os.environ["OPENBLAS_NUM_THREADS"] = "1"
    import numpy  # noqa: F401
    if mine:
        del os.environ["OPENBLAS_NUM_THREADS"]
    from .app import main
except ImportError as exc:  # e.g. no tkinter
    if sys.stderr:
        print(f"Jarvis could not start: {exc}. It needs Windows 11 and a Python with "
              "tkinter (the python.org installer includes it).", file=sys.stderr)
    raise SystemExit(1)

main()
