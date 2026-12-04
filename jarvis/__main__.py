import sys

if sys.platform != "win32":
    # A Mac or Linux Python with tkinter got past the import check below and stopped
    # with "module 'ctypes' has no attribute 'windll'" (2026-12-02).
    print("Jarvis runs on Windows 11 only: it uses Windows' own window, audio and UI "
          "Automation features. See the README's Limits section.", file=sys.stderr)
    raise SystemExit(1)

try:
    from .app import main
except ImportError as exc:  # e.g. no tkinter
    if sys.stderr:
        print(f"Jarvis could not start: {exc}. It needs Windows 11 and a Python with "
              "tkinter (the python.org installer includes it).", file=sys.stderr)
    raise SystemExit(1)

main()
