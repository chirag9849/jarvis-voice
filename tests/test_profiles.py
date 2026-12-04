"""The "Who's watching?" profile picker (jarvis.profiles, design note: "pre-record
what profile I am choosing ... tell it to Jarvis directly").

Everything here is fake: the screen (OCR lines, clicks, the address), the clock, the
eyes, the store (a temp file). Nothing may touch the owner's real Brave, mouse, OCR,
network or data/ files."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import browser, catalog, eyes, extras, netflix_flow as nf, profiles as P
from jarvis import streaming_flow as sf, tools

REGION = (100, 80, 2020, 1080)


class _NoRealScreen:
    """Anything that reaches the real screen by mistake fails loudly."""

    def __getattr__(self, name):
        raise AssertionError(f"the real screen was used ({name})")


_GUARD = mock.patch.object(P, "SCREEN", _NoRealScreen())


def setUpModule():
    _GUARD.start()


def tearDownModule():
    _GUARD.stop()


def ln(text, x, y, h=24):
    """One OCR line: words left to right, 14 px a letter, 7 px apart (region pixels)."""
    words, cx = [], x
    for w in text.split():
        words.append([w, cx, y, 14 * len(w), h])
        cx += 14 * len(w) + 7
    return {"t": text, "w": words}


def _width(text):
    ws = text.split()
    return sum(14 * len(w) for w in ws) + 7 * (len(ws) - 1)


def picker(names=("Arjun", "Mom", "Dad", "Kids"), one_line=False, heading="Who's watching?",
           drop=()):
    """The picker as OCR reads it: names centred under evenly spaced pictures, the row
    centred on the page (1920 wide). drop: places whose names OCR didn't read."""
    lines = [ln(heading, 760, 250, 48)] if heading else []
    mid = (REGION[2] - REGION[0]) / 2
    xs = [int(mid + (i - (len(names) - 1) / 2) * 300 - _width(n) / 2)
          for i, n in enumerate(names)]
    keep = [i for i in range(len(names)) if i + 1 not in drop]
    names, xs = [names[i] for i in keep], [xs[i] for i in keep]
    if one_line:
        words = []
        for n, x in zip(names, xs):
            words.extend(ln(n, x, 560)["w"])
        lines.append({"t": " ".join(names), "w": words})
    else:
        lines.extend(ln(n, x, 560) for n, x in zip(names, xs))
    lines.append(ln("Manage Profiles", 820, 720))
    return lines


HOME = [ln("Continue Watching for Arjun", 120, 300), ln("Trending Now", 120, 600)]
LOCK = [ln("Profile Lock is currently on.", 700, 300),
        ln("Enter your PIN to access this profile.", 640, 360), ln("Forgot PIN?", 860, 600)]
MANAGE = [ln("Manage Profiles:", 760, 250, 48), ln("Arjun", 460, 560), ln("Mom", 760, 560),
          ln("Done", 900, 760)]


class Win:
    def __init__(self, hwnd=77):
        self.NativeWindowHandle = hwnd


class FakeScreen:
    """A made-up Brave page: `page` is what OCR reads; a click turns it into `after` (and
    the address into `after_url`)."""

    def __init__(self, page=None, url="netflix.com/search?q=dark", after=None,
                 after_url=None, front=77):
        self.t = 0.0
        self.page = list(page or [])
        self.url_now = url
        self.after = list(HOME if after is None else after)
        self.after_url = after_url
        self.front_hwnd = front
        self.clicks = []
        self.ocr_calls = 0
        self.said = []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def say(self, status, text):
        self.said.append(text)

    def window(self, hwnd):
        return Win(hwnd)

    def front(self):
        return self.front_hwnd

    def bring_up(self, win):
        self.front_hwnd = win.NativeWindowHandle
        return True

    def url(self, win):
        return self.url_now

    def region(self, win):
        return REGION

    def ocr(self, region):
        self.ocr_calls += 1
        return self.page

    def click(self, hwnd, x, y, what):
        self.clicks.append((x, y))
        self.page = self.after
        if self.after_url:
            self.url_now = self.after_url
        return True


