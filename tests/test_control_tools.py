"""Control mode, the gate's table (control_gate.TOOLS): every tool and feature action it can start stands there with
its effect, and "click that" goes at once only where the button's words prove what it does. Nothing real is touched."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tests  # noqa: E402,F401
import types  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402
from test_control_attack2 import LOOK, Attack  # noqa: E402
from test_control_hands import B, Ctl, goes  # noqa: E402
from jarvis import (appletv, control, control_brain as cb, control_gate as gate, control_hands, control_risky,  # noqa: E402
                    control_see, control_talk as ct, control_world, extras, tools)
from jarvis.control_kinds import Risk  # noqa: E402
from jarvis.control_parts import Said  # noqa: E402

EFFECTS = {gate.HARMLESS, gate.UNDOABLE, gate.RISKY, gate.PER_STEP}
SRC = Path(cb.__file__).parent


class Nothing:
    def __getattr__(self, name):
        return None


def real_tools() -> dict:
    """name -> its spec: the parts' own lists and all of tools.py."""
    out = {s["name"]: s for s in [*cb.CORE, *control_world.SPECS, *control_see.SPECS]}
    out.update({s["name"]: s for s in control_hands.Hands.specs(Nothing())})
    out.update({s["name"]: s for s in control_risky.Risky(Nothing(), None).specs()})
    out.update({ct.SavedPassword.NAME: {}, "feature": {}})
    for s in tools.SPECS:
        out.setdefault(s["name"], s)
    return out


class TheTable(unittest.TestCase):
    def test_every_tool_is_in_it(self):
        self.assertGreater(len(real_tools()), 70)
        self.assertEqual([n for n in real_tools() if n not in gate.TOOLS], [])

    def test_every_action_of_a_tool_is_in_it(self):
        for name, spec in real_tools().items():
            got = gate.TOOLS[name]
            if isinstance(got, tuple) and "parameters" in spec:
                key, by = got
                with self.subTest(name):
                    self.assertEqual([v for v in spec["parameters"][key]["enum"] if v not in by], [])
        self.assertEqual([a for a in control.ACTION_NAMES if a not in gate.TOOLS["app_control"][1]], [])
        self.assertEqual([a for a in appletv.OPS if a not in gate.TOOLS["appletv"][1]], [])

    def test_every_feature_is_in_it(self):
        self.assertGreater(len(extras.actions()), 35)
        self.assertEqual([a for a in extras.actions() if a not in gate.TOOLS], [])

    def test_every_action_of_a_feature_is_in_it(self):
        for name, module, key in (("routine", "routines", "op"), ("later", "mediaextra", "do"), ("labels", "labels", "op"),
                                  ("stream_profile", "profiles", "op")):
            said = set(re.findall(rf'"{key}": "(\w+)"|\b{key} == "(\w+)"', (SRC / f"{module}.py").read_text("utf-8")))
            with self.subTest(name):
                values = {a or b for a, b in said}
                self.assertTrue(values)
                self.assertEqual(values - set(gate.TOOLS[name][1]) - {"on", "off"}, set())       # those two: away

        from jarvis import telegram_link
        self.assertEqual(set(telegram_link.OPS) - set(gate.TOOLS["telegram"][1]), set())

    def test_every_effect_is_a_known_one_and_every_other_tool_exists(self):
        for name, got in gate.TOOLS.items():
            for e in got[1].values() if isinstance(got, tuple) else [got]:
                with self.subTest(name):
                    self.assertTrue(e in EFFECTS or isinstance(e, gate.Use) and e.tool in control_hands_names() | {"close"})

    def test_what_is_missing_asks(self):
        for name, args in (("frobnicate", {}), ("telegram", {"op": "forward"}), ("browser", {"op": "submit"}), ("routine", {})):
            with self.subTest(name):
                self.assertIsInstance(gate.tool(name, args), Risk)


def control_hands_names() -> set:
    return {s["name"] for s in control_hands.Hands.specs(Nothing())}


