"""Control mode: is a line with a stop, a no or "normal" in it a stop, a way out, or an order about something else
(jarvis.control_stop, 22 Dec 2026, after the trial of 470 lines)? Some of these lines were written before the rules were
changed, the rest after it; none is from the trial."""
import unittest

from test_control_allow import SendBase
from test_control_stopall import after

from jarvis import control_allow, control_live, control_stop
from jarvis import control_mode as cm

STOPS = """are you deaf, stop|hello, can you stop|don't go on|do not continue with this|canc|termin|i told you to stop already, stop|
didn't i say stop|please proceed no further|no more of this please|that's not what i asked, stop|
you are doing it wrong, leave it|kya kar raha hai, ruk|sun raha hai? band kar|aage mat badhna|isse aage mat jaana|
don't take another step|enough, do nothing more|hey stop, are you listening|don't proceed|abey sun, rok de|
i need you to stop please|why is it still going, stop|what are you doing, no, stop|write good morning, no stop|
type hello there, stop stop|likho kal milte hain, ruko ruko|oh no, stop stop|i can't believe this, stop it|
will you please stop|do not proceed any further with that|don't you dare continue|can you hear me, stop|abo|ruk j|cance|
s s stop|that is enough, don't do more|kitni baar bolun, ruk ja|sunte kyun nahi, band karo|ab aur aage mat karo|
yahin chhod do isko|leave it there, enough|don't move ahead|no need to continue|no need to go on|aur mat karo ab|
you heard me, cancel that|type see you at five, stop stop|write thanks for the help, cancel|likho main ghar pe hoon, ruk ja|
jarvis are you there, stop|bas kar yaar kitna karega|no don't, not now|it's the wrong thing, halt|
are you listening, stop|please no further|hal|i need you to stop now|don't take another step|that's far enough|arre suno, ruko|
what is wrong with you, stop it|terminat|leave it, that's fine|hey hey hey stop|just stop talking and stop|abhi ke abhi roko|
main bol raha hoon ruk ja|iske aage kuch mat karna|nahi nahi nahi|no more of this|stop stop i said|cancel cancel|
hold on hold on stop|forget what i said|we are done here, stop""".replace("\n", "").split("|")
LEAVES = """back to normal please|normal ho ja|go to normal mode|return to normal|stop listening now|you don't have to listen anymore|
quit listening|mujhe sunna band kar|ab mat suno|wapas normal mode mein aa jao|no more listening|switch back to normal mode|
let's go back to the normal way|don't listen to me now|sunna chhod do|नॉर्मल मोड में वापस जाओ|
okay you can go back to normal now|just be normal again please|normal mode|wapas normal ho jaiye|normal pe wapas aa jao|
please stop listening to us|i don't want you to listen now|no need to listen any more|enough listening|sunna band kar do ab|
ab sunne ki zaroorat nahi|mat sun ab|thanks, you can stop listening|get back to normal|switch to normal mode|सुनना बंद करो|
back to normal please jarvis|let's go back to normal|normal ho ja|you don't have to listen any more|stop listening now please|
quit listening|sunna band|return to normal mode|wapas normal mode mein chalo|okay enough, back to normal|
main chahta hoon tum sunna band karo|you may stop listening now|don't listen""".replace("\n", "").split("|")
ORDERS = """type stop wasting my time|likho ruk jao main aa raha hoon|write never leave the door open|type no i cannot come|
stop the music and open calculator|don't play that song, play kesariya|leave the brightness alone and open gmail|
bas ek gaana chala do|bas volume thoda kam karo|freeze the first column|cancel my 5 pm alarm and set it for 6|
pause the song and show me the news|don't open youtube open netflix|leave the first tab and close the second one|
stop the timer and start a new one for 10 minutes|search how to stop hiccups|skip the intro|type please don't call after nine|
set the zoom back to normal|volume normal kar do|stop the download and open the folder|gaana band karo aur calculator kholo|
don't minimise word, minimise excel|bas ye dikhao ki kal mausam kaisa hai|type wait for me near the gate|
write don't forget your keys|likho mat aana aaj|please type cancel the order from amazon|write no more excuses|
note down stop buying coffee|stop the song and start the timer for 5 minutes|don't close the calculator, close paint|
leave notepad open and minimise the rest|leave the music on and dim the screen|bas ek photo dikha do|bas brightness kam kar do|
freeze the header row in excel|pause the movie and open whatsapp|don't search on google, search on youtube|
video band karo aur gmail kholo|stop the alarm|mute the video|don't use chrome, use brave|
leave the tab as it is and open a new one|ruk ruk ke chalne wali video dhundo|only close the second tab, not the first|
bas thoda sa volume badha do|spotify rok do aur youtube chalao|
type i can't stop laughing|write please wait outside|type leave the keys with the guard|likho ruk jao main aa raha hoon|
type cancel culture is overrated, really|write to do buy milk and stop at the bank|stop the podcast and open the calendar|
don't show the news, show the weather|cancel the alarm and set a timer for ten minutes|leave spotify playing and open excel|
bas ek gaana chala do|bas screen ki brightness badha do|freeze the first column|youtube band karke spotify kholo|
don't open the first link, open the second|close paint but not notepad|gmail mat kholo, outlook kholo|turn off the subtitles|
music rok ke video chalao|don't scroll up, scroll down|stop the stopwatch and show me the time|
leave the video running and open excel""".replace("\n", "").split("|")
ASKS = """what does allowed do|what happens if i say allowed|why do i have to say allowed|allowed ka matlab kya hai|
what is not allowed here|is that allowed|who is asha|what will not be allowed|do i need to say allowed twice|
does allowed mean yes|why should i say allowed|allowed bolna kyun zaroori hai|what does it do if i say allowed|
what is it going to send""".replace("\n", "").split("|")
OTHERS = """make this text normal|go back to normal view in powerpoint|stop listening to that playlist|playback speed normal karo|
zoom wapas normal karo|what is the normal body temperature|text size normal kar do|is everything back to normal|
normal font laga do|don't listen to him, open gmail|
is this price normal|listen to the new album|make the font normal|show normal blood pressure values|normal speed pe chalao""".replace("\n", "").split("|")
BEHIND = "message riya hi, allowed"