class Base(unittest.TestCase):
    """profiles on, with a temp store and a fake screen."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "profiles.json"
        self.store = P.Store(self.path)
        self.screen = FakeScreen(picker())
        self.p = [mock.patch.object(P, "STORE", self.store),
                  mock.patch.object(P, "SCREEN", self.screen),
                  mock.patch.object(P, "_ON", True),
                  mock.patch.object(P, "_CFG", dict(P.DEFAULTS))]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        self.tmp.cleanup()

    def point_of(self, name):
        tiles = P.read(picker(), REGION).tiles
        return next(t.point for t in tiles if t.name == name)


# ---- reading the page ------------------------------------------------------------------

class Reading(unittest.TestCase):
    def test_names_left_to_right_with_places(self):
        look = P.read(picker(), REGION)
        self.assertEqual(look.kind, "picker")
        self.assertEqual(look.names, ["Arjun", "Mom", "Dad", "Kids"])
        self.assertEqual([t.place for t in look.tiles], [1, 2, 3, 4])

    def test_click_goes_on_the_picture_above_the_name(self):
        t = P.read(picker(), REGION).tiles[1]          # "Mom", its name at y 560
        self.assertEqual(t.point[0], (t.box[0] + t.box[2]) // 2)
        self.assertEqual(t.point[1], REGION[1] + 560 - int(2.5 * 24))
        self.assertLess(t.point[1], t.box[1])           # above the name itself

    def test_names_read_as_one_line_are_split(self):
        look = P.read(picker(names=("Arjun Sharma", "Mom", "Kids"), one_line=True), REGION)
        self.assertEqual(look.names, ["Arjun Sharma", "Mom", "Kids"])

    def test_manage_add_and_heading_are_never_names(self):
        lines = picker() + [ln("Add Profile", 1660, 560), ln("+ Add", 1700, 600)]
        look = P.read(lines, REGION)
        self.assertNotIn("Add Profile", look.names)
        self.assertNotIn("Manage Profiles", look.names)
        self.assertEqual(look.names, ["Arjun", "Mom", "Dad", "Kids"])

    def test_other_headings(self):
        for h in ("Who’s watching?", "Whos watching", "Choose your profile",
                  "Select a profile"):
            self.assertEqual(P.read(picker(heading=h), REGION).kind, "picker", h)

    def test_lock_manage_and_plain_pages(self):
        self.assertEqual(P.read(LOCK, REGION).kind, "lock")
        self.assertEqual(P.read(MANAGE, REGION).kind, "manage")
        self.assertEqual(P.read(HOME, REGION).kind, "")
        self.assertEqual(P.read([], REGION).kind, "")

    def test_picker_addresses(self):
        for site, url in (("netflix", "https://www.netflix.com/ProfilesGate?nextpage=x"),
                          ("prime", "primevideo.com/profiles"),
                          ("hotstar", "www.hotstar.com/in/onboarding/profile")):
            self.assertTrue(P.picker_url(site, url), url)
        for url in ("netflix.com/browse", "netflix.com/search?q=profile", "", None):
            self.assertFalse(P.picker_url("netflix", url), url)

    def test_find(self):
        tiles = P.read(picker(), REGION).tiles
        self.assertEqual(P.find(tiles, "arjun").place, 1)
        self.assertEqual(P.find(tiles, "Arjin").name, "Arjun")     # misheard
        self.assertEqual(P.find(tiles, "", 3).name, "Dad")
        self.assertEqual(P.find(tiles, "", -1).name, "Kids")
        self.assertEqual(P.find(tiles, "Priya", 2).name, "Mom")      # name gone: its place
        self.assertIsNone(P.find(tiles, "Priya"))
        self.assertIsNone(P.find(tiles, "", 9))


# ---- his answer ---------------------------------------------------------------------------

class Answers(unittest.TestCase):
    NAMES = ["Arjun", "Mom", "Dad", "Kids"]

    def test_numbers_and_ordinals(self):
        for said, want in (("profile 2", 2), ("2", 2), ("the second one", 2), ("second", 2),
                           ("Profile number three.", 3), ("first", 1), ("4th", 4),
                           ("doosra", 2), ("do", 2), ("teesra wala", 3), ("pehla", 1),
                           ("the last one", -1)):
            self.assertEqual(P.parse_choice(said, self.NAMES), ("place", want), said)

    def test_names(self):
        self.assertEqual(P.parse_choice("Arjun", self.NAMES), ("name", "Arjun"))
        self.assertEqual(P.parse_choice("arjin's profile", self.NAMES), ("name", "Arjun"))
        self.assertEqual(P.parse_choice("Mom.", self.NAMES), ("name", "Mom"))

    def test_never_mind_and_new_commands(self):
        self.assertEqual(P.parse_choice("never mind", self.NAMES), "")
        for said in ("pause the video", "what time is it", "open YouTube and play lofi music"):
            self.assertIsNone(P.parse_choice(said, self.NAMES), said)
        self.assertIsNone(P.parse_choice("banana", self.NAMES))      # not a name there
        self.assertEqual(P.parse_choice("Priya", []), ("name", "Priya"))   # names unread


# ---- at the picker -------------------------------------------------------------------------

class AtPicker(Base):
    def test_off_does_nothing(self):
        with mock.patch.object(P, "_ON", False):
            self.assertIsNone(P.at_picker("netflix", Win()))
        self.assertEqual(self.screen.ocr_calls, 0)

    def test_no_picker_showing(self):
        self.screen.page = HOME
        self.assertIsNone(P.at_picker("netflix", Win(), wait_s=0.0))
        self.assertEqual(self.screen.clicks, [])

    def test_waits_for_a_picker_page_to_load(self):
        screen = self.screen
        screen.page = []
        real_ocr = screen.ocr

        def ocr(region):
            if screen.ocr_calls >= 2:
                screen.page = picker()
            return real_ocr(region)
        screen.ocr = ocr
        got = P.at_picker("netflix", Win())
        self.assertIsInstance(got, P.PickerAsk)

    def test_no_default_asks_and_clicks_nothing(self):
        got = P.at_picker("netflix", Win())
        self.assertIsInstance(got, P.PickerAsk)
        self.assertIn("who's watching", got)                 # the old text for old callers
        self.assertEqual(got.names, ["Arjun", "Mom", "Dad", "Kids"])
        self.assertEqual(self.screen.clicks, [])

    def test_saved_name_is_clicked_and_checked(self):
        self.store.put("netflix", "Arjun", None)
        got = P.at_picker("netflix", Win())
        self.assertIsInstance(got, P.Picked)
        self.assertEqual(got.name, "Arjun")
        self.assertEqual(self.screen.clicks, [self.point_of("Arjun")])
        self.assertEqual(self.store.get("netflix"), {"name": "Arjun", "place": 1})  # learned

    def test_saved_place_is_clicked_and_its_name_learned(self):
        self.store.put("netflix", "", 2)
        got = P.at_picker("netflix", Win())
        self.assertIsInstance(got, P.Picked)
        self.assertEqual(self.screen.clicks, [self.point_of("Mom")])
        self.assertEqual(self.store.get("netflix"), {"name": "Mom", "place": 2})

    def test_name_moved_place(self):
        self.store.put("netflix", "Dad", 1)
        P.at_picker("netflix", Win())
        self.assertEqual(self.screen.clicks, [self.point_of("Dad")])
        self.assertEqual(self.store.get("netflix"), {"name": "Dad", "place": 3})

    def test_saved_one_not_on_the_page_asks(self):
        self.store.put("netflix", "Priya", None)
        got = P.at_picker("netflix", Win())
        self.assertIsInstance(got, P.PickerAsk)
        self.assertIn("Priya", got.note)
        self.assertEqual(self.screen.clicks, [])

    def test_kids_profile_never_clicked(self):
        self.store.put("netflix", "Kids", None)
        self.assertEqual(P.at_picker("netflix", Win()), P.KIDS_NOTE)
        self.assertEqual(self.screen.clicks, [])

    def test_a_lock_after_the_click_stops(self):
        self.store.put("netflix", "Mom", 2)
        self.screen.after = LOCK
        self.assertEqual(P.at_picker("netflix", Win()), P.LOCK_NOTE)
        self.assertEqual(len(self.screen.clicks), 1)          # never typed, never again

    def test_lock_or_settings_page_never_clicked(self):
        self.store.put("netflix", "Arjun", 1)
        for page, want in ((LOCK, P.LOCK_NOTE), (MANAGE, "profile settings")):
            self.screen.page = page
            got = P.at_picker("netflix", Win())
            self.assertIn(want, got)
            self.assertNotIsInstance(got, (P.Picked, P.PickerAsk))
        self.assertEqual(self.screen.clicks, [])

    def test_still_on_the_picker_after_the_click(self):
        self.store.put("netflix", "Arjun", 1)
        self.screen.after = picker()
        got = P.at_picker("netflix", Win())
        self.assertIn("still asks who's watching", got)
        self.assertEqual(len(self.screen.clicks), 1)
        self.assertLessEqual(self.screen.t, P.LEAVE_S + 1.0)

    def test_picker_address_left_counts_only_when_the_address_moved_on(self):
        self.store.put("prime", "Arjun", 1)
        self.screen.url_now = "primevideo.com/profiles"
        self.screen.after = []
        got = P.at_picker("prime", Win())
        self.assertIn("still asks", got)                      # blank page, same address
        self.screen.page = picker()
        self.screen.after_url = "primevideo.com/storefront"
        self.assertIsInstance(P.at_picker("prime", Win()), P.Picked)

    def test_window_not_in_front_is_brought_up_first(self):
        self.store.put("hotstar", "Arjun", 1)
        self.screen.front_hwnd = 5
        self.assertIsInstance(P.at_picker("hotstar", hwnd=77), P.Picked)

    def test_auto_pick_off(self):
        self.store.put("netflix", "Arjun", 1)
        with mock.patch.object(P, "_CFG", {"auto_pick": False}):
            self.assertIsInstance(P.at_picker("netflix", Win()), P.PickerAsk)
        self.assertEqual(self.screen.clicks, [])

    def test_unreadable_page(self):
        self.screen.ocr = mock.Mock(side_effect=RuntimeError("no OCR"))
        self.assertIsNone(P.at_picker("netflix", Win(), wait_s=0.0))


# ---- the question and running the request again -------------------------------------------

class Wrap(Base):
    def flow(self, *results):
        """A request's run: gives `results` in turn, then None."""
        out = list(results)
        calls = []

        def run():
            calls.append(1)
            return out.pop(0) if out else None
        return run, calls

    def test_picked_runs_the_request_again(self):
        run, calls = self.flow(P.Picked("netflix", "Arjun"))
        self.assertIsNone(P.wrap("netflix", run)())
        self.assertEqual(len(calls), 2)

    def test_reruns_are_capped(self):
        run = mock.Mock(return_value=P.Picked("netflix", "Arjun"))
        got = P.wrap("netflix", run)()
        self.assertIsInstance(got, P.Picked)
        self.assertEqual(run.call_count, 1 + P.RERUNS)

    def test_other_results_pass_through(self):
        for r in (None, "Netflix didn't start.", tools.Question("Which show?")):
            run, _ = self.flow(r)
            self.assertIs(P.wrap("netflix", run)(), r)

    def ask(self):
        ask = P.PickerAsk("netflix", Win(), ["Arjun", "Mom", "Dad", "Kids"])
        run, calls = self.flow(ask)
        q = P.wrap("netflix", run)()
        self.assertIsInstance(q, tools.Question)
        return q, calls

    def test_asks_which_profile(self):
        q, _ = self.ask()
        self.assertTrue(q.text.startswith("Which Netflix profile? Say its name or number."))
        self.assertIn("Arjun, Mom, Dad, Kids", q.text)

    def test_answer_by_number_clicks_saves_says_and_runs_again(self):
        q, calls = self.ask()
        out = q.on_answer("profile 2")
        self.assertEqual(self.screen.clicks, [self.point_of("Mom")])
        self.assertEqual(self.store.get("netflix"), {"name": "Mom", "place": 2})
        self.assertEqual(out, "I'll use Mom from now on. Say 'change my Netflix profile' to "
                              "change it.")
        self.assertEqual(len(calls), 2)                     # the request ran again
        self.assertEqual(P.parse("change my Netflix profile")[1]["op"], "change")

    def test_answer_by_name_and_hindi(self):
        q, _ = self.ask()
        q.on_answer("Arjun")
        self.assertEqual(self.store.get("netflix"), {"name": "Arjun", "place": 1})
        self.store.clear("netflix")
        self.screen.page = picker()
        q, _ = self.ask()
        q.on_answer("doosra")
        self.assertEqual(self.store.get("netflix")["name"], "Mom")

    def test_answer_saved_to_the_file(self):
        q, _ = self.ask()
        q.on_answer("the third one")
        again = P.Store(self.path)
        again.load()
        self.assertEqual(again.get("netflix"), {"name": "Dad", "place": 3})

    def test_number_past_the_end_asks_again(self):
        q, _ = self.ask()
        q2 = q.on_answer("five")
        self.assertIsInstance(q2, tools.Question)
        self.assertIn("4 profiles", q2.text)
        self.assertEqual(self.screen.clicks, [])
        self.assertIsNone(self.store.get("netflix"))
        q2.on_answer("1")
        self.assertEqual(self.store.get("netflix")["name"], "Arjun")

    def test_never_mind_and_new_command(self):
        q, calls = self.ask()
        self.assertEqual(q.on_answer("never mind"), "")
        self.assertIsNone(q.on_answer("pause the video"))
        self.assertEqual(self.screen.clicks, [])
        self.assertEqual(len(calls), 1)

    def test_kids_answer_is_refused(self):
        q, calls = self.ask()
        self.assertEqual(q.on_answer("Kids"), P.KIDS_NOTE)
        self.assertEqual(self.screen.clicks, [])
        self.assertIsNone(self.store.get("netflix"))

    def test_he_picked_it_himself_meanwhile(self):
        q, calls = self.ask()
        self.screen.page = HOME
        out = q.on_answer("Mom")
        self.assertEqual(self.screen.clicks, [])
        self.assertEqual(self.store.get("netflix"), {"name": "Mom", "place": None})
        self.assertIn("I'll use Mom", out)
        self.assertEqual(len(calls), 2)

    def test_rerun_message_and_question_keep_the_note(self):
        ask = P.PickerAsk("netflix", Win(), ["Arjun", "Mom"])
        run, _ = self.flow(ask, "Netflix didn't start.")
        out = P.wrap("netflix", run)().on_answer("1")
        self.assertEqual(out, "I'll use Arjun from now on. Say 'change my Netflix profile' "
                              "to change it. Netflix didn't start.")
        self.store.clear("netflix")
        self.screen.page = picker()
        run, _ = self.flow(ask, tools.Question("Which show?"))
        out = P.wrap("netflix", run)().on_answer("1")
        self.assertIsInstance(out, tools.Question)
        self.assertTrue(out.text.startswith("I'll use Arjun") and out.text.endswith(
            "Which show?"))


