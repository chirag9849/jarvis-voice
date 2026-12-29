"""Messages to AI chats, long jobs and time in scripts/control_talk_check.py and tests/fake_world.py, and the
sets of scenes that use them (23 Dec 2026). The set "n" is unseen: nothing here prints its words. No key, no
network, no real window."""
import json
import unittest
from pathlib import Path

SETS = [f for k in "arn" if (f := Path(__file__).with_name(f"control_talk_scenes_sky_{k}.json")).exists()]


def load(f):
    return json.loads(f.read_text(encoding="utf-8"))


class TheSets(unittest.TestCase):
    def test_all_have_every_kind_and_two_have_the_same_mix(self):
        for f in SETS:
            d = load(f)
            self.assertLessEqual(len(d["scenes"]), 20)
            kinds = {k for s in d["scenes"] for k in s["kind"].split(":")[0].removeprefix("sky ").split(" in ")[0].split("+")}
            self.assertEqual(kinds, set("abcdefghijklmnopqrs"), f.name)
            self.assertEqual(len({s["id"] for s in d["scenes"]}), len(d["scenes"]))
        two = [f for f in SETS if not f.stem.endswith("_n")]
        if len(two) == 2:
            a, r = map(load, two)
            self.assertEqual(sorted(s["kind"].split(":")[0] for s in a["scenes"]), sorted(s["kind"].split(":")[0] for s in r["scenes"]))

if __name__ == "__main__":
    unittest.main()
