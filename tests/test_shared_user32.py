"""`ctypes.windll.user32` is one object for the whole app: a callback or structure type one
module pins on a shared function breaks every other module that calls it (2026-11-28:
overlay.py's EnumDisplayMonitors types broke control.monitors(), so no screen command
worked in the running app, while each module's own tests passed). Load every module the
way the app does, then make the real calls. They only read the screen list."""
from __future__ import annotations

import importlib
import pkgutil
import unittest

import jarvis


class SharedUser32Test(unittest.TestCase):
    def test_the_screen_lists_work_with_every_module_loaded(self):
        for m in pkgutil.iter_modules(jarvis.__path__):
            # modelaudit never loads in the app: filecheck runs it with MarkItDown's own Python, which has openpyxl
            if m.name not in ("__main__", "modelaudit"):
                importlib.import_module("jarvis." + m.name)
        from jarvis import control, overlay
        screens = control.monitors()
        self.assertTrue(screens)
        self.assertEqual(sum(m["primary"] for m in screens), 1)
        self.assertEqual(len(overlay.all_monitors()), len(screens))
        for handle in overlay.all_monitors():                # what the dots pills use
            (left, top, right, bottom), scale = overlay.monitor_area(handle)
            self.assertTrue(right > left and bottom > top and scale >= 1.0)
        self.assertTrue(control.monitors())                   # and again afterwards


if __name__ == "__main__":
    unittest.main()