# ---- his fixed phrases -----------------------------------------------------------------------

class Phrases(Base):
    def test_phrases(self):
        cases = {
            "set my Netflix profile to Arjun": ("netflix", "set", "Arjun", None),
            "Set my Netflix profile to Arjun.": ("netflix", "set", "Arjun", None),
            "use profile 2 on Netflix": ("netflix", "set", "", 2),
            "use the second profile on Netflix": ("netflix", "set", "", 2),
            "Use Arjun's profile on Prime Video.": ("prime", "set", "Arjun", None),
            "set my Prime Video profile to Arjun": ("prime", "set", "Arjun", None),
            "make Arjun my default Hotstar profile": ("hotstar", "set", "Arjun", None),
            "netflix pe profile do use karo": ("netflix", "set", "", 2),
            "change my default Netflix profile": ("netflix", "change", "", None),
            "change my Prime Video profile": ("prime", "change", "", None),
            "forget my Hotstar profile": ("hotstar", "clear", "", None),
            "what's my Netflix profile": ("netflix", "show", "", None),
            "What is my JioHotstar profile?": ("hotstar", "show", "", None),
            "which profile do you use on Netflix": ("netflix", "show", "", None),
        }
        for said, (site, op, name, place) in cases.items():
            got = P.parse(said)
            self.assertIsNotNone(got, said)
            self.assertEqual(got[0], "stream_profile")
            self.assertEqual((got[1]["site"], got[1]["op"], got[1]["name"], got[1]["place"]),
                             (site, op, name, place), said)

    def test_not_these(self):
        for said in ("play Netflix", "open my profile", "play The Profile on Netflix",
                     "use subtitles on Netflix", "set a timer for 10 minutes",
                     "play Mockingjay Part 1 on Prime Video", "change the profile picture"):
            self.assertIsNone(P.parse(said), said)

    def test_second_hearing_disagrees(self):
        self.assertIsNone(P.match("set my Netflix profile to Arjun",
                                  "what's my Hotstar profile"))
        self.assertIsNotNone(P.match("set my Netflix profile to Arjun",
                                     "set my Netflix profile to Arjin"))

    def run_plan(self, said):
        name, args = P.parse(said)
        return P.plan(name, args).run()

    def test_set_show_clear(self):
        out = self.run_plan("set my Netflix profile to Arjun")
        self.assertIn("I'll pick Arjun", out)
        self.assertEqual(self.store.get("netflix"), {"name": "Arjun", "place": None})
        self.assertIn("Arjun", self.run_plan("what's my Netflix profile"))
        self.run_plan("use profile 3 on Prime Video")
        self.assertEqual(self.store.get("prime"), {"name": "", "place": 3})
        self.assertIn("profile 3", self.run_plan("what's my Prime Video profile"))
        self.run_plan("forget my Netflix profile")
        self.assertIsNone(self.store.get("netflix"))
        self.assertIn("No Netflix profile is saved", self.run_plan("what's my Netflix profile"))
        self.assertEqual(self.screen.clicks, [])            # never touches the screen
        self.assertEqual(self.screen.ocr_calls, 0)

    def test_kids_is_never_saved(self):
        self.assertIn("Kids", self.run_plan("set my Netflix profile to Kids"))
        self.assertIsNone(self.store.get("netflix"))

    def test_change_asks(self):
        self.store.put("netflix", "Arjun", 1)
        q = self.run_plan("change my default Netflix profile")
        self.assertIsInstance(q, tools.Question)
        self.assertIn("I use Arjun (profile 1) on Netflix now", q.text)
        self.assertIn("I'll pick profile 2", q.on_answer("number 2"))
        self.assertEqual(self.store.get("netflix"), {"name": "", "place": 2})
        q = self.run_plan("change my default Netflix profile")
        self.assertIn("I'll ask you", q.on_answer("ask me next time"))
        self.assertIsNone(self.store.get("netflix"))
        q = self.run_plan("change my Hotstar profile")
        q.on_answer("Mom")
        self.assertEqual(self.store.get("hotstar")["name"], "Mom")
        self.assertIsNone(q.on_answer("pause the video"))

    def test_off_says_so(self):
        with mock.patch.object(P, "_ON", False):
            self.assertIn("aren't set up", self.run_plan("what's my Netflix profile"))

    def test_cards_match_their_phrases(self):
        for card in P.COMMANDS:
            for said in card["say"]:
                got = P.parse(said)
                self.assertEqual(got and got[0], card["action"], said)
                for dash in (chr(0x2014), chr(0x2013)):         # no long dashes
                    self.assertNotIn(dash, said + card["does"])

    def test_wired_in(self):
        self.assertIn("profiles", extras.MODULES)
        for later in ("streaming_flow", "fastlane", "appletv"):
            self.assertLess(extras.MODULES.index("profiles"), extras.MODULES.index(later))
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.profiles"], P.ACTIONS)
        self.assertIn("stream_profile", catalog.all_actions())

    def test_store_survives_a_bad_file(self):
        self.path.write_text("{not json", encoding="utf-8")
        s = P.Store(self.path)
        s.load()
        self.assertIsNone(s.get("netflix"))

    def test_enable_uses_data_dir(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("jarvis.config.DATA_DIR", Path(d)), \
                mock.patch.object(P, "STORE", P.Store()):
            P.enable({})
            self.assertEqual(P.STORE.path, Path(d) / "profiles.json")
            self.assertTrue(P.is_on())
        P.disable()


# ---- the flows ------------------------------------------------------------------------------

WATCH = "netflix.com/watch/81234567"


class NetflixDesk:
    """Just enough of netflix_flow's Desktop for click_until_playing / _wait_playing."""

    def __init__(self, url=WATCH, gate=None):
        self.t = 0.0
        self.url_now = url
        self.playing = False
        self.gate = gate               # what profile_gate gives
        self.gate_calls = 0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def sessions(self):
        return [SimpleNamespace(playing=True, status="Playing")] if self.playing else []

    def site_sounding(self):
        return False

    def brave_sound(self):
        return 0.0

    def other_brave_playing(self):
        return False

    def front(self):
        return 77

    def is_brave(self, hwnd):
        return True

    def url(self, win):
        return self.url_now

    def title(self, hwnd):
        return "Netflix"

    def click_play(self, win):
        return P.Gate(nf.blocked_message("netflix.com/ProfilesGate"))

    def profile_gate(self, win):
        self.gate_calls += 1
        if isinstance(self.gate, P.Picked):
            self.playing = True                      # Netflix starts after the pick
        return self.gate


class NetflixFlow(unittest.TestCase):
    def test_picked_on_the_player_carries_on_there(self):
        d = NetflixDesk(gate=P.Picked("netflix", "Arjun"))
        self.assertIs(nf.click_until_playing(Win(), d), True)
        self.assertEqual(d.gate_calls, 1)

    def test_no_default_hands_back_the_question(self):
        ask = P.PickerAsk("netflix", Win(), ["Arjun"])
        d = NetflixDesk(gate=ask)
        self.assertIs(nf.click_until_playing(Win(), d), ask)

    def test_off_keeps_the_old_message(self):
        d = NetflixDesk(gate=None)
        out = nf.click_until_playing(Win(), d)
        self.assertIn("who's watching", out)

    def test_profiles_gate_address_while_waiting(self):
        ask = P.PickerAsk("netflix", Win(), [])
        d = NetflixDesk(url="netflix.com/ProfilesGate", gate=ask)
        self.assertIs(nf._wait_playing(d, 1.0, Win()), ask)
        d = NetflixDesk(url="netflix.com/YourAccount", gate=ask)
        self.assertIn("account pages", nf._wait_playing(d, 1.0, Win()))
        self.assertEqual(d.gate_calls, 0)           # not a profile page: no OCR, no click

    def test_real_desktop_marks_the_gate(self):
        d = nf.Desktop()
        lines = [{"t": "Who's watching?", "w": [["Who's", 10, 10, 50, 20]]}]
        with mock.patch.object(nf, "_page_area", return_value=(0, 0, 1000, 800)), \
                mock.patch.object(eyes, "_per_monitor_dpi"), \
                mock.patch.object(eyes, "window_rect", return_value=(0, 0, 1000, 800)), \
                mock.patch.object(nf.Desktop, "ocr", return_value=lines), \
                mock.patch.object(nf, "_click_at") as click:
            got = d.click_play(Win())
        self.assertIsInstance(got, P.Gate)
        self.assertIn("who's watching", got)
        click.assert_not_called()


class StreamDesk:
    """Just enough of streaming_flow's Desktop for click_to_play on a title's page."""

    def __init__(self, pages, gate=None, url="primevideo.com/detail/0ABCDEFGH"):
        self.t = 0.0
        self.pages = list(pages)
        self.gate = gate
        self.url_now = url
        self.playing = False
        self.clicked = []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def sessions(self, site):
        return [SimpleNamespace(playing=True, status="Playing")] if self.playing else []

    def site_sounding(self, site):
        return False

    def brave_sound(self):
        return 0.0

    def other_brave_playing(self, site):
        return False

    def front(self):
        return 77

    def is_brave(self, hwnd):
        return True

    def url(self, win):
        return self.url_now

    def title(self, hwnd):
        return "Prime Video"

    def region(self, site, win, kind):
        return (0, 0, 1600, 900)

    def ocr(self, region):
        return self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]

    def click(self, hwnd, x, y, what):
        self.clicked.append(what)
        self.playing = True
        return True

    def profile_gate(self, site, win):
        return self.gate


