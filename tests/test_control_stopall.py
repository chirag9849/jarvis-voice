"""Control mode: any short line that says stop ends everything, in English, Hindi or Hindi letters (jarvis.control_stop,
22 Dec 2026, after the sixth review). The lines here were written before the rule was run on them; none is from the review."""
import unittest

from jarvis import control_live, control_stop
from jarvis import control_mode as cm

def after(words, first="message asha hi", **kw):
    """(what still runs, what still waits) when he says `words` with one order running and one behind it."""
    s = cm.Session(control_live.judge, lambda t: False)
    s.on, s.gate = True, lambda t: True
    for i, t in enumerate((first, "open the downloads folder", words), 1):
        h = cm.Heard(t, float(i), i + 0.5, uid=f"u{i}", **(kw if i == 3 else {}))
        s.wants(h)
        s.hear(h)
        if i == 1:
            s.next()
    return s.current and s.current.words, [t.words for t in s.waiting]


class EndsAll(unittest.TestCase):
    LINES = """stop it right there|stop all of this nonsense|please don't|forget about it|leave that alone|knock it off|
    why are you doing this stop|stop before you send it|no no no wrong one|could you please stop now|cancel cancel cancel|
    abe ruk|bas bas ho gaya|aisa mat karo|rukiye|kya bakwas hai band kar|chhodo ye sab|cancel kar do yaar|tham ja|kuch mat karo|
    aage mat badho|mat bhej|jo kar rahe ho wo band karo|apna kaam roko|isko yahin rok do|bas ab aur nahi|ek second ruk|
    रुक जा|अरे रुको यार|मत करो|रहने दो|छोड़ दो|सब बंद करो|स्टॉप|कैंसल कर दो|काम रोक दो|बस बहुत हुआ|नहीं मत भेजो|इसको कैंसिल करो|
    गलत है, बंद करो|क्या कर रहे हो बंद करो""".replace("\n", "").split("|")

    def test_in_any_words(self):
        for words in self.LINES:
            with self.subTest(words.strip()):
                self.assertEqual(after(words.strip()), (None, []))

    def test_in_the_second_or_the_hindi_hearing_alone(self):
        for kw in ({"alt": "ruko yaar"}, {"hindi": "रुको यार"}):
            with self.subTest(kw):
                self.assertEqual(after("roo co your", **kw), (None, []))

    def test_a_word_nobody_knows_stops_first_and_claude_hears_it_after(self):
        for words in ("ye natak band kar", "kisko bhej raha hai ruk", "stop the blender", "cease and desist"):
            with self.subTest(words):
                # 22 Dec 2026, late: the order behind it is kept, not dropped, and waits for his "continue".
                self.assertEqual(after(words), (None, [words, "open the downloads folder"]))

    def test_but_not_while_only_a_page_opens(self):
        self.assertEqual(after("stop the blender", first="open the news"),
                         ("open the news", ["open the downloads folder", "stop the blender"]))


class StaysAnOrder(unittest.TestCase):
    """A thing of its own: what runs goes on, and so does what waits."""

    def test_them(self):
        for words in ("chrome band karo", "gaana band karo", "band karo spotify", "wifi band kar do", "stop the timer", "alarm cancel karo",
                      "stop the download", "excel band kar do", "stop the slideshow", "mute the video", "download rok do",
                      "saare tabs band karo", "cancel tomorrow's meeting", "क्रोम बंद करो", "वीडियो बंद करो", "अलार्म बंद कर दो", "सारे टैब बंद करो"):
            with self.subTest(words):
                now, waits = after(words)
                self.assertEqual((now, waits[:1]), ("message asha hi", ["open the downloads folder"]))

    def test_talk_and_questions(self):
        for words in ("kal market band hai kya", "what does stop loss mean", "search for the nearest bus stop", "No, I don't think so",
                      "wait what time is it", "play don't stop me now", "no problem"):
            with self.subTest(words):
                self.assertEqual(after(words)[0], "message asha hi")


class Risky(unittest.TestCase):
    def test_what_can_be_lost(self):
        for order, is_ in (("message asha hi", True), ("delete the old files", True), ("pay the bill", True), ("close word", True),
                           ("make it polite", True), ("open youtube", False), ("play some jazz", False), ("search for lamps", False)):
            self.assertEqual(control_stop.risky(order), is_, order)


if __name__ == "__main__":
    unittest.main()
