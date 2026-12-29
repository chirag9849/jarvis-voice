"""His common commands that still waited for Claude (owner, 25 Dec 2026: "train some more of
my common commands ... so that they can also run even faster"), and talk that sounds like
them. Pure words: no windows, no Claude."""
import random
import unittest
from unittest import mock

from jarvis import extras, fastlane, quicklane as q, soundalike, turn
from jarvis.fastlane import Item, State

APPS = ["Settings", "Audacity 4.0", "Google Chrome", "VLC media player", "File Explorer", "Spotify",
        "Claude", "WhatsApp", "Everything", "Second Brain"]


def st(*items, title="", url=""):
    return State(tuple(items), "brave.exe", title, url, False, True, 1.0)


NOTHING = st()
WATCH = dict(title="Netflix - Brave", url="https://www.netflix.com/watch/1")
PLAYING = st(Item("Brave", "Playing", "Netflix", "netflix"), **WATCH)
PAUSED = st(Item("Brave", "Paused", "Netflix", "netflix"), **WATCH)


def window(app, n):
    return "window", {"action": "move", "app": app, "monitor": n}


NEW_TAB = ("app_control", {"app": "brave", "action": "other", "keys": "ctrl+t"})
LIKED = ("spotify_play", {"query": "liked songs", "kind": "playlist"})


class Quick(unittest.TestCase):
    def setUp(self):
        q.enable(True, names=lambda: APPS)
        self.addCleanup(q.enable, False)
        front = mock.patch.object(q, "_brave_in_front", lambda: self.front)
        front.start()
        self.addCleanup(front.stop)
        self.front = True

    def check(self, cases):
        for text, alt, want in cases:
            with self.subTest(text=text, alt=alt):
                self.assertEqual(q.decide(text, alt), want)

    def test_open_what_his_mic_writes_otherwise(self):
        explorer = ("open_app", {"name": "File Explorer"})
        self.check([
            ("Open file loader.", "Open File Loader", explorer),
            ("Open AI Explorer.", "Open File Explorer", explorer),
            ("Open File Explorer in my monitor one.", "Open File Explorer in my monitor 1",
             ("open_app", {"name": "File Explorer", "monitor": 1})),
            ("Open cloud on the third monitor.", None, ("open_app", {"name": "Claude", "monitor": 3})),
            ("Shift cloud to third monitor.", None, window("Claude", 3)),
            ("Switch to file explorer.", None, ("window", {"action": "front", "app": "File Explorer"}))])

    def test_open_a_website_by_its_name(self):
        self.check([
            ("Open Google.", "Open Google.", ("open_app", {"name": "Google"})),
            ("Reddit kholo.", None, ("open_app", {"name": "Reddit"})),
            ("Open LinkedIn in Brave.", None, ("open_app", {"name": "LinkedIn"})),
            ("Open my tasks.", None, None), ("Open the drive.", None, None),
            ("Open Outlook.", None, None),                          # his mail: Claude's
            ("Open Telegram in Brave.", None, None),                # a program here
            ("Open Google.", "Open Reddit.", None),
            ("Open the Reddit thread.", None, None)])

    def test_new_tab(self):
        self.check([("Open a new tab.", None, NEW_TAB), ("Go to a new tab.", None, NEW_TAB),
                    ("Open another tab.", None, NEW_TAB), ("Ek naya tab kholo.", None, NEW_TAB),
                    ("Open a new tab on Brave.", "Open a new tab in Brave.", NEW_TAB),
                    ("Go to the new tab.", None, None)])        # one that is open already
        self.front = False
        self.check([("Go to a new tab.", None, None),
                    ("Open a new tab in Brave.", None, NEW_TAB)])

    def test_the_screen_said_loosely_or_in_hindi(self):
        self.check([
            ("Shift Brave to third minor.", "Shift Brave to third one.", window("Brave", 3)),
            ("Shift Brave to third minor.", None, None),       # one hearing: a guess
            ("Move Spotify to monitor screen 1.", None, window("Spotify", 1)),
            ("Bring this tab to monitor screen 1.", None, None),       # Brave's, not the window in front
            ("Brave ko teesre monitor pe le jao.", None, window("Brave", 3)),
            ("Dusre monitor pe Spotify daalo.", None, window("Spotify", 2)),
            ("Spotify monitor 3 pe shift karo.", None, window("Spotify", 3)),
            ("Settings second screen pe kholo.", None,
             ("open_app", {"name": "Settings", "monitor": 2})),
            ("Shift this to third one.", None, None),           # one of what?
            ("Shift the table to third one.", None, None)])

    def test_second_brain_misheard_twice(self):
        self.check([
            ("Open second train.", "Open secondary.", ("start_second_brain", {})),
            ("Close second rain.", "Close second ring.", ("stop_second_brain", {})),
            ("Shift my second drain to third monitor.", "Shift my second drain to third monitor",
             window("Second Brain", 3)),
            ("Move Second Brain to the second monitor.", None, window("Second Brain", 2)),
            ("Open second train.", None, None),
            ("Open second plan.", "Open second plan.", None),
            ("Close second round.", "Close second round.", None),
            ("Open second train.", "Close second train.", None)])

    def test_theme(self):
        # one look in this copy of the code: nothing to switch
        following = ("theme", {"name": "next"}) if len(q.THEME_NAMES) > 1 else None
        self.check([("Switch themes.", "Switch teams.", following),
                    ("Switch teams.", "Switch themes.", following),
                    ("Change the theme.", None, following), ("Theme badlo.", None, following),
                    ("Switch teams.", "Switch teams.", None),
                    ("Change the theme to blue.", None, None)])

    def test_liked_songs_and_youtube(self):
        self.check([
            ("Play Spotify-liked songs on Shuffle.", "Play Spotify liked songs on shuffle.", LIKED),
            ("Play Spotify and my liked songs.", "Play Spotify, and my liked songs.", LIKED),
            # One garbled hearing is not enough to start something (the 25 Dec review).
            ("Play Spotify and my liked songs.", "Place forty five and my liked songs", None),
            ("Open street food tours on YouTube.", "Open street food tours on YouTube.",
             ("youtube_open", {"query": "street food tours"})),
            ("Open text poll on YouTube.", "Open takes food on YouTube.", None),
            ("Open a video on YouTube.", None, None),
            ("YouTube pe lofi beats search karo.", None, ("youtube_search", {"query": "lofi beats"})),
            ("Google pe cricket score search karo.", None,
             ("web_search", {"query": "cricket score"})),
            ("Google pe kuch dikhao.", None, None)])