class StreamingFlow(unittest.TestCase):
    GATE = [ln("Who's watching?", 600, 100), ln("Arjun", 500, 400)]
    PLAY = [ln("Play", 200, 500)]

    def test_picked_then_its_play_button(self):
        d = StreamDesk([self.GATE, self.PLAY], gate=P.Picked("prime", "Arjun"))
        self.assertIs(sf.click_to_play("prime", Win(), d, "details"), True)
        self.assertEqual(len(d.clicked), 1)
        self.assertIn("Play", d.clicked[0])

    def test_no_default_hands_back_the_question(self):
        ask = P.PickerAsk("prime", Win(), ["Arjun"])
        d = StreamDesk([self.GATE], gate=ask)
        self.assertIs(sf.click_to_play("prime", Win(), d, "details"), ask)
        self.assertEqual(d.clicked, [])

    def test_off_keeps_the_old_refusal(self):
        d = StreamDesk([self.GATE], gate=None)
        out = sf.click_to_play("prime", Win(), d, "details")
        self.assertIn("who's watching", out)
        self.assertEqual(d.clicked, [])

    def test_profile_address_goes_to_the_picker(self):
        ask = P.PickerAsk("hotstar", Win(), [])
        d = StreamDesk([[]], gate=ask, url="www.hotstar.com/in/onboarding/profile")
        self.assertIs(sf._blocked("hotstar", Win(), d, d.url_now), ask)
        self.assertIn("sign in", sf._blocked("hotstar", Win(), d, "www.hotstar.com/in/login"))

    def test_plans_are_wrapped(self):
        t = SimpleNamespace(_browse=lambda u: None, cancel=None,
                            _then_full_screen=lambda run, site: run)
        ask = P.PickerAsk("prime", Win(), ["Arjun"])
        with mock.patch.object(sf, "play_title", return_value=ask):
            out = sf.build_plan(t, "prime", "play", "Reacher").run()
        self.assertIsInstance(out, tools.Question)
        self.assertIn("Which Prime Video profile?", out.text)


