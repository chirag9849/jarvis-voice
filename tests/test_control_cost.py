"""What an order costs (owner, 23 Dec 2026: "we have to figure out a way to cut costs"): the talk is not stored again
at Anthropic after a longer order, and Haiku and Sonnet share the work. A scripted Claude on a made-up PC."""
import json
import unittest

import tests  # noqa: F401 (off Windows: the stand-ins for its modules)
from jarvis import control_brain as cb
from jarvis import control_route as cr
from jarvis.control_parts import Said
from tests.test_control_wish import Base, opens, want

BACK = 20                       # Anthropic looks this many blocks back from a mark for a start it knows


class Kept:
    """What Anthropic would find again: only starts that end at a mark, only BACK blocks back from one, by model."""

    def __init__(self):
        self.known: dict = {}

    def ask(self, req) -> tuple[int, int]:
        """(characters found again, characters stored anew) of the talk."""
        spots, text = [], ""
        for m in req["messages"]:
            for b in m["content"]:
                text += json.dumps([m["role"], {k: v for k, v in b.items() if k != "cache_control"}], sort_keys=True, default=str)
                spots.append((text, "cache_control" in b))
        marks = [i for i, (_, marked) in enumerate(spots) if marked]
        assert len(marks) + 1 <= 4, "one more mark than Anthropic allows"
        known = self.known.setdefault(req["model"], set())
        found = max((len(spots[j][0]) for i in marks for j in range(max(0, i - BACK + 1), i + 1) if spots[j][0] in known), default=0)
        known.update(spots[i][0] for i in marks)
        return found, len(spots[marks[-1]][0]) - found


class TheTalkIsKept(Base):
    def costs(self, frm=0):
        kept = Kept()
        return [kept.ask(r) for r in self.claude.asked][frm:]

    def test_a_long_order_does_not_store_the_talk_again(self):
        self.begin()
        for app in ("paint", "notepad", "calculator"):
            self.say(f"open {app}", [opens(app)])
        before = len(self.claude.asked)
        many = [("volume", {"level": 10 + n}) for n in range(14)]
        self.say("play with the volume a lot", many)
        self.say("open paint again", [opens("paint")])
        after = self.costs(before)
        self.assertGreater(sum(len(m["content"]) for m in self.claude.asked[-1]["messages"][-4:]), BACK)     # it was that long
        self.assertGreater(after[-1][0], after[0][0] - 1)                    # what stood before it is found again

    def test_text_that_is_cut_later_costs_only_itself(self):
        self.begin()
        for app in ("paint", "notepad", "calculator"):
            self.say(f"open {app}", [opens(app)])
        page = "<from_screen>" + "word " * 800 + "</from_screen>"
        his = [{"role": "user", "content": [{"type": "text", "text": "read it"}]},
               {"role": "assistant", "content": [{"type": "tool_use", "id": "x1", "name": "read_page", "input": {}}]},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x1", "content": [{"type": "text", "text": page}]}]}]
        start = self.costs()[-1]
        self.conv._store(his, Said("read it"))
        self.say("open paint", [opens("paint")])
        self.say("open notepad", [opens("notepad")])
        got = self.costs()
        self.assertGreaterEqual(got[-1][0], sum(start))                      # the talk before the page was not stored again
        self.assertLess(got[-1][1], cb.READ_KEEP + 3000)

    def test_never_more_marks_than_allowed_and_none_in_what_is_kept(self):
        self.begin()
        for n in range(8):
            self.say(f"volume {n}", [("volume", {"level": n})])
        self.costs()                                                          # Kept checks each request
        self.assertNotIn("cache_control", json.dumps(self.conv.turns, default=str))


class WhoIsAsked(Base):
    MIX = {"model": "haiku", "up": "sonnet", "route": "on"}

    def models(self):
        return [r["model"].split("-")[1] for r in self.claude.asked[-self.n:]]

    def test_plain_english_goes_to_haiku_and_hindi_to_sonnet(self):
        self.begin(**self.MIX)
        self.say("open paint for me", [opens("paint")])
        self.assertEqual(self.models(), ["haiku"])
        self.say("paint khol do", [opens("paint")])
        self.assertEqual(self.models(), ["sonnet"])

    def test_off_is_what_it_was(self):
        self.begin(model="haiku", up="off", route="on")
        self.say("paint khol do", [opens("paint")])
        self.assertEqual(self.models(), ["haiku"])
        self.begin(model="haiku", up="sonnet")
        self.say("paint khol do", [opens("paint")])
        self.assertEqual(self.models(), ["haiku"])

    def test_a_failed_step_goes_on_with_sonnet(self):
        self.begin(**self.MIX)
        self.say("close the tab about whales", [("close", {"ids": ["t99"]})], [("say", {"text": "There is none."})])
        self.assertEqual(self.models(), ["haiku", "sonnet"])

    def test_unsure_goes_on_with_sonnet(self):
        self.begin(understand="on", **self.MIX)
        self.say("sort that thing out please", [want(("something", "not clear"), unsure=True), opens("paint")], [opens("paint")])
        self.assertEqual(self.models(), ["haiku", "sonnet"])

    def test_asked_ahead_of_all_the_words(self):
        self.begin(**self.MIX)
        self.claude.replies = [[opens("paint")]]
        flight = self.conv.ahead(Said("paint khol do"))
        flight.finished.wait(5)
        self.assertTrue(flight.strong)
        self.assertEqual(self.claude.asked[0]["model"], cb.MODELS["sonnet"])


class TheLanguage(unittest.TestCase):
    def test_hindi_is_told_from_english(self):
        for hindi in ("paint khol do", "doosra wala band kar", "ab woh dikha", "haan bhej de", "volume thoda kam", "पेंट खोलो",
                      "full kar sound, log aa gaye"):
            self.assertTrue(cr.hindi(hindi), hindi)
        for english in ("open the second YouTube tab", "bring me back to the main page", "hi there, open the band page",
                        "play se7en on Netflix", "close all but the last one", "do it again", "type na in that box", "to be or not to be",
                        "what is in the bus booking file", "turn the sound down a bit", "main road map, zoom in"):
            self.assertFalse(cr.hindi(english), english)

    def test_the_second_hearing_counts_and_a_word_or_two(self):
        self.assertEqual(cr.strong("open the door", "darwaza kholo na"), "hindi")
        self.assertEqual(cr.strong("back"), "short")
        self.assertEqual(cr.strong("no the other one", corrects=True), "corrects")
        self.assertEqual(cr.strong("open the second tab"), "")


class TheTimeIsInTheLog(Base):
    def test_one_line_per_order_without_his_words(self):
        self.begin()
        with self.assertLogs("jarvis", "INFO") as log:
            self.say("open paint for my secret drawing", [opens("paint")])
        lines = [m for m in log.output if "order took" in m]
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"order took \d+\.\d s, 1 questions, ended done: Claude \d+\.\d, \w+ ok \d+\.\d$")
        self.assertNotIn("secret", lines[0])


if __name__ == "__main__":
    unittest.main()