class Fast(unittest.TestCase):
    def check(self, state, cases):
        for text, want in cases:
            with self.subTest(text):
                self.assertEqual(fastlane.decide(text, None, state), want)

    def test_play_what_is_there(self):
        play = ("media", {"action": "play"})
        said = ["Play what's on my screen right now.", "Play this Netflix tab.",
                "Play Netflix, that's on my browser."]
        self.check(PAUSED, [(s, play) for s in said])
        self.check(PLAYING, [(s, None) for s in said])

    def test_play_in_full_screen(self):
        # Playing: full screen. Paused: play, which goes full screen itself (a design rule).
        self.check(PLAYING, [("Play this video in full screen.",
                              ("app_control", {"app": "netflix", "action": "full_screen"}))])
        self.check(PAUSED, [("Play this video in full screen.", ("media", {"action": "play"}))])
        # YouTube's play stays small, so half of it would be lost: Claude's.
        self.check(st(Item("Brave", "Paused", "Lofi", "youtube"), title="Lofi - YouTube - Brave"),
                   [("Play this video in full screen.", None)])

    def test_any_music(self):
        self.check(NOTHING, [(s, ("spotify_resume", {})) for s in (
            "Play Sportify.", "Play the music.", "Play some music.", "Gaana chalao.")])
        self.check(NOTHING, [("Play that song.", None)])
        self.check(PLAYING, [("Play some music.", None)])
        self.assertIsNone(turn.command("play some music"))      # "... by" may follow

    def test_volume(self):
        def vol(direction, **more):
            return "volume", {"direction": direction, **more}
        self.check(NOTHING, [
            ("Volume 40 karo.", vol("set", level=40)), ("Make the volume 40.", vol("set", level=40)),
            ("Spotify ka volume 40 karo.", vol("set", level=40, app="spotify")),
            ("Awaaz thodi kam karo.", vol("down")), ("Volume thoda badhao.", vol("up")),
            ("Turn it down a bit.", vol("down")), ("Turn the volume up a little.", vol("up")),
            ("Volume 400 karo.", None)])

    def test_parts_of_a_minute(self):
        def skip(action, seconds):
            return "app_control", {"app": "netflix", "action": action, "seconds": seconds}
        self.check(PLAYING, [("Skip a minute.", skip("forward", 60)),
                             ("Skip half a minute.", skip("forward", 30)),
                             ("Go back one and a half minutes.", skip("back", 90)),
                             ("Go back a second.", None), ("A minute back.", None)])