class EyesSaidProfile(Base):
    """The eyes' PROFILE answer comes here instead of a dead message."""

    def test_netflix_eyes_play(self):
        fake = mock.Mock()
        fake.run.return_value = eyes.Result(ok=False, said="PROFILE")
        fake.cost_usd.return_value = 0.0
        with mock.patch.object(eyes, "_eyes", fake), \
                mock.patch.object(browser, "_bring_up", return_value=True), \
                mock.patch.object(browser, "netflix_playing", return_value=False):
            got = browser.netflix_eyes_play(Win())
        self.assertIsInstance(got, P.PickerAsk)

    def netflix_open(self, said_first):
        t = tools.Tools.__new__(tools.Tools)
        t.memory = SimpleNamespace(show=lambda title: None, data={})
        t.cancel = None
        fake = mock.Mock()
        fake.cost_usd.return_value = 0.0

        def run(job, hwnd, page_ok=None):
            if said_first == "PROFILE":
                self.screen.page = picker()
            return eyes.Result(ok=False, said=said_first)
        fake.run.side_effect = run
        with mock.patch.object(eyes, "_eyes", fake), \
                mock.patch.object(tools.Tools, "_browse") as browse, \
                mock.patch.object(tools.time, "sleep"), \
                mock.patch.object(nf, "showing_search", return_value=False), \
                mock.patch.object(browser, "netflix_window", return_value=77), \
                mock.patch.object(browser, "netflix_full_screen", return_value=None), \
                mock.patch.object(browser, "netflix_playing", return_value=False):
            out = t.plan("netflix_open", {"title": "Mockingjay Part 1"}).run()
        return out, fake, browse

    def test_picker_seen_before_the_eyes_no_paid_look(self):
        out, fake, browse = self.netflix_open("DONE")      # the picker shows already
        self.assertIsInstance(out, tools.Question)
        self.assertIn("Which Netflix profile?", out.text)
        fake.run.assert_not_called()
        browse.assert_called_once()

    def test_eyes_say_profile(self):
        self.screen.page = HOME                             # no picker at the first look
        out, fake, _ = self.netflix_open("PROFILE")
        self.assertIsInstance(out, tools.Question)
        self.assertEqual(fake.run.call_count, 1)

    def test_saved_profile_picked_then_the_search_again(self):
        self.store.put("netflix", "Arjun", 1)
        out, fake, browse = self.netflix_open("NOT_FOUND")
        self.assertEqual(self.screen.clicks, [self.point_of("Arjun")])
        self.assertIn("couldn't find Mockingjay Part 1", out)
        # Picked away from the search page: the request ran again (search opened twice).
        self.assertEqual(browse.call_count, 2)


# ---- the review fixes (2026-11-22) ------------------------------------------------------

class ReviewOne(unittest.TestCase):
    """1: "one" means place 1."""

    def test_one_is_place_one(self):
        for said in ("One.", "profile one", "number one", "one", "Profile One please"):
            self.assertEqual(P.parse_choice(said, ["Arjun", "Mom"]), ("place", 1), said)
        self.assertEqual(P.parse_choice("the second one", []), ("place", 2))
        self.assertEqual(P.parse_choice("the last one", []), ("place", -1))
        for said in ("use profile one on netflix", "set my netflix profile to one",
                     "use profile number one on Netflix"):
            self.assertEqual(P.parse(said)[1]["place"], 1, said)


class ReviewNames(Base):
    """2: no guessing between alike names; a weak match never re-saves a place."""

    def test_alike_names_ask_and_click_nothing(self):
        self.screen.page = picker(names=("Neha Sharma", "Ravl Sharrna"))
        self.store.put("netflix", "Ravi Sharma", 2)
        got = P.at_picker("netflix", Win())
        self.assertIsInstance(got, P.PickerAsk)
        self.assertIn("more than one", got.note)
        self.assertEqual(self.screen.clicks, [])
        self.assertEqual(self.store.get("netflix"), {"name": "Ravi Sharma", "place": 2})

    def test_shared_surname_answer_asks_which(self):
        names = ["Neha Sharma", "Ravi Sharma"]
        self.assertEqual(P.parse_choice("Sharma", names), ("name", "Sharma"))
        self.screen.page = picker(names=tuple(names))
        got = P.choose("netflix", Win(), ("name", "Sharma"))
        self.assertIsInstance(got, P.Retry)
        self.assertIn("Neha Sharma or Ravi Sharma", got)
        self.assertEqual(self.screen.clicks, [])

    def test_weak_match_clicks_but_keeps_the_saved_place(self):
        self.screen.page = picker(names=("Mom", "Ravl Sharrna"))
        self.store.put("netflix", "Ravi Sharma", 5)
        got = P.at_picker("netflix", Win())
        self.assertIsInstance(got, P.Picked)
        self.assertEqual(self.store.get("netflix"), {"name": "Ravi Sharma", "place": 5})

    def test_short_names_need_a_close_match(self):
        self.assertIsNone(P.match_name(P.read(picker(names=("Tom", "Mom")), REGION).tiles,
                                       "to")[0])
        self.assertEqual(P.parse_choice("Mo", ["Mom"]), None)


