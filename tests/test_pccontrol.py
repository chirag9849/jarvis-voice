"""PC controls (jarvis/pccontrol.py): fake DDC monitors, fake Bluetooth, fake clipboard
history, fake capture, fake es.exe. Nothing here touches the real PC."""
import base64
import logging
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np

from jarvis import pccontrol as pc
from jarvis import tools


MONS = [
    {"handle": 101, "rect": (3840, 6, 5760, 1086), "number": 1, "name": "right, 144 Hz",
     "primary": False, "hz": 144},
    {"handle": 102, "rect": (1920, 0, 3840, 1080), "number": 2, "name": "middle, 240 Hz",
     "primary": False, "hz": 240},
    {"handle": 103, "rect": (0, 0, 1536, 864), "number": 3, "name": "left, projector, main",
     "primary": True, "hz": 60},
]


class FakeDdc:
    """Screen 1 and 2 answer DDC/CI; the projector (3) doesn't."""

    def __init__(self):
        self.phys = {101: [(11, "Generic PnP Monitor")], 102: [(12, "Generic PnP Monitor")],
                     103: [(13, "Generic PnP Monitor")]}
        self.vals = {(11, 0x10): 50, (12, 0x10): 80, (11, 0x60): 0x0F, (12, 0x60): 0x12}
        self.max = 100
        self.sets = []
        self.closed = []
        self.caps_calls = 0
        self.caps_str = "(prot(monitor)type(LCD)vcp(10 12 60(0F 11 12)))"

    def physical(self, hmon):
        return list(self.phys.get(hmon, []))

    def get(self, h, code):
        if h == 13:
            raise OSError("no DDC/CI answer")
        return self.vals.get((h, code), 0), self.max

    def set(self, h, code, value):
        if h == 13:
            raise OSError("refused")
        self.sets.append((h, code, value))
        self.vals[(h, code)] = value

    def caps(self, h):
        self.caps_calls += 1
        if h == 13:
            raise OSError("no caps")
        return self.caps_str

    def close(self, h):
        self.closed.append(h)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _enable(**extra):
    ddc = FakeDdc()
    clock = Clock()
    fakes = dict(monitors=lambda: [dict(m) for m in MONS], monitor_of=lambda hwnd, mons: 2,
                 front_hwnd=lambda: 555, ddc=ddc, clock=clock, sleep=clock.sleep,
                 bt=FakeBt([]), set_output=lambda i: None, clip=lambda op, n: {"ok": False},
                 lock=lambda: True, capture=lambda r: np.zeros((2, 2, 3), np.uint8),
                 window_rect=lambda h: (10, 10, 110, 60), pictures=lambda: Path("C:/nowhere"),
                 write=lambda p, b: None, now=lambda: datetime(2026, 11, 20, 16, 45, 3),
                 run=lambda a, timeout=8.0: (0, b""), es_path=lambda: None,
                 open_path=lambda p: None)
    fakes.update(extra)
    pc.enable({}, **fakes)
    return ddc, clock


def run(name, args):
    p = pc.plan(name, args)
    return p.run()