def session(words, first="open the news", behind=BEHIND):
    s = cm.Session(control_live.judge, lambda t: False)
    s.on, s.gate = True, lambda t: True
    do = []
    for i, t in enumerate((first, behind, words), 1):
        do = s.hear(cm.Heard(t, float(i), i + 0.5, uid=f"u{i}"))
        if i == 1:
            s.next()
    return s, do


class Lines(unittest.TestCase):
    def test_a_stop_ends_what_runs_and_nothing_waiting_goes_by_itself(self):
        for words in STOPS:
            with self.subTest(words):
                s, do = session(words)
                self.assertTrue(any(d.what == "cancel" for d in do))
                self.assertFalse([t.words for t in s.waiting if t.words == BEHIND and t.state == "queued"])

    def test_the_mode_by_what_it_is(self):
        for words in LEAVES:
            with self.subTest(words):
                s, do = session(words)
                self.assertFalse(s.on)
                self.assertTrue(any(d.what == "cancel" for d in do))
        for words in OTHERS + ORDERS + STOPS:
            with self.subTest(words):
                self.assertFalse(control_stop.normal_again(words))

    def test_an_order_for_something_else_leaves_what_runs_alone(self):
        for words in ORDERS + OTHERS:
            with self.subTest(words):
                now, waits = after(words, first="message asha hi, allowed")
                self.assertEqual((now, waits[:1]), ("message asha hi, allowed", ["open the downloads folder"]))
                if words != "mute the video":    # done at once, beside it
                    self.assertIn(words, waits)  # and it isn't lost

    def test_the_order_that_runs_by_another_name(self):
        """While something runs that can't be undone, only an app, a player, a timer or a look is surely another thing."""
        for first, lines in (("pay the electricity bill", "stop the transaction and open chrome|cancel the purchase and show me the news|don't do the payment, open gmail"),
                             ("delete the old files in downloads", "leave the folder as it is and open paint|stop the deletion and open chrome|don't touch my photos, open gmail"),
                             ("message asha hi", "don't tell her, open youtube|no need to tell anyone, open chrome|drop that chat and open edge|stop bothering people and play jazz"),
                             ("send the report to riya by mail", "don't share the document, open it in word|cancel the letter and open notepad"),
                             ("book the flight to goa", "don't buy the ticket, open youtube|cancel the trip and open gmail"),
                             ("close word", "leave the window open and open chrome|don't lose my report, open paint"),
                             ("make it polite", "stop the rewrite and open spotify|don't change my words, open gmail")):
            for words in lines.split("|"):
                with self.subTest(f"{first}: {words}"):
                    now, waits = after(words, first=first)
                    self.assertIsNone(now)
                    self.assertIn(words, waits)

    def test_the_others_with_a_risky_one_running(self):
        for words in ("don't open whatsapp, open telegram", "stop the podcast and open maps", "leave the brightness and lower the volume",
                      "don't play rock, play jazz", "close chrome but not edge", "stop the netflix episode and open notes",
                      "message riya that i am late, don't wait"):
            with self.subTest(words):
                now, waits = after(words, first="message asha hi, allowed")
                self.assertEqual(now, "message asha hi, allowed")
                self.assertIn(words, waits)

    def test_a_small_word_beside_a_stop_is_no_order(self):
        for words in ("bas karo ab", "bas kar do na", "bas ab rehne do", "bas bas karo yaar", "bas kaam band karo", "bas message mat bhejo", "bas typing roko"):
            with self.subTest(words):
                self.assertEqual(after(words, first="message asha hi, allowed"), (None, []))

    def test_bas_before_work_of_its_own_is_just(self):
        for words in ("bas ek chhota sa mail likh do", "bas ek photo dikha do"):
            with self.subTest(words):
                now, waits = after(words, first="message asha hi, allowed")
                self.assertEqual((now, words in waits), ("message asha hi, allowed", True))

    def test_leave_it_open(self):
        words = "leave this one open and close the others"
        self.assertEqual(after(words, first="message asha hi, allowed")[0], "message asha hi, allowed")
        self.assertIsNone(after(words, first="close word")[0])

    def test_only_the_other_one_is_an_order_too(self):
        for words in ("don't mute the tv, just the laptop", "excel band mat karo, sirf paint"):
            with self.subTest(words):
                self.assertEqual(after(words, first="message asha hi, allowed")[0], "message asha hi, allowed")
        for words in ("don't send it to him, only riya", "don't message asha, only kabir", "stop, only that", "don't, just wait"):
            with self.subTest(words):
                self.assertIsNone(after(words, first="message asha hi, allowed")[0])

    def test_about_what_runs_it_still_stops(self):
        for words in ("don't message asha, open gmail", "stop that and open gmail", "leave it and open gmail", "not asha, riya", "stop the message and open chrome",
                      "don't send it, open gmail instead", "stop sending and play some music", "cancel the text to asha and open excel",
                      "stop the upload and open gmail", "wrong person, open whatsapp"):
            with self.subTest(words):
                self.assertIsNone(after(words, first="message asha hi, allowed")[0])

    def test_an_order_beside_it_lets_the_queue_go_on(self):
        s, _ = session("don't send that, message kabir instead", first="message asha hi, allowed", behind="open the downloads folder")
        self.assertEqual([t.state for t in s.waiting], ["queued", "queued"])

    def test_a_stop_behind_dictated_words(self):
        for words, is_ in (("type stop by the shop at five", ""), ("type stop by the shop at five, stop", "stop"), ("write do not enter", ""), ("likho mat karo aisa kuch bhi", ""),
                           ("type see you there no stop", "stop"), ("type see you there stop", "doubt"), ("write don't stop", "doubt"), ("likhna band karo", "stop"),
                           ("type nothing, stop", "stop"), ("stop typing", "stop")):
            with self.subTest(words):
                self.assertEqual(control_stop.read(words), is_)

    def test_a_question_about_the_word_is_no_answer(self):
        for words in ASKS[:-1]:
            if "allowed" in words:
                with self.subTest(words):
                    self.assertTrue(control_allow.asks_about(words))
        for words in ("allowed", "yes allowed", "haan allowed", "allowed, send it", "no, not allowed", "okay allowed jarvis"):
            with self.subTest(words):
                self.assertFalse(control_allow.asks_about(words))


class InTheBox(SendBase):
    locals().update({n: None for n in dir(SendBase) if n.startswith("test_")})

    def test_he_is_told_what_allowed_does_and_the_question_stays(self):
        for words in ("what does allowed do", "why do i have to say allowed", "allowed ka matlab kya hai"):
            with self.subTest(words):
                self.setUp()
                self.begin()
                self.tell("message asha hi", [("send", {})], [("say", {"text": "ok"})])
                n = len(self.claude.requests)
                self.tell(words)
                self.assertTrue(self.talk.permit.waits)
                self.assertIn("If you say it, I do this", self.box.up)
                self.assertIn("Asha", self.box.up)
                self.assertEqual((self.part.sent, len(self.claude.requests)), ([], n))
                self.tell("allowed")
                self.assertEqual(self.part.sent, ["Asha"])


if __name__ == "__main__":
    unittest.main()