class ReviewPlaces(Base):
    """3: places count pictures, not only the names OCR kept."""

    def test_a_name_missed_in_the_middle(self):
        look = P.read(picker(names=("Arjun", "Mom", "Dad", "Priya"), drop=(3,)), REGION)
        self.assertEqual(look.names, ["Arjun", "Mom", "Priya"])
        self.assertFalse(look.places_ok)

    def test_a_name_missed_at_the_end(self):
        for drop in ((1,), (4,)):
            look = P.read(picker(names=("Arjun", "Mom", "Dad", "Priya"), drop=drop), REGION)
            self.assertFalse(look.places_ok, drop)
        self.assertTrue(P.read(picker(), REGION).places_ok)
        self.assertTrue(P.read(picker(names=("Arjun",)), REGION).places_ok)
        self.assertFalse(P.read(picker(names=("Arjun", "Mom"), drop=(2,)), REGION).places_ok)

    def test_unreadable_names_are_missed_names(self):
        lines = picker(names=("Arjun", "Mom", "Dad", "Priya"))
        lines[3] = ln("राहुल", lines[3]["w"][0][1], 560)  # Devanagari
        look = P.read(lines, REGION)
        self.assertEqual(look.names, ["Arjun", "Mom", "Priya"])
        self.assertFalse(look.places_ok)

    def test_place_click_refused_when_counting_is_unsure(self):
        self.screen.page = picker(names=("Arjun", "Mom", "Dad", "Priya"), drop=(3,))
        self.store.put("netflix", "", 3)
        got = P.at_picker("netflix", Win())
        self.assertIsInstance(got, P.PickerAsk)
        self.assertIn("can't count", got.note)
        self.assertEqual(self.screen.clicks, [])
        retry = P.choose("netflix", Win(), ("place", 3))
        self.assertIsInstance(retry, P.Retry)
        self.assertIn("Say its name", retry)
        got = P.choose("netflix", Win(), ("name", "Priya"))      # by name still works
        self.assertEqual(got.name, "Priya")
        self.assertEqual(self.store.get("netflix"), {"name": "Priya", "place": None})

    def test_a_longer_noise_row_never_wins(self):
        noise = {"t": "Terms Privacy Cookie Help Centre",
                 "w": [["Terms", 200, 900, 70, 24], ["Privacy", 330, 900, 98, 24],
                       ["Cookie", 900, 900, 84, 24], ["Centre", 1000, 900, 84, 24],
                       ["Jobs", 1700, 900, 56, 24]]}
        look = P.read(picker(names=("Arjun", "Mom", "Dad")) + [noise], REGION)
        self.assertEqual(look.names, ["Arjun", "Mom", "Dad"])
        self.assertTrue(look.places_ok)


class ReviewWords(Base):
    """5: "to", "do it", junk who-words, "the last one"."""

    def test_to_and_tom(self):
        self.assertEqual(P.parse_choice("to", ["Tom", "Mom"]), ("place", 2))
        self.assertEqual(P.parse_choice("Tom", ["Tom", "Mom"]), ("name", "Tom"))
        self.assertEqual(P.parse_choice("too", []), ("place", 2))
        self.assertIsNone(P.parse_choice("do it", ["Tom"]))

    def test_junk_profile_words_go_to_claude(self):
        for said in ("use another profile on netflix", "use a different profile on netflix",
                     "use the right profile on netflix", "use the main profile on netflix",
                     "use my own profile on netflix", "pick your profile on netflix",
                     "set my netflix profile to me", "use the same profile on netflix"):
            self.assertIsNone(P.parse(said), said)

    def test_the_last_one(self):
        name, args = P.parse("set my netflix profile to the last one")
        self.assertEqual((args["name"], args["place"]), ("", -1))
        self.assertIn("the last profile", P.plan(name, args).run())
        self.assertEqual(self.store.get("netflix"), {"name": "", "place": -1})
        self.screen.page = picker(names=("Arjun", "Mom", "Priya"))
        got = P.at_picker("netflix", Win())
        self.assertEqual(got.name, "Priya")
        self.assertEqual(self.store.get("netflix"), {"name": "Priya", "place": -1})


class ReviewSayBlocked(Base):
    """4: after his answer, "Play Netflix" on the picker asks "Which show?" again."""

    def test_rerun_reads_the_address_again(self):
        state = {"url": "netflix.com/ProfilesGate"}
        self.screen.url_now = state["url"]
        win = Win()
        t = tools.Tools.__new__(tools.Tools)
        t.cancel = None
        t.cfg = {"general": {"video_full_screen": False}}
        with mock.patch.object(browser, "netflix_tab", return_value=(win, None)), \
                mock.patch.object(browser, "active_url", side_effect=lambda w, **k: state["url"]), \
                mock.patch("jarvis.winfocus.bring_to_front"):
            q = t._netflix_play().run()
            self.assertIsInstance(q, tools.Question)
            self.assertIn("Which Netflix profile?", q.text)
            state["url"] = "netflix.com/browse"
            self.screen.url_now = state["url"]
            out = q.on_answer("1")
        self.assertIsInstance(out, tools.Question)
        self.assertTrue(out.text.startswith("I'll use Arjun from now on."))
        self.assertTrue(out.text.endswith("Which show?"))
        self.assertNotIn("who's watching", out.text)


class ReviewInPlace(unittest.TestCase):
    """A: the picker's own address leaving to the page asked for: carry on, no second tab."""

    def test_netflix_wait_goes_on_after_the_pick(self):
        d = NetflixDesk(url="netflix.com/ProfilesGate")

        def gate(win):
            d.url_now = WATCH
            d.playing = True
            return P.Picked("netflix", "Arjun")
        d.profile_gate = gate
        self.assertIs(nf._wait_playing(d, 1.0, Win()), True)

    def test_netflix_play_id_opens_once(self):
        d = NetflixDesk(url="netflix.com/ProfilesGate")
        d.netflix_window = lambda wait_s: 77
        d.window = lambda hwnd: Win(hwnd)
        d.say = lambda *a: None
        d.warm = lambda: None
        d.pause = lambda ss: None

        def gate(win):
            d.url_now = WATCH
            d.playing = True
            return P.Picked("netflix", "Arjun")
        d.profile_gate = gate
        opened = []
        self.assertIsNone(nf.play_id("81234567", opened.append, d))
        self.assertEqual(len(opened), 1)

    def test_netflix_picked_on_its_own_address_then_the_player(self):
        d = NetflixDesk(url="netflix.com/ProfilesGate")

        def gate(win):
            d.url_now = WATCH
            d.playing = True
            return P.Picked("netflix", "Arjun")
        d.profile_gate = gate
        self.assertIs(nf.click_until_playing(Win(), d), True)

    def test_streaming_saved_title_carries_on(self):
        detail = "https://www.primevideo.com/detail/0ABCDEFGHI"
        d = StreamDesk([[]], url="primevideo.com/profiles")
        d.say = lambda *a: None
        d.warm = lambda: None
        d.site_window = lambda site, wait: 77
        d.window = lambda hwnd: Win(hwnd)
        d.pause = lambda ss: None

        def gate(site, win):
            d.url_now = detail + "?autoplay=1"
            d.playing = True
            return P.Picked("prime", "Arjun")
        d.profile_gate = gate
        links = SimpleNamespace(get=lambda site, title: detail, put=lambda *a: None)
        opened = []
        out = sf.play_title("prime", "Reacher", opened.append, d, links=links)
        self.assertIsNone(out)
        self.assertEqual(len(opened), 1)

    def test_streaming_wait_goes_on_after_the_pick(self):
        d = StreamDesk([[]], url="primevideo.com/profiles")

        def gate(site, win):
            d.url_now = "https://www.primevideo.com/detail/0ABCDEFGHI?autoplay=1"
            d.playing = True
            return P.Picked("prime", "Arjun")
        d.profile_gate = gate
        self.assertIs(sf._wait_playing("prime", d, 1.0, Win()), True)

    def test_picked_somewhere_else_still_runs_again(self):
        d = NetflixDesk(url="netflix.com/ProfilesGate")

        def gate(win):
            d.url_now = "netflix.com/browse"
            return P.Picked("netflix", "Arjun")
        d.profile_gate = gate
        self.assertIsInstance(nf._wait_playing(d, 1.0, Win()), P.Picked)