class MatchTests(unittest.TestCase):
    def setUp(self):
        _enable()

    def tearDown(self):
        pc.disable()

    def test_positives(self):
        cases = {
            "Hey Jarvis, dim the middle screen": ("brightness", {"screen": "middle", "step": -30}),
            "screen 1 brightness 70": ("brightness", {"screen": "1", "level": 70}),
            "set screen one brightness to seventy percent": ("brightness", {"screen": "1", "level": 70}),
            "all screens to 30%": ("brightness", {"screen": "all", "level": 30}),
            "brighter": ("brightness", {"screen": "front", "step": 15}),
            "make it darker": ("brightness", {"screen": "front", "step": -15}),
            "brightness to max": ("brightness", {"screen": "front", "level": 100}),
            "turn down the brightness on screen 2": ("brightness", {"screen": "2", "step": -15}),
            "brightness kam karo": ("brightness", {"screen": "front", "step": -15}),
            "main screen brightness 40": ("brightness", {"screen": "main", "level": 40}),
            "switch screen 1 to HDMI": ("monitor_input", {"screen": "1", "input": "hdmi"}),
            "change the middle monitor to display port": ("monitor_input", {"screen": "middle", "input": "display port"}),
            "connect my headphones": ("headphones", {"op": "connect", "name": ""}),
            "disconnect my headphones": ("headphones", {"op": "disconnect", "name": ""}),
            "connect the airpods": ("headphones", {"op": "connect", "name": "airpods"}),
            "connect my sony headphones": ("headphones", {"op": "connect", "name": "sony"}),
            "headphones connect karo": ("headphones", {"op": "connect", "name": ""}),
            "lock the PC": ("lock_pc", {}),
            "lock my computer": ("lock_pc", {}),
            "pc lock kar do": ("lock_pc", {}),
            "put back what I copied before": ("clipboard_back", {"n": 1}),
            "paste what I copied before that": ("clipboard_back", {"n": 1}),
            "the second thing I copied": ("clipboard_back", {"n": 1}),
            "the third item in my clipboard": ("clipboard_back", {"n": 2}),
            "take a screenshot": ("screenshot", {"target": "front"}),
            "screenshot the middle screen": ("screenshot", {"target": "middle"}),
            "take a screenshot of screen 1": ("screenshot", {"target": "1"}),
            "screenshot this window": ("screenshot", {"target": "window"}),
            "screenshot of all screens": ("screenshot", {"target": "all"}),
            "find the file called budget": ("find_file", {"query": "budget"}),
            "where is my resume pdf": ("find_file", {"query": "resume pdf"}),
            "find my tax pdf": ("find_file", {"query": "tax pdf"}),
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(pc.match(text), want)

    def test_commands_examples_match(self):
        for c in pc.COMMANDS:
            for say in c["say"]:
                if say == "open the first one":
                    continue
                with self.subTest(say=say):
                    got = pc.match(say)
                    self.assertIsNotNone(got)
                    self.assertEqual(got[0], c["action"])
            self.assertEqual(c["bucket"], "pc")

    def test_negatives(self):
        for text in ("I need to lock the door", "he said lock the pc", "lock the door",
                     "where is my phone", "find my phone", "search for python tutorials",
                     "connect to wifi priya", "the screen is too bright", "I copied that before",
                     "take a screenshot later maybe", "dim sum", "brightness", "connect my speaker",
                     "switch to hdmi", "open the first one", "the brightness was great in that movie",
                     "lock and load", "put it back", "I need to find the file later",
                     "my headphones are dead", "shut down the pc", "restart the computer",
                     "put the pc to sleep", "screen 1", ""):
            with self.subTest(text=text):
                self.assertIsNone(pc.match(text))

    def test_alt_disagreeing_blocks_changes(self):
        self.assertIsNone(pc.match("lock the pc", alt="look at the pc"))
        self.assertEqual(pc.match("lock the pc", alt="lock the computer"), ("lock_pc", {}))
        self.assertEqual(pc.match("find my tax pdf", alt="find my tax pd"),
                         ("find_file", {"query": "tax pdf"}))

    def test_open_first_only_after_a_search(self):
        _enable(es_path=lambda: "C:/Everything/es.exe",
                run=lambda a, timeout=8.0: (0, b"E:\\Docs\\Resume.pdf\r\nE:\\Docs\\Resume old.pdf\r\n"))
        self.assertIsNone(pc.match("open the first one"))
        run("find_file", {"query": "resume pdf"})
        self.assertEqual(pc.match("open the first one"), ("find_file", {"open": 1}))
        self.assertEqual(pc.match("open the second one"), ("find_file", {"open": 2}))


class SecretTests(unittest.TestCase):
    def test_secrets(self):
        # Made-up values. Key-shaped ones are split so secret scanners never flag this file.
        for s in ("482913", "Your OTP is 482913", "password: hunter2!", "Tr0ub4dor&3x",
                  "sk-ant-api03-abcdefghijklmnopqrstuvwxyz012345",
                  "gh" + "p_abcdefghijklmnopqrstuvwxyz0123456789",
                  "AK" + "IAABCDEFGHIJKLMNOP", "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw",
                  "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc",
                  "4111 1111 1111 1111", "my key is xQ9#vL2!pR7zK4mW8nB3tY6uE",
                  "a3f5c8d9e2b1a4f6c7d8e9f0a1b2c3d4e5f6a7b8",
                  "https://example.com/reset?tok" + "en=" + "abcdef123456", "Copied back: 'Tr0ub4dor&3x!'",
                  "the wifi password is on the fridge: Xk9mPq2rTz"):
            with self.subTest(s=s):
                self.assertTrue(pc.looks_secret(s))

    def test_not_secrets(self):
        for s in ("meeting notes for tomorrow's review", "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                  "arjun@example.com", "internationalization", "Hello there", "Call me at 5",
                  "The quick brown fox jumps over the lazy dog", "Interstellar 2014",
                  "Connected WH-1000XM4. Sound is on it now.", "Screen 2 brightness 40%."):
            with self.subTest(s=s):
                self.assertFalse(pc.looks_secret(s))

    def test_preview_whole_words_no_dots(self):
        long = "meeting notes for the quarterly business review with the finance and product teams next Tuesday"
        p = pc.preview(long)
        self.assertLessEqual(len(p), 80)
        self.assertTrue(long.startswith(p))
        self.assertNotIn("...", p)
        self.assertTrue(long[len(p)] == " ")


class BrightnessTests(unittest.TestCase):
    def tearDown(self):
        pc.disable()

    def test_level_on_one_screen_by_hmonitor(self):
        ddc, _ = _enable()
        out = run("brightness", {"screen": "1", "level": 70})
        self.assertEqual(out, "Screen 1 brightness 70%.")
        self.assertEqual(ddc.sets, [(11, 0x10, 70)])
        self.assertIn(11, ddc.closed)

    def test_scaled_to_monitor_maximum(self):
        ddc, _ = _enable()
        ddc.max = 50
        ddc.vals[(12, 0x10)] = 25
        out = run("brightness", {"screen": "middle", "step": -15})
        self.assertEqual(out, "Screen 2 brightness 35%.")
        self.assertEqual(ddc.sets, [(12, 0x10, 18)])

    def test_all_screens_projector_refuses(self):
        ddc, _ = _enable()
        out = run("brightness", {"screen": "all", "level": 30})
        self.assertEqual(out, "Screens 1 and 2 brightness 30%. Screen 3 doesn't let me "
                              "change its brightness.")
        self.assertEqual(sorted(s[0] for s in ddc.sets), [11, 12])

    def test_front_screen_and_clamp(self):
        ddc, _ = _enable()
        ddc.vals[(12, 0x10)] = 95
        self.assertEqual(run("brightness", {"screen": "front", "step": 15}), "Screen 2 brightness 100%.")

    def test_main_is_his_screen_2_not_windows_primary(self):
        ddc, _ = _enable()
        self.assertEqual(run("brightness", {"screen": "main", "level": 40}), "Screen 2 brightness 40%.")

    def test_projector_and_bad_number(self):
        _enable()
        self.assertEqual(run("brightness", {"screen": "projector", "level": 40}),
                         "Screen 3 doesn't let me change its brightness.")
        self.assertEqual(run("brightness", {"screen": "4", "level": 40}),
                         "You have 3 screens: say 1 to 3.")

    def test_bad_args(self):
        _enable()
        with self.assertRaises(tools.ToolError):
            pc.plan("brightness", {"screen": "1", "level": 140})
        with self.assertRaises(tools.ToolError):
            pc.plan("brightness", {"screen": "1"})
        self.assertIsNone(pc.plan("web_search", {}))


class InputTests(unittest.TestCase):
    def tearDown(self):
        pc.disable()

    def test_ambiguous_hdmi_asks_then_answer_matches(self):
        ddc, _ = _enable()
        out = run("monitor_input", {"screen": "1", "input": "hdmi"})
        self.assertIsInstance(out, tools.Question)
        self.assertEqual(out.text, "Screen 1: HDMI 1 or HDMI 2?")
        self.assertEqual(pc.match("HDMI 2"), ("monitor_input", {"screen": "1", "input": "HDMI 2"}))
        self.assertEqual(run("monitor_input", {"screen": "1", "input": "HDMI 2"}),
                         "Screen 1 is on HDMI 2 now.")
        self.assertEqual(ddc.sets, [(11, 0x60, 0x12)])
        self.assertEqual(ddc.caps_calls, 1)                  # capabilities cached

    def test_already_and_unreported(self):
        ddc, _ = _enable()
        self.assertEqual(run("monitor_input", {"screen": "2", "input": "hdmi 2"}),
                         "Screen 2 is already on HDMI 2.")
        self.assertEqual(run("monitor_input", {"screen": "2", "input": "dvi"}),
                         "Screen 2 doesn't report that input. It has: DisplayPort 1, HDMI 1, HDMI 2.")
        self.assertEqual(run("monitor_input", {"screen": "3", "input": "hdmi"}),
                         "Screen 3 doesn't let me switch its input.")
        self.assertEqual(ddc.sets, [])

    def test_unknown_input(self):
        _enable()
        with self.assertRaises(tools.ToolError):
            run("monitor_input", {"screen": "1", "input": "bluetooth"})


class FakeBt:
    def __init__(self, devs, connect_after=None):
        self.devs = devs
        self.sent = []
        self.connect_after = connect_after      # becomes connected after N devices() calls
        self.calls = 0

    def devices(self):
        self.calls += 1
        if self.connect_after is not None and self.sent and self.calls > self.connect_after:
            for d in self.devs:
                if any(f in d["filters"] for f, _ in self.sent):
                    d["connected"] = True
                    d["render"] = [(r[0], r[1], True) for r in d["render"]]
        return [dict(d, render=list(d["render"])) for d in self.devs]

    def send(self, f, prop):
        self.sent.append((f, prop))
        for d in self.devs:
            if prop == pc.KSPROPERTY_ONESHOT_DISCONNECT and f in d["filters"]:
                d["connected"] = False
        return True


def _dev(name, connected=False):
    key = name.lower().replace(" ", "")
    return {"key": key, "name": name, "connected": connected,
            "filters": [f"{{2}}.\\\\?\\bthenum#{key}\\src", f"{{2}}.\\\\?\\bthhfenum#{key}\\wave"],
            "render": [(f"id-hf-{key}", f"Headset ({name} Hands-Free)", connected),
                       (f"id-st-{key}", f"Headphones ({name})", connected)]}


class HeadphoneTests(unittest.TestCase):
    def tearDown(self):
        pc.disable()

    def test_connect_named_then_switch_output_stereo(self):
        bt = FakeBt([_dev("WH-1000XM4"), _dev("AirPods Pro")], connect_after=2)
        outs = []
        _enable(bt=bt, set_output=outs.append)
        out = run("headphones", {"op": "connect", "name": "wh 1000xm4"})
        self.assertEqual(out, "Connected WH-1000XM4. Sound is on it now.")
        self.assertEqual([p for _, p in bt.sent], [pc.KSPROPERTY_ONESHOT_RECONNECT] * 2)
        self.assertEqual(outs, ["id-st-wh-1000xm4"])

    def test_several_asks_and_answer(self):
        bt = FakeBt([_dev("WH-1000XM4"), _dev("AirPods Pro"), _dev("Mi Portable BT Speaker 16W")])
        _enable(bt=bt)
        out = run("headphones", {"op": "connect", "name": ""})
        self.assertIsInstance(out, tools.Question)
        self.assertEqual(out.text, "Which one: WH-1000XM4, AirPods Pro?")
        self.assertEqual(pc.match("the airpods pro"),
                         ("headphones", {"op": "connect", "name": "AirPods Pro"}))
        self.assertEqual(pc.match("the first one"),
                         ("headphones", {"op": "connect", "name": "WH-1000XM4"}))
        self.assertEqual(bt.sent, [])

    def test_disconnect_generic_picks_the_connected_one(self):
        bt = FakeBt([_dev("WH-1000XM4"), _dev("Sound Slick IV", connected=True)])
        _enable(bt=bt)
        self.assertEqual(run("headphones", {"op": "disconnect", "name": ""}), "Disconnected Sound Slick IV.")
        self.assertEqual({p for _, p in bt.sent}, {pc.KSPROPERTY_ONESHOT_DISCONNECT})

    def test_connect_times_out(self):
        bt = FakeBt([_dev("AirPods Pro")])
        _enable(bt=bt)
        out = run("headphones", {"op": "connect", "name": "airpods"})
        self.assertIsInstance(out, tools.Failed)
        self.assertIn("Couldn't connect AirPods Pro", out)

    def test_already_connected_just_switches(self):
        bt = FakeBt([_dev("AirPods Pro", connected=True)])
        outs = []
        _enable(bt=bt, set_output=outs.append)
        self.assertEqual(run("headphones", {"op": "connect", "name": ""}),
                         "AirPods Pro is already connected. Sound is on it now.")
        self.assertEqual(bt.sent, [])

    def test_none_paired(self):
        _enable(bt=FakeBt([]))
        self.assertEqual(run("headphones", {"op": "connect", "name": ""}),
                         "I don't see any paired Bluetooth headphones.")


class LockClipShotFindTests(unittest.TestCase):
    def tearDown(self):
        pc.disable()

    def test_lock(self):
        calls = []
        _enable(lock=lambda: calls.append(1) or True)
        self.assertEqual(run("lock_pc", {}), "Locked.")
        self.assertEqual(calls, [1])

    def _clip(self, text=None, kind="text", status="Success", enabled=True, set_ok=True):
        calls = []

        def clip(op, n):
            calls.append((op, n))
            if not enabled:
                return {"ok": True, "enabled": False, "status": "ClipboardHistoryDisabled"}
            if op == "get":
                t64 = base64.b64encode((text or "").encode()).decode()
                return {"ok": status == "Success", "kind": kind, "text64": t64, "status": status,
                        "count": 5}
            return {"ok": set_ok, "status": "Success" if set_ok else "AccessDenied"}
        return clip, calls

    def test_clipboard_text_preview(self):
        clip, calls = self._clip("meeting notes for the quarterly business review with the finance and product teams")
        _enable(clip=clip)
        out = run("clipboard_back", {"n": 1})
        self.assertEqual(out, "Copied back: 'meeting notes for the quarterly business review with "
                              "the finance and product'. Press Ctrl+V to paste it.")
        self.assertEqual(calls, [("get", 1), ("set", 1)])

    def test_clipboard_secret_never_shown_or_logged(self):
        clip, _ = self._clip("Tr0ub4dor&3x!")
        _enable(clip=clip)
        with self.assertLogs("jarvis", level="DEBUG") as cm:
            logging.getLogger("jarvis.pccontrol").debug("marker")
            out = run("clipboard_back", {"n": 1})
        self.assertEqual(out, "Copied back the item before that. I won't show it: it looks "
                              "like a password or code.")
        self.assertNotIn("Tr0ub4dor", out)
        self.assertNotIn("Tr0ub4dor", "\n".join(cm.output))

    def test_clipboard_picture_off_and_short(self):
        clip, _ = self._clip(kind="picture")
        _enable(clip=clip)
        self.assertEqual(run("clipboard_back", {"n": 2}), "Copied back a picture. Press Ctrl+V to paste it.")
        clip, _ = self._clip(enabled=False)
        _enable(clip=clip)
        self.assertEqual(run("clipboard_back", {"n": 1}), pc.HISTORY_OFF)
        _enable(clip=lambda op, n: {"ok": False, "status": "NoItem", "count": 1})
        self.assertIsInstance(run("clipboard_back", {"n": 3}), tools.Failed)

    def test_screenshot_screen_saved_in_pictures(self):
        with tempfile.TemporaryDirectory() as _:
            d = "Q:/NoSuchDrive/Pictures"            # write is faked; nothing is created
            got = {}
            rects = []
            _enable(pictures=lambda: Path(d), capture=lambda r: rects.append(r) or np.zeros((4, 4, 3), np.uint8),
                    write=lambda p, b: got.update(path=p, data=b))
            out = run("screenshot", {"target": "middle"})
            self.assertEqual(rects, [(1920, 0, 3840, 1080)])
            self.assertEqual(got["path"], Path(d) / "Screenshots" / "Jarvis 2026-11-20 16-45-03 screen 2.png")
            self.assertTrue(got["data"].startswith(b"\x89PNG"))
            self.assertIn(str(Path(d) / "Screenshots"), out)

    def test_screenshot_window_and_all(self):
        rects = []
        _enable(capture=lambda r: rects.append(r) or np.zeros((2, 2, 3), np.uint8),
                pictures=lambda: Path("C:/Users/x/OneDrive/Pictures"))
        self.assertIn("window", run("screenshot", {"target": "window"}))
        run("screenshot", {"target": "all"})
        self.assertEqual(rects, [(10, 10, 110, 60), (0, 0, 5760, 1086)])

    def test_screenshot_never_appdata(self):
        _enable(pictures=lambda: Path("C:/Users/x/AppData/Local/Packages/Pictures"))
        self.assertNotIn("appdata", str(pc.screenshot_dir()).lower())

    def test_find_needs_everything(self):
        _enable(es_path=lambda: None)
        self.assertEqual(run("find_file", {"query": "resume pdf"}), pc.NO_EVERYTHING)

    def test_find_lists_top5_and_opens_only_safe(self):
        seen = []
        listing = "\r\n".join(["C:\\Users\\x\\AppData\\Local\\Temp\\resume.pdf", "E:\\Docs\\Resume 2026.pdf",
                               "E:\\Docs\\Resume.pdf", "E:\\Old\\resume.pdf", "D:\\a\\resume v2.pdf",
                               "D:\\b\\resume v3.pdf", "D:\\c\\resume v4.pdf", "D:\\x\\resume.exe"])
        opened = []
        _enable(es_path=lambda: "C:/Everything/es.exe",
                run=lambda a, timeout=8.0: seen.append(a) or (0, listing.encode()),
                open_path=lambda p: opened.append(p))
        out = run("find_file", {"query": "resume pdf"})
        self.assertEqual(seen[0][1:], ["-n", "1000", "-sort", "date-modified-descending", "resume", "ext:pdf"])
        self.assertIn("1. Resume 2026.pdf  (E:\\Docs)", out)
        self.assertIn("5. resume v3.pdf  (D:\\b)", out)
        self.assertNotIn("AppData", out)
        self.assertNotIn("v4", out)
        self.assertEqual(run("find_file", {"open": 2}), "Opened Resume.pdf.")
        self.assertEqual(opened, ["E:\\Docs\\Resume.pdf"])
        self.assertEqual(run("find_file", {"open": 9}), "I found 5: say a number from 1 to 5.")

    def test_window_picture_keeps_to_the_screens(self):
        rects = []
        for r, want in (((-32000, -32000, -31840, -31972), None),           # minimised
                        ((5700, 900, 6100, 1200), (5700, 900, 5760, 1086))):   # partly off the screens
            _enable(window_rect=lambda h, r=r: r, capture=lambda r: rects.append(r) or np.zeros((2, 2, 3), np.uint8),
                    pictures=lambda: Path("Q:/nowhere"), write=lambda p, b: None)
            out = run("screenshot", {"target": "window"})
            if want is None:
                self.assertIn("isn't on a screen", out)
                self.assertEqual(rects, [])
            else:
                self.assertEqual(rects, [want])

    def test_find_by_a_loosely_said_name(self):
        self.assertEqual(pc._es_terms("chapter two pdf"), ["chapter", "two|2", "ext:pdf"])
        self.assertEqual(pc._es_terms("chapter 2 pdf"), ["chapter", "2|two", "ext:pdf"])
        self.assertEqual(pc._es_terms("arjun's notes"), ["arjun", "notes"])

    def test_find_offers_the_closest_when_a_word_is_wrong(self):
        from jarvis import files
        names = [os.path.join("E:" + os.sep, "Docs", n)
                 for n in ("Harbour Hotel valuation.pdf", "Hotel bill.txt", "Valuation basics.pdf")]
        index = mock.Mock()
        index.search.return_value = [files.Hit(p, False, 1.0) for p in names]
        opened = []
        with mock.patch.object(files, "SHARED", index):
            _enable(es_path=lambda: "C:/Everything/es.exe", run=lambda a, timeout=8.0: (0, b""),
                    open_path=lambda p: opened.append(p))
            out = run("find_file", {"query": "harbor hotel valuation pdf"})
            self.assertIn("The closest:\n1. Harbour Hotel valuation.pdf", out)
            self.assertNotIn("basics", out)
            self.assertNotIn("bill", out)
            run("find_file", {"open": 1})
            self.assertEqual(opened, names[:1])
            self.assertIsInstance(run("find_file", {"query": "zebra pdf"}), tools.Failed)

    def test_a_found_file_that_is_gone_says_so(self):
        gone = os.path.join("Q:" + os.sep, "None", "Resume.pdf")
        self.assertEqual(pc._open_path_real(gone), "Resume.pdf isn't there any more.")

    def test_open_the_last_download(self):
        for text, kind in (("open the last download", ""), ("Open my latest download.", ""),
                           ("open the last file I downloaded", ""), ("open the most recent downloaded file", ""),
                           ("open the last PDF I downloaded", "pdf"), ("open what I just downloaded", "")):
            with self.subTest(text=text):
                self.assertEqual(pc.match(text, text), ("find_file", {"latest": True, "kind": kind}))
        for text in ("open the downloads folder", "open the last tab", "download the last file",
                     "open the last download folder"):
            with self.subTest(text=text):
                self.assertIsNone(pc.match(text))
        self.assertIsNone(pc.match("open the last download", "open the last tab"))
        with tempfile.TemporaryDirectory() as d:
            opened = []
            _enable(downloads=lambda: d, open_path=lambda p: opened.append(Path(p).name))
            latest = {"latest": True, "kind": ""}
            self.assertIn("no file", run("find_file", latest))

            def put(name, ahead, data=b"x"):
                (Path(d) / name).write_bytes(data)
                t = time.time() + ahead
                os.utime(Path(d) / name, (t, t))
            put("old.pdf", 10), put("song.mp3", 20)
            self.assertEqual(run("find_file", latest), "Opened song.mp3.")
            self.assertEqual(run("find_file", {"latest": True, "kind": "pdf"}), "Opened old.pdf.")
            put("setup.exe", 30)
            self.assertIn("setup.exe. I only open", run("find_file", latest))
            put("film.mkv.crdownload", 40)
            self.assertIn("isn't finished", run("find_file", latest))
            self.assertEqual(opened, ["song.mp3", "old.pdf"])
            # An unfinished film is no reason to hold back the PDF; an unfinished PDF is.
            self.assertEqual(run("find_file", {"latest": True, "kind": "pdf"}), "Opened old.pdf.")
            put("bill.pdf.crdownload", 50)
            self.assertIn("isn't finished", run("find_file", {"latest": True, "kind": "pdf"}))

    def test_the_last_download_is_never_a_lock_hidden_empty_or_temp_file(self):
        import ctypes
        with tempfile.TemporaryDirectory() as d:
            opened = []
            _enable(downloads=lambda: d, open_path=lambda p: opened.append(Path(p).name))
            for ahead, (name, data) in enumerate((("Report.docx", b"x"), ("~$Report.docx", b"x"), ("empty.pdf", b""),
                                                  ("half.tmp", b"x"), ("secret.txt", b"x")), 1):
                if name == "secret.txt" and sys.platform != "win32":
                    continue                             # the hidden attribute is Windows only
                p = Path(d) / name
                p.write_bytes(data)
                os.utime(p, (time.time() + 10 * ahead,) * 2)
            if sys.platform == "win32":
                self.assertTrue(ctypes.windll.kernel32.SetFileAttributesW(str(Path(d) / "secret.txt"), 2))
            run("find_file", {"latest": True, "kind": ""})
            run("find_file", {"latest": True, "kind": "word"})
            self.assertEqual(opened, ["Report.docx"] * 2)

    def test_find_refuses_programs(self):
        _enable(es_path=lambda: "C:/Everything/es.exe",
                run=lambda a, timeout=8.0: (0, b"D:\\x\\setup.exe\r\n"), open_path=lambda p: 1 / 0)
        run("find_file", {"query": "the file called setup"})
        self.assertEqual(run("find_file", {"open": 1}), "I only open folders, videos, music and documents.")

    def test_find_everything_not_running(self):
        _enable(es_path=lambda: "C:/Everything/es.exe", run=lambda a, timeout=8.0: (8, b""))
        self.assertEqual(run("find_file", {"query": "budget"}), "Everything isn't running. Start it, then ask again.")

    def test_off_until_enabled(self):
        pc.disable()
        self.assertEqual(pc.plan("lock_pc", {}).run(), "PC controls are off.")


if __name__ == "__main__":
    unittest.main()