TALK = """I opened Google this morning and nothing loaded.
Google opened a new office here.
Google said it would.
Google pe sab milta hai.
Google pe search karna padega.
Weather Google pe dekha tha.
Reddit is open on his laptop.
Open Reddit and you will see what I mean.
Open Google they said, it will be easy.
You should open LinkedIn when you get home.
He told me to open Instagram.
Instagram is open to everyone now.
Do not open Reddit at work.
Don't open Google.
Open cloud computing is the future.
The cloud is open to everyone.
We moved everything to the cloud.
Move your files to the cloud.
Shift the workload to the cloud.
The clouds are opening up.
File explorer is slow today.
The explorer opened the tomb.
The file loader broke again.
I opened the file explorer and it was empty.
Open files are locked by the system.
A new tab costs forty rupees at the bar.
Open a tab at the bar.
He opened a new tab and left.
I opened a new tab in Brave and it crashed.
Go to a new tablet if this one is broken.
A new tab opened by itself.
Another tab for table four.
Put it on my tab.
The new tab is on the left.
Shift work to the third one.
Move on to the third one.
Send it to the second one.
Move this to the second one.
Send mine to the first one.
Give the ball to the third one.
Shift the blame to the third one.
Move the chair to the third one.
Send the parcel to the second one.
Put the milk on the second one.
He moved to the third floor.
Third minor in a row, what a season.
Dusre monitor pe kya chal raha hai?
Teesre din pe baat karte hain.
Woh teesre floor pe rehta hai.
Bag ko teesre monitor pe mat rakho.
Chai table pe rakho.
Projector pe film dekhte hain.
Second train is at nine.
The second train was late.
Take the second train to the city.
Open second round of funding.
Close second place, well done.
Stop second guessing yourself.
Start second year in August.
Close the second drain.
Shift second class to Monday.
A secondary school opened nearby.
Stop secondary infections early.
Switch teams at half time.
Change teams next season.
Switch teams.
The theme changed halfway.
What a theme that was.
The next theme is climate change.
Themes change every year.
Change the theme of the party to blue.
I like the theme song.
Switch to glass bottles.
Change to glass plates please.
Play what you want.
Play what's on the menu.
Play what's on the radio.
What's on my screen?
Play is over.
Play this tab at the bar.
Netflix that's on my phone is better.
Netflix is on my browser already.
Music plays in every shop.
I play some music every evening.
They play music at the gate.
Some music would be nice.
Play some music theory for me.
Play music with your friends.
Gaana chal raha hai.
Gaana accha hai.
My liked songs are gone.
Spotify and my liked songs are gone.
Watch this in full screen, it's better.
I watched the video in full screen.
Play this game in full screen at home.
The video looks good in full screen.
A video on YouTube said so.
There is a channel on YouTube.
Open mic night on YouTube is fun.
Open it on YouTube.
Open something on YouTube.
I saw it on YouTube.
YouTube pe video dekha.
YouTube pe sab search karte hain.
Awaaz kam hai.
Awaaz thodi kam hai.
Uski awaaz badhiya hai.
Volume 40 ka hai.
The volume was 40.
Volume two of the book.
Make the volume of the box 40 litres.
Turn it down a bit more next time, he said.
They turned it down a little.
He turned the offer down a bit late.
I turned it up a little.
A minute ago he was here.
A minute back he called.
Half a minute left.
One and a half minutes ago.
Go back a second.
Wait a minute.
Skip a meal.
Skip a day.
Skip half of it.
Skip a few pages.
Go back a year.
Move ahead a bit.
Give me a minute.""".splitlines()


class Talk(unittest.TestCase):
    """Rule 27: none of it does anything, whatever plays, by one hearing or by two."""

    def test_nothing_happens(self):
        self.assertGreaterEqual(len(set(TALK)), 100)
        q.enable(True, names=lambda: APPS)
        self.addCleanup(q.enable, False)
        with mock.patch.object(q, "_brave_in_front", lambda: True):
            for said in TALK:
                for alt in (None, said):
                    with self.subTest(said, alt=alt):
                        self.assertIsNone(q.decide(said, alt))
                        for state in (NOTHING, PLAYING, PAUSED):
                            self.assertIsNone(fastlane.decide(said, alt, state))


class SameAnswersFaster(unittest.TestCase):
    """The speed work of 25 Dec 2026 changes no answer."""

    def test_edit_distance(self):
        def table(a, b):
            row = list(range(len(b) + 1))
            for i, x in enumerate(a, 1):
                old, row[0] = row[0], i
                for j, y in enumerate(b, 1):
                    old, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, old + (x != y))
            return row[-1]
        r = random.Random(1)
        for _ in range(3000):
            a, b = ("".join(r.choices("ABCDE", k=r.randint(0, 45))) for _ in "ab")
            self.assertEqual(soundalike._lev(a, b), table(a, b), (a, b))

    def test_a_floor_only_drops_what_is_under_it(self):
        r = random.Random(2)
        words = "open close shift third monitor spotify play my brave second brain volume".split()
        for _ in range(3000):
            a, b = (" ".join(r.choices(words, k=r.randint(1, 5))) for _ in "ab")
            full, cut = soundalike.score(a, b), soundalike.score(a, b, 0.55)
            self.assertEqual(cut if full >= 0.55 else cut < 0.55, full if full >= 0.55 else True)

    def test_the_hearings_are_compared_once(self):
        extras._ratio.cache_clear()
        for _ in range(20):
            self.assertTrue(extras.close_hearings("Pair my Telegram.", "Bear my telegram."))
        self.assertEqual(extras._ratio.cache_info().misses, 1)


if __name__ == "__main__":
    unittest.main()