class ReviewLate(Base):
    """B: click_paused keeps the question; a late picker is still caught before the eyes."""

    def test_click_paused_hands_on_the_question(self):
        ask = P.PickerAsk("netflix", Win(), ["Arjun"])
        self.assertIs(nf.click_paused(Win(), NetflixDesk(gate=ask)), ask)
        self.assertIs(nf.click_paused(Win(), NetflixDesk(gate=None)), False)

    def find_and_play(self):
        t = tools.Tools.__new__(tools.Tools)
        t.memory = SimpleNamespace(show=lambda title: None, data={})
        t.cancel = None
        fake = mock.Mock()
        fake.cost_usd.return_value = 0.0
        fake.run.return_value = eyes.Result(ok=False, said="NOT_FOUND")
        with mock.patch.object(eyes, "_eyes", fake), \
                mock.patch.object(tools.Tools, "_browse"), \
                mock.patch.object(tools.time, "sleep"), \
                mock.patch.object(nf, "showing_search", return_value=False), \
                mock.patch.object(browser, "netflix_window", return_value=77), \
                mock.patch.object(browser, "netflix_full_screen", return_value=None), \
                mock.patch.object(browser, "netflix_playing", return_value=False):
            out = t.plan("netflix_open", {"title": "Dark"}).run()
        return out, fake

    def test_a_late_picker_is_caught_before_the_paid_look(self):
        screen = self.screen
        screen.page = []
        real_ocr = screen.ocr

        def ocr(region):
            if screen.ocr_calls >= 2:
                screen.page = picker()
            return real_ocr(region)
        screen.ocr = ocr
        out, fake = self.find_and_play()
        self.assertIsInstance(out, tools.Question)
        fake.run.assert_not_called()

    def test_a_loaded_search_page_isnt_waited_on(self):
        self.screen.page = [ln("Home TV Shows Movies My List", 100, 20)]
        out, fake = self.find_and_play()
        self.assertEqual(self.screen.ocr_calls, 1)
        self.assertEqual(fake.run.call_count, 1)
        self.assertIn("couldn't find Dark", out)


# ---- 2026-11-27: every Netflix path picks his saved profile -----------------------------------

class AddProfileTile(Base):
    """"Add Profile" is a picture place too: without it counted, a row of 4 names next to
    it was never "centred", so his saved place 3 was never clicked."""

    NAMES = ("ps1", "Mom", "ps3", "Dad", "Add Profile")

    def test_places_count_with_add_profile(self):
        look = P.read(picker(names=self.NAMES), REGION)
        self.assertEqual(look.names, ["ps1", "Mom", "ps3", "Dad"])
        self.assertTrue(look.places_ok)

    def test_saved_place_three_is_clicked(self):
        self.store.put("netflix", "", 3)
        self.screen.page = picker(names=self.NAMES)
        got = P.at_picker("netflix", Win())
        self.assertIsInstance(got, P.Picked)
        tiles = P.read(picker(names=self.NAMES), REGION).tiles
        self.assertEqual(self.screen.clicks, [tiles[2].point])

    def test_a_missed_name_still_cant_be_counted(self):
        look = P.read(picker(names=self.NAMES, drop=(2,)), REGION)
        self.assertFalse(look.places_ok)


class Handle(Base):
    """profiles.handle: the free look first, the eyes only for a saved profile."""

    def setUp(self):
        super().setUp()
        self.run = mock.patch.object(P, "_eyes_run",
                                     return_value=eyes.Result(ok=True, said="DONE"))
        self.eyes_run = self.run.start()
        self.addCleanup(self.run.stop)
        e = mock.patch.object(eyes, "_eyes", object())        # the eyes are "ready"
        e.start()
        self.addCleanup(e.stop)
        self.screen.page = []                                 # OCR reads nothing

    def test_seen_picker_ocr_missed_the_eyes_click_the_saved_one(self):
        self.store.put("netflix", "", 3)
        got = P.handle("netflix", Win(), seen=True, wait_s=0.0)
        self.assertIsInstance(got, P.Picked)
        job = self.eyes_run.call_args.args[0]
        self.assertIn("profile number 3", job)
        self.assertIn("LOCKED", job)

    def test_nothing_saved_asks_and_never_pays(self):
        got = P.handle("netflix", Win(), seen=True, wait_s=0.0)
        self.assertIsInstance(got, P.PickerAsk)
        self.eyes_run.assert_not_called()

    def test_not_seen_and_nothing_read_is_no_picker(self):
        self.store.put("netflix", "", 3)
        self.assertIsNone(P.handle("netflix", Win(), wait_s=0.0))
        self.eyes_run.assert_not_called()

    def test_ocr_saw_it_but_cant_count_the_eyes_do(self):
        self.store.put("netflix", "", 3)
        self.screen.page = picker(drop=(2,))
        self.assertIsInstance(P.handle("netflix", Win(), wait_s=0.0), P.Picked)
        self.eyes_run.assert_called_once()
        self.assertEqual(self.screen.clicks, [])               # OCR never guessed

    def test_ocr_clicks_it_itself_no_eyes(self):
        self.store.put("netflix", "", 2)
        self.screen.page = picker()
        self.assertIsInstance(P.handle("netflix", Win(), wait_s=0.0), P.Picked)
        self.eyes_run.assert_not_called()
        self.assertEqual(len(self.screen.clicks), 1)

    def test_alike_names_are_asked_never_the_eyes(self):
        self.store.put("netflix", "Arjun", None)
        self.screen.page = picker(names=("Arjun", "Arjun S", "Mom"))
        got = P.handle("netflix", Win(), wait_s=0.0)
        self.assertIsInstance(got, P.PickerAsk)
        self.eyes_run.assert_not_called()

    def test_settings_addresses_never_get_the_eyes(self):
        self.store.put("netflix", "", 3)
        for url in ("netflix.com/ManageProfiles", "netflix.com/profiles/lock/x"):
            self.assertIsNone(P.handle("netflix", Win(), seen=True, wait_s=0.0, url=url))
        self.eyes_run.assert_not_called()

    def test_eyes_not_ready_or_off(self):
        self.store.put("netflix", "", 3)
        with mock.patch.object(eyes, "_eyes", None):
            self.assertIsNone(P.handle("netflix", Win(), seen=True, wait_s=0.0))
        with mock.patch.object(P, "_ON", False):
            self.assertIsNone(P.handle("netflix", Win(), seen=True, wait_s=0.0))
        self.eyes_run.assert_not_called()

    def test_a_lock_the_eyes_saw(self):
        self.store.put("netflix", "", 3)
        self.eyes_run.return_value = eyes.Result(ok=False, said="LOCKED")
        self.assertEqual(P.handle("netflix", Win(), seen=True, wait_s=0.0), P.LOCK_NOTE)


