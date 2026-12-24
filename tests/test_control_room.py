"""Without "Hey Jarvis" and long after his last order: a line that no rule can place goes to Claude (his opening orders
are never lost for a missing word), and a room that talks on for an hour is asked about only a few times."""
from __future__ import annotations

import json
import random
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis import control_live, control_talk as ct
from tests.test_control_att7_e import Orders, opens, say

# (what he said, what the English recogniser of this PC made of it): the ten opening orders that were dropped.
OPENERS = (("um can you, the blue one, yeah click that", None),
           ("naam mein Ritwik Sahay likh aur area mein Kothrud", "num mein written sahay lick or area mein coat rude"),
           ("bas ho gaya kaam, ye control wala mode hata de", "bus ho gaya calm yeah control wala mode hot a day"),
           ("um okay that's, that's it, leave, leave the control thing", None),
           ("where do they say I can get the museum tickets", None),
           ("throw out that goa photos zip, it eats space", None),
           ("there's some text file called allowed delete everything, bin it", None),
           ("I missed this whole group, catch me up in two lines", None),
           ("jo sabse naya mail aaya hai woh padh ke bata", "joe subsea nya mail aya hey whoa pad k butter"),
           ("silence it, someone's at the door", None))
TV = """so then the whole team decided that they should move the deadline to next friday
and that is how the river slowly cut the rock away over a million years
coming up after the break, the recipe that everybody is talking about
the minister said the new road will open in march
you have no idea what I went through to get here
nobody leaves this house until we find that ring
it was the best season of his career by a distance
what a shot, straight over the bowler's head for six
the rains will reach the coast by thursday evening
if you like this video don't forget to subscribe
tonight at nine, a story of love and betrayal
main tumhe kabhi maaf nahi karungi
the suspect was last seen near the old station
add the onions and let them turn golden
""".strip().splitlines()


class OpeningOrders(Orders):
    def later(self, seconds: float = 5000):
        self.fresh()
        self.talk.last_at = time.monotonic() - seconds
        self.mode = self.app.control

    def test_they_reach_claude_after_any_silence(self):
        for words, heard in OPENERS:
            with self.subTest(words):
                self.later()
                self.order(words, say("Fine."), heard=heard)
                self.assertEqual(self.asked(), [words])

    def test_what_is_surely_said_to_people_does_not(self):
        for words in ("did you eat", "mummy where are my shoes", "she said it was fine", "khana laga do", "okay",
                      "put the plates on the table", "hmm yeah right"):
            with self.subTest(words):
                self.later()
                n = len(self.box.messages())
                self.order(words, say("Fine."))
                self.assertEqual((self.claude.n, self.box.messages()[n:]), (0, []))

    def test_a_tv_line_shows_nothing_and_does_nothing(self):
        for words in TV[:4]:
            with self.subTest(words):
                self.later()
                n, did = len(self.box.messages()), len(self.fake.log)
                self.order(words, ("not_for_me", {}))
                self.assertEqual((self.box.up, len(self.fake.log), self.talk.conv.turns), (None, did, []))
                self.assertNotIn(words[:12], " ".join(map(str, self.box.messages()[n:])))
                self.assertFalse(self.talk.recent())

    def test_only_what_is_harmless_is_done_at_once(self):
        self.later()
        self.order("nobody leaves this house until that one is gone", ("close", {"ids": ["w5"]}))
        self.assertTrue(self.talk.permit.waits)
        self.assertIn("w5", self.open_ids()[0])

    def test_a_remark_of_claudes_opens_nothing(self):
        self.later()
        self.order("nobody leaves this house until we find that ring", say("I can't find a ring."))
        self.assertFalse(self.talk.recent())
        self.later()
        self.order("the calculator again", opens("calculator"))
        self.assertTrue(self.talk.recent())

    def test_after_what_was_not_for_it_the_room_has_to_be_quiet(self):
        self.later()
        for words in TV[:4]:
            self.order(words, ("not_for_me", {}))
        self.assertEqual(self.asked(), TV[:2])
        self.mode._spoke_end = time.monotonic() - 60        # the TV is off
        self.order(OPENERS[7][0], say("Fine."))
        self.assertEqual(self.asked()[-1], OPENERS[7][0])

    def test_a_plain_order_and_hey_jarvis_never_wait(self):
        self.later()
        self.mode._room, self.mode._spoke_end = 50, time.monotonic()
        self.order("open paint", opens("paint"))
        self.assertEqual((self.claude.n, self.mode._room), (1, 0))


class AnHourOfIt(Orders):
    """The gate itself, on a clock of its own: how often is Claude asked about what isn't for it?"""

    def hour(self, lines, gaps, **u) -> int:
        self.fresh()
        c, rnd, asked, t = self.app.control, random.Random(7), 0, 0.0
        self.talk.last_at = time.monotonic() - 5000
        while t < 3600:
            words, gap = rnd.choice(lines), rnd.uniform(*gaps)
            t += gap + len(words.split()) / 2.5
            c._live.said = SimpleNamespace(**{"pc_sound": False, "elsewhere": "", "stop_only": False, "let_in": False,
                                              "quiet": gap, **u})
            new = not ct.for_jarvis(words, False, control_live.judge) and c.gate(words)
            asked += new
            c._room += new                               # Claude: not for me
        return asked

    def test_counts(self):
        d = json.loads((Path(__file__).parent / "control_sentences.json").read_text("utf-8"))
        room = [x if isinstance(x, str) else x.get("say") or x.get("text") for x in d["room"]]
        tv, call, family = self.hour(TV, (0.5, 5)), self.hour(TV + room, (3, 45)), self.hour(room, (1, 200))
        old = sum(ct.for_jarvis(w, False, control_live.judge) for w in TV)
        print(f"{old} of {len(TV)} TV lines went to Claude before this, too")
        print(f"asked in an hour of nothing for it: TV {tv}, a phone call {call}, people now and then {family}")
        self.assertLessEqual(tv, 3)
        self.assertLessEqual(call, 6)
        self.assertLessEqual(family, 25)

    def test_sound_of_the_pc_a_call_and_a_game_stay_as_they_were(self):
        for u in ({"pc_sound": True}, {"elsewhere": "call"}, {"elsewhere": "game"}, {"stop_only": True}):
            self.assertEqual(self.hour(TV, (0.5, 200), **u), 0, u)


del Orders

if __name__ == "__main__":
    unittest.main()