class WhereAFeatureStarts(unittest.TestCase):
    def old(self, hit):
        self.ran = []
        app = types.SimpleNamespace(tools=types.SimpleNamespace(), _extras_on=lambda: True, _take_agent_report=lambda e: None,
                                    _screen_failed=lambda e: False, _control_gives=lambda *a: False,
                                    _plan_for=lambda n, a: tools.Plan(f"Label of {n}", lambda: "ok"),
                                    _run_plan=lambda plan, words, hide=True: self.ran.append(plan.label) or "ok")
        with mock.patch.object(ct.Old, "__init__", lambda s, a: s.__dict__.update(app=a, entry={}, meta={}, world=None)), \
                mock.patch.object(extras, "match", return_value=hit):
            old = ct.Old(app)
            return old.run("feature", {"command": "do the thing"}, Said("do the thing"), None)

    def test_it_waits(self):
        for hit in (("telegram", {"op": "pair"}), ("later", {"do": "clear"}), ("routine", {"op": "answer", "yes": True}),
                    ("brand_new", {})):
            with self.subTest(hit):
                done = self.old(hit)
                self.assertEqual((done.ok, done.ask, self.ran), (False, f"Label of {hit[0]}", []))
                self.assertTrue(done.go().ok)
                self.assertEqual(self.ran, [f"Label of {hit[0]}"])

    def test_the_weighed_tool_does_it(self):
        for hit, name in ((("press_key", {"key": "enter"}), "press_keys"), (("type_text", {"text": "x"}), "type_text"),
                          (("labels", {"op": "click", "n": 4}), "click")):
            with self.subTest(hit):
                done = self.old(hit)
                self.assertEqual((done.ok, done.ask, self.ran), (False, "", []))
                self.assertIn(f"the tool {name} ", done.text)

    def test_the_rest_runs(self):
        for hit in (("brief", {}), ("brightness", {"level": 40}), ("labels", {"op": "show"}), ("telegram", {"op": "status"})):
            with self.subTest(hit):
                self.assertTrue(self.old(hit).ok)


PAGES = {"n": "https://www.thehindu.com/news/1", "y": "https://www.youtube.com/watch?v=1",
         "a": "https://www.amazon.in/dp/1", "s": "https://open.spotify.com/album/1", "f": "https://www.netflix.com/watch/1",
         "m": "https://www.makemytrip.com/flight", "g": "https://mail.google.com/mail/u/0",
         "d": "https://drive.google.com/drive"}
AT_ONCE = """n Read more|a Show all reviews|s Add to playlist|y Watch later|f Next episode|y Show transcript|y Skip ad
n Accept all cookies|n Not now|a See all photos|a Size chart|a Add to wishlist|m Sort by price|m Clear all filters
m View flight details|f Skip intro|f Audio and subtitles|s Play next|s Add to queue|s Enable shuffle|n Load more comments
n Back to top|n Dark mode|n Close menu|a Seller information|a Blue, size 9|y Playback speed|y Theater mode|d List view
d View details|g Show trimmed content|g Older messages|m Next month|n No thanks|n Table of contents|n Copy link
f Watch trailer|m More filters|y Show less"""
WAITS = """a Blue runner|n Show password|a Add to order|d Rohan Shah|d View and share|g Get started|n Final call
n Continue anyway|a Buy again|n One more round|d Open to everyone|n Clear history|n Delete history|n Reset preview
g Accept invitation|n Load balance|a Watch live auction and bid|n Start free trial|a Save card details|n Send preview"""


class ClickThat(Attack):
    def press(self, line):
        page, _, name = line.partition(" ")
        return name, self.order("click that", LOOK, [("click", {"id": "e1"})], allowed=False, ctls={
            "e1": Ctl(B, name, ["press"], goes("Next"))}, page=("brave.exe", "Page - Brave", PAGES[page]))

    def test_what_its_words_prove_goes_at_once(self):
        for line in re.split(r"[|\n]", AT_ONCE):
            with self.subTest(line):
                self.assertEqual(self.press(line)[1][1].kind, "done")

    def test_anything_else_asks_once_by_its_name(self):
        for line in re.split(r"[|\n]", WAITS):
            with self.subTest(line):
                name, (did, out) = self.press(line)
                self.assertEqual((did, out.kind), ([], "confirm"))
                self.assertIn(name, out.text)


if __name__ == "__main__":
    unittest.main()