class LookHarder(Base):
    """A page OCR read nothing on: one more look 0.5 s later, then the extra reads."""

    def test_one_more_look_after_half_a_second(self):
        screen = self.screen
        screen.page = []
        real = screen.ocr

        def ocr(region):
            if screen.ocr_calls >= 1:
                screen.page = picker()
            return real(region)
        screen.ocr = ocr
        self.assertIsInstance(P.at_picker("netflix", Win(), wait_s=0.0), P.PickerAsk)
        self.assertEqual(screen.ocr_calls, 2)
        self.assertAlmostEqual(screen.t, P.RETRY_S)

    def test_some_text_needs_no_second_look(self):
        self.screen.page = [ln("Brooklyn Nine-Nine", 100, 100)]
        self.assertIsNone(P.at_picker("netflix", Win(), wait_s=0.0))
        self.assertEqual(self.screen.ocr_calls, 1)

    def test_the_extra_reads_find_the_picker(self):
        self.screen.page = []
        self.screen.ocr_more = mock.Mock(return_value=[[], picker()])
        self.screen.last_stats = "1920x877 mean 20 sd 0"
        got = P.at_picker("netflix", Win(), wait_s=0.0)
        self.assertIsInstance(got, P.PickerAsk)
        self.assertEqual(got.names, ["Arjun", "Mom", "Dad", "Kids"])
        self.assertIn("mean 20", P.LAST_READ)

    def test_a_loaded_page_gets_no_extra_reads(self):
        self.screen.page = [ln("Home TV Shows Movies My List", 100, 20)]
        self.screen.ocr_more = mock.Mock(return_value=[])
        self.assertIsNone(P.at_picker("netflix", Win(), wait_s=0.0))
        self.screen.ocr_more.assert_not_called()


class Pictures(unittest.TestCase):
    """The extra reads' pictures, from made-up arrays only."""

    def dark_page(self):
        import numpy as np
        g = np.full((100, 200), 20, np.uint8)
        g[40:50, 50:150] = 60                     # dim text on Netflix's dark grey
        return g

    def test_stretch_turns_dark_pages_into_dark_text_on_light(self):
        out = P.stretch(self.dark_page())
        self.assertGreater(int(out[0, 0]), 200)
        self.assertLess(int(out[45, 100]), 60)

    def test_half_and_rescale(self):
        small = P.half(self.dark_page())
        self.assertEqual(small.shape, (50, 100))
        lines = [{"t": "Who's watching?", "w": [["Who's", 10, 20, 30, 8]]}]
        self.assertEqual(P.rescale(lines, 0.5)[0]["w"], [["Who's", 20, 40, 60, 16]])
        self.assertEqual(P.rescale(lines, 1.0), lines)

    def test_blank(self):
        import numpy as np
        self.assertTrue(P.is_blank(np.zeros((10, 10), np.uint8)))
        self.assertFalse(P.is_blank(self.dark_page()))

    def test_screen_extra_reads(self):
        import numpy as np
        from jarvis import netflix_flow as nf
        seen = []

        def recognize(img):
            seen.append(img.shape)
            return [{"t": "Who's watching?", "w": [["Who's", 10, 20, 30, 8]]}]
        with mock.patch.object(nf.DESKTOP, "gray", return_value=self.dark_page()), \
                mock.patch.object(nf.DESKTOP, "recognize", side_effect=recognize), \
                mock.patch.object(eyes, "capture_window") as cw:
            out = P.Screen().ocr_more((0, 0, 200, 100), Win())
        self.assertEqual(seen, [(100, 200), (50, 100)])          # stretched, half size
        self.assertEqual(out[1][0]["w"][0], ["Who's", 20, 40, 60, 16])
        cw.assert_not_called()
        blank = np.full((100, 200), 7, np.uint8)
        drawn = np.zeros((100, 200, 3), np.uint8)
        drawn[40:50, 50:150] = 255
        seen.clear()
        with mock.patch.object(nf.DESKTOP, "gray", return_value=blank), \
                mock.patch.object(nf.DESKTOP, "recognize", side_effect=recognize), \
                mock.patch.object(eyes, "capture_window", return_value=drawn) as cw:
            out = P.Screen().ocr_more((0, 0, 200, 100), Win())
        cw.assert_called_once_with(77, (0, 0, 200, 100))
        self.assertEqual(len(seen), 3)                          # the window's drawing + 2


class NetflixEyesPlayPicks(Base):
    """2026-11-26 23:58: "Play Netflix": the picker showed, the eyes said PROFILE and the
    box said "Pick your profile". Now his saved profile is picked."""

    def play(self, url, eyes_said="PROFILE"):
        fake = mock.Mock()
        fake.run.return_value = eyes.Result(ok=False, said=eyes_said)
        fake.cost_usd.return_value = 0.0
        with mock.patch.object(eyes, "_eyes", fake), \
                mock.patch.object(P, "_eyes_run",
                                  return_value=eyes.Result(ok=True, said="DONE")) as pick, \
                mock.patch.object(browser, "_bring_up", return_value=True), \
                mock.patch.object(browser, "active_url", return_value=url), \
                mock.patch.object(browser, "netflix_playing", return_value=False):
            out = browser.netflix_eyes_play(Win())
        return out, fake, pick

    def test_ocr_missed_it_the_eyes_pick_his_saved_one(self):
        self.store.put("netflix", "", 3)
        self.screen.page = []
        out, fake, pick = self.play("netflix.com/watch/80057281")
        self.assertIsInstance(out, P.Picked)                    # the request runs again
        fake.run.assert_called_once()
        pick.assert_called_once()

    def test_ocr_sees_it_free_no_eyes(self):
        self.store.put("netflix", "", 3)
        self.screen.page = picker()
        out, fake, pick = self.play("netflix.com/search?q=Brooklyn")
        self.assertIsInstance(out, P.Picked)
        fake.run.assert_not_called()
        pick.assert_not_called()
        self.assertEqual(self.screen.clicks, [self.point_of("Dad")])

    def test_a_search_page_asks_which_show_no_eyes(self):
        self.screen.page = [ln("Home TV Shows Movies My List", 100, 20)]
        out, fake, _ = self.play("netflix.com/search?q=Brooklyn")
        self.assertIsInstance(out, tools.Question)
        self.assertEqual(out.text, "Which show?")
        fake.run.assert_not_called()

    def test_media_play_runs_again_after_the_pick(self):
        # tools' media plan wraps play_session: Picked -> the request again (once here).
        self.store.put("netflix", "", 3)
        outs = iter([P.Picked("netflix", "profile 3"), None])
        run = P.wrap("netflix", lambda: next(outs))
        self.assertIsNone(run())


if __name__ == "__main__":
    unittest.main()
