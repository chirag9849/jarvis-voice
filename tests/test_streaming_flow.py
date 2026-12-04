"""Prime Video and JioHotstar by their known states (jarvis.streaming_flow, design note: "Just like how you have kind of automated Netflix ... Prime Video,
Hotstar"). Everything here is fake: the desktop (Brave, the media list, OCR, the mouse),
the clock, the eyes, the learned links (a temp folder). Nothing may touch the owner's
real Brave, mouse, keys, media or data/ files."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import catalog, extras, tools
from jarvis import streaming_flow as sf
from jarvis.media import Session

ON = Session("Brave", "Playing", "Prime Video: HUNGER GAMES, THE: CATCHING FIRE")
OFF = Session("Brave", "Paused", "Prime Video: HUNGER GAMES, THE: CATCHING FIRE")
GTI = "amzn1.dv.gti.2f5a750f-526c-44d2-8884-ae484b3e9dec"
DETAILS = f"primevideo.com/dp/{GTI}?ref_=atv_cf_strg_wb"           # seen 2026-11-21 20:51
DETAILS_CLEAN = f"https://www.primevideo.com/dp/{GTI}"
WATCH = f"primevideo.com/dp/{GTI}?autoplay=1&ref_=atv_dp_btf_el_prime_hd_tv_play_0"
SEARCH = "primevideo.com/search/ref=atv_nb_sr?phrase=hunger+games+catching+fire&ie=UTF8"
HOME = "primevideo.com/storefront"
H_DETAILS = "www.hotstar.com/in/shows/the-night-manager/1260138154"
H_MOVIE = "www.hotstar.com/in/movies/the-accountant/1260012345"


def line(text, x, y, h=20, char=11, gap=9):
    """An OCR line at (x, y) in the picture's pixels: words laid out left to right."""
    words, cx = [], x
    for w in text.split():
        words.append([w, cx, y, char * len(w), h])
        cx += char * len(w) + gap
    return {"t": text, "w": words}


def centre(ln, region):
    xs = [w[1] for w in ln["w"]] + [w[1] + w[3] for w in ln["w"]]
    ys = [w[2] for w in ln["w"]] + [w[2] + w[4] for w in ln["w"]]
    return region[0] + (min(xs) + max(xs)) // 2, region[1] + (min(ys) + max(ys)) // 2


PAGE_R = (100, 100, 1700, 900)        # the fake page region OCR reads
PLAYER_R = (400, 200, 1400, 800)      # the fake player middle


class Win:
    def __init__(self, hwnd=77):
        self.NativeWindowHandle = hwnd


class Tab:
    def __init__(self, name="Prime Video: X - Memory usage - 300 MB"):
        self.Name = name


class FakeDesk:
    """A made-up Brave + media list + OCR + mouse with a fake clock. screens: page kind
    (or exact address) -> OCR lines (or a function of the desk). on_click / on_open:
    what a click or an opened page does."""

    def __init__(self, url="", sessions=(), site="prime", tab="showing", screens=None,
                 front=77, site_hwnd=77, sound=0.0, other=False, up=True,
                 eyes_said="eyes said", find_said="ok", title="Prime Video: X", mark=False):
        self.t = 1000.0
        self.start = self.t
        self.site = site
        self.url_now = url
        self.sess = None if sessions is None else list(sessions)
        self.later = []
        self.tab = tab
        self.screens = screens or {}
        self.front_hwnd = front
        self.site_hwnd = site_hwnd
        self.sound_now = sound
        self.other = other
        self.up = up
        self.eyes_said = eyes_said
        self.find_said = find_said
        self.find_details = []
        self.title_now = title
        self.mark = mark                   # a tab of the site has Brave's "Audio playing"
        self.events, self.clicks, self.opened = [], [], []
        self.on_click = None
        self.on_open = None
        self.ocr_calls = 0

    # time
    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def at(self, delay, sessions=None, url=None, sound=None, mark=None):
        self.later.append((self.t + delay, sessions, url, sound, mark))

    def _advance(self):
        for item in list(self.later):
            when, sessions, url, sound, mark = item
            if when <= self.t:
                if sessions is not None:
                    self.sess = list(sessions)
                if url is not None:
                    self.url_now = url
                if sound is not None:
                    self.sound_now = sound
                if mark is not None:
                    self.mark = mark
                self.later.remove(item)

    # the desktop
    def say(self, status, text):
        pass

    def warm(self):
        self.events.append(("warm",))

    def sessions(self, site):
        self._advance()
        return None if self.sess is None else list(self.sess)

    def brave_sound(self):
        self._advance()
        return self.sound_now

    def other_brave_playing(self, site):
        return self.other

    def site_sounding(self, site):
        self._advance()
        return self.mark

    def pause(self, ss):
        self.events.append(("pause", len(ss)))
        self.sess = [OFF if s.playing else s for s in self.sess]

    def pause_tab(self, site):
        self.events.append(("pause_tab", site))
        self.at(2.0, mark=False)                    # Brave's mark lingers ~2 s
        return None

    def site_tab(self, site):
        if self.tab is None:
            return None
        return Win(77), (None if self.tab == "showing" else self.tab)

    def show_tab(self, site, found):
        self.events.append(("show",))
        return found[0], self.url_now

    def url(self, win):
        self._advance()
        return self.url_now

    def title(self, hwnd):
        return self.title_now

    def front(self):
        return self.front_hwnd

    def is_brave(self, hwnd):
        return True

    def bring_up(self, win):
        self.events.append(("up",))
        return self.up

    def window(self, hwnd):
        return Win(hwnd)

    def site_window(self, site, wait_s):
        self.events.append(("site_window",))
        return self.site_hwnd

    def play_paused(self, s):
        self.events.append(("play_paused", s.status))
        return "played the paused one"

    def region(self, site, win, kind):
        return PLAYER_R if kind == "watch" else PAGE_R

    def ocr(self, region):
        self._advance()
        self.ocr_calls += 1
        kind = sf.page(self.site, self.url_now).kind
        got = self.screens.get(self.url_now, self.screens.get(kind, []))
        return got(self) if callable(got) else list(got)

    def click(self, hwnd, x, y, what):
        self.clicks.append((x, y))
        if self.on_click is not None:
            self.on_click(self, x, y)
        return True

    def eyes_play(self, site, win, kind):
        self.events.append(("eyes", kind))
        return self.eyes_said

    def eyes_find(self, site, win, title, notes):
        self.events.append(("eyes_find", title))
        notes.details.extend(self.find_details)
        return self.find_said

    def open(self, url):
        self.opened.append(url)
        if self.on_open is not None:
            self.on_open(self, url)


def bare(url):
    """How Brave shows an address: no "https://www."."""
    return url.replace("https://", "").replace("www.primevideo", "primevideo")


def temp_links(test, data=None):
    d = tempfile.TemporaryDirectory()
    test.addCleanup(d.cleanup)
    links = sf.Links(Path(d.name) / "streaming_links.json")
    if data:
        links.data = {k: dict(v) for k, v in data.items()}
    return links


# ---- addresses -------------------------------------------------------------------------

class PageTest(unittest.TestCase):
    def kind(self, site, url):
        return sf.page(site, url).kind

    def test_prime_states(self):
        self.assertEqual(self.kind("prime", HOME), "browse")
        self.assertEqual(self.kind("prime", "primevideo.com/region/eu/storefront"), "browse")
        p = sf.page("prime", DETAILS)
        self.assertEqual((p.kind, p.id), ("details", GTI))
        p = sf.page("prime", "https://www.primevideo.com/detail/0LDPQBL0C6T9HXJ3LLV0QS1Z6U/"
                             "ref=atv_dp_btf_el_prime_sd_tv_play_0?autoplay=1&t=0")
        self.assertEqual((p.kind, p.id), ("watch", "0LDPQBL0C6T9HXJ3LLV0QS1Z6U"))
        self.assertEqual(self.kind("prime", WATCH), "watch")
        self.assertEqual(self.kind("prime", SEARCH), "search")
        self.assertEqual(self.kind("prime", "primevideo.com/-/hi/detail/B0ABCDEF12"), "details")
        self.assertEqual(self.kind("prime", "www.amazon.in/gp/video/detail/B0ABCDEF12/ref=x"),
                         "details")
        self.assertEqual(self.kind("prime", ""), "none")
        self.assertEqual(self.kind("prime", "netflix.com/browse"), "other")
        self.assertEqual(self.kind("prime", "www.amazon.in/dp/B0ABCDEF12"), "other")  # a shop

    def test_prime_never_pages(self):
        for u in ("primevideo.com/settings/account", "primevideo.com/profiles",
                  "primevideo.com/region/eu/settings/subscriptions",
                  "primevideo.com/offers/nonprimehomepage", "www.amazon.in/gp/video/signup",
                  "primevideo.com/ap/signin?openid=1"):
            self.assertEqual(self.kind("prime", u), "never", u)
        # The tracking part and the id never make a title page a never page.
        self.assertEqual(self.kind("prime", "primevideo.com/detail/B0JOINORDER/ref=atv_offer"),
                         "details")

    def test_hotstar_states(self):
        self.assertEqual(self.kind("hotstar", "www.hotstar.com/in/home"), "browse")
        self.assertEqual(self.kind("hotstar", "www.hotstar.com/in"), "browse")
        p = sf.page("hotstar", H_DETAILS)
        self.assertEqual((p.kind, p.id), ("details", "1260138154"))
        self.assertEqual(self.kind("hotstar", H_MOVIE + "/watch"), "watch")
        p = sf.page("hotstar", "www.hotstar.com/in/shows/the-night-manager/1260138154/"
                               "episode-1/1260138190/watch")
        self.assertEqual((p.kind, p.id), ("watch", "1260138190"))
        self.assertEqual(self.kind("hotstar", "www.hotstar.com/in/explore?search_query=x"),
                         "search")
        self.assertEqual(self.kind("hotstar", "jiohotstar.com/in/home"), "browse")

    def test_hotstar_never_pages_but_titles_with_those_words(self):
        for u in ("www.hotstar.com/in/subscribe?ref=x", "www.hotstar.com/in/paywall",
                  "www.hotstar.com/in/onboarding/profile", "www.hotstar.com/in/login",
                  "www.hotstar.com/in/mypage/manage-profiles"):
            self.assertEqual(self.kind("hotstar", u), "never", u)
        # "The Accountant", "The Offer", "Plan A Plan B" are titles, not account pages.
        self.assertEqual(self.kind("hotstar", H_MOVIE), "details")
        self.assertEqual(self.kind("hotstar", "www.hotstar.com/in/movies/the-offer/1260000001"),
                         "details")
        self.assertEqual(self.kind("hotstar", "www.hotstar.com/in/movies/plan-a-plan-b/"
                                              "1260000002/watch"), "watch")

    def test_links_made_from_pages(self):
        p = sf.page("prime", DETAILS)
        self.assertEqual(sf.details_url(p), DETAILS_CLEAN)
        self.assertEqual(sf.watch_url(p), DETAILS_CLEAN + "?autoplay=1")
        m = sf.page("hotstar", H_MOVIE + "/watch")
        self.assertEqual(sf.details_url(m), "https://" + H_MOVIE)
        self.assertEqual(sf.watch_url(sf.page("hotstar", H_MOVIE)), "https://" + H_MOVIE + "/watch")
        self.assertIsNone(sf.watch_url(sf.page("hotstar", H_DETAILS)))     # a show: its button
        self.assertEqual(sf.site_of(DETAILS), "prime")
        self.assertEqual(sf.site_of(H_DETAILS), "hotstar")
        self.assertIsNone(sf.site_of("youtube.com/watch?v=x"))

    def test_search_addresses(self):
        self.assertEqual(sf.search_url("prime", "Hunger Games: Catching Fire"),
                         "https://www.primevideo.com/search/ref=atv_nb_sr?phrase=Hunger+Games"
                         "%3A+Catching+Fire&ie=UTF8")
        self.assertEqual(sf.search_url("hotstar", "The Night Manager"),
                         "https://www.hotstar.com/in/explore?search_query=The+Night+Manager")
        self.assertEqual(sf.page("prime", sf.search_url("prime", "x")).kind, "search")
        self.assertEqual(sf.page("hotstar", sf.search_url("hotstar", "x")).kind, "search")

    def test_blocked_messages(self):
        self.assertIn("who's watching", sf.blocked_message("prime", "primevideo.com/profiles"))
        self.assertIn("sign in", sf.blocked_message("hotstar", "www.hotstar.com/in/login"))
        self.assertIn("account, plan or payment",
                      sf.blocked_message("hotstar", "www.hotstar.com/in/subscribe"))


# ---- what OCR read ---------------------------------------------------------------------------

class JudgeTest(unittest.TestCase):
    def test_button_words(self):
        rank = sf._button_rank
        for text, want in [("Play", 2), ("Resume", 3), ("Continue Watching S1 E3", 3),
                           ("Watch Now", 2), ("D Play", 2), ("> Resume", 3), ("Play S1 E1", 2),
                           ("Play (S1 E1)", 2), ("Resume 1h 2m left", 3), ("Watch Free", 2),
                           ("Watch First Episode", 2), ("Watch Latest Episode", 2),
                           ("Resume Episode 4", 3), ("Start over", 1),
                           ("Play from beginning", 1),
                           ("Watchlist", 0), ("Watch Trailer", 0), ("Trailer", 0),
                           ("Play Trailer", 0), ("Rent HD ₹119", 0), ("Buy HD", 0),
                           ("Watch with Prime", 0), ("Subscribe to Watch", 0),
                           ("Watch with a free trial", 0), ("Katniss must play the games", 0),
                           ("Continue", 0), ("Episodes", 0), ("", 0),
                           # Windows OCR's own misreads (made-up page, 2026-11-21)
                           ("continue Watching Sl E3", 3), ("Play S1 El", 2),
                           ("Resume (SI, E4)", 3), ("Play Now", 2),
                           ("Watch next", 0), ("Play from the beginning", 1),
                           ("Watch Trailer S1", 0), ("Watch in Hindi", 0)]:
            self.assertEqual(rank(text), want, text)

    def test_resume_beats_play_and_the_point_is_on_screen(self):
        play = line("Play", 200, 400)
        res = line("Resume S1 E3", 200, 460)
        got = sf.play_button([play, line("Trailer", 400, 400), res], PAGE_R)
        self.assertEqual(got, (centre(res, PAGE_R), "Resume S1 E3"))
        self.assertEqual(sf.play_button([line("Trailer", 1, 1)], PAGE_R), None)

    def test_refusals(self):
        for text, kind in [("Who's watching?", "gate"), ("Manage Profiles", "gate"),
                           ("Edit Profiles", "gate"), ("Sign in to watch", "signin"),
                           ("Enter your mobile number", "signin"), ("Enter OTP", "signin"),
                           ("Choose a plan", "account"), ("Your subscription has expired",
                                                          "account"),
                           ("Your account is streaming too many videos", "account")]:
            v = sf.refusal("prime", [line(text, 10, 10)])
            self.assertIsNotNone(v, text)
            self.assertEqual(v.kind, kind, text)
            self.assertTrue(v.message.startswith("Prime Video"), v.message)
        self.assertIsNone(sf.refusal("prime", [line("Play", 1, 1), line("IMDb 7.5 2013", 1, 30)]))

    def test_money_only(self):
        self.assertTrue(sf.money_only([line("Rent HD ₹119", 1, 1), line("Buy HD", 1, 40)]))
        self.assertTrue(sf.money_only([line("Subscribe to Watch", 1, 1)]))
        self.assertTrue(sf.money_only([line("Watch with Lionsgate Play", 1, 1)]))
        self.assertFalse(sf.money_only([line("Subscribe", 1, 1)]))       # the menu's own pill
        v = sf.judge("hotstar", [line("Subscribe to Watch", 1, 1)], PAGE_R, "details")
        self.assertEqual(v.kind, "money")
        self.assertIsNone(v.point)
        self.assertIn("rent, buy or subscribe", v.message)
        self.assertEqual(sf.judge("prime", [line("IMDb 7.5", 1, 1)], PAGE_R, "details").kind,
                         "none")

    def test_a_refusal_wins_over_a_button(self):
        v = sf.judge("prime", [line("Who's watching?", 10, 10), line("Play", 10, 50)], PAGE_R,
                     "details")
        self.assertEqual(v.kind, "gate")

    def test_player_page(self):
        v = sf.judge("prime", [], PLAYER_R, "watch")
        self.assertEqual((v.kind, v.point), ("centre", (900, 500)))
        cont = line("Continue watching", 300, 300)
        v = sf.judge("prime", [line("Are you still watching?", 300, 250), cont], PLAYER_R,
                     "watch")
        self.assertEqual((v.kind, v.point), ("button", centre(cont, PLAYER_R)))
        # A title page under an address that says player: its own Play, not the middle.
        play = line("Play", 50, 60)
        self.assertEqual(sf.judge("prime", [play], PLAYER_R, "watch").point,
                         centre(play, PLAYER_R))

    def test_title_on_two_lines_of_artwork(self):
        a, b = line("THE HUNGER GAMES", 300, 300), line("CATCHING FIRE", 320, 325)
        other = line("MOCKINGJAY PART 1", 900, 300)
        heading = line('Results for "hunger games catching fire"', 20, 120)
        got = sf.title_spot([heading, a, b, other], PAGE_R, "Hunger Games Catching Fire")
        self.assertIsNotNone(got)
        point, text, score = got
        self.assertEqual(text, "THE HUNGER GAMES CATCHING FIRE")
        self.assertTrue(PAGE_R[1] + 300 <= point[1] <= PAGE_R[1] + 345)

    def test_exact_title_beats_a_longer_one_and_the_first_wins_a_tie(self):
        a1, a2 = line("THE HUNGER GAMES", 300, 300), line("CATCHING FIRE", 320, 325)
        b1 = line("THE HUNGER GAMES", 900, 300)
        got = sf.title_spot([a1, a2, b1], PAGE_R, "the hunger games")
        self.assertEqual(got[1], "THE HUNGER GAMES")
        self.assertEqual(got[0], centre(a1, PAGE_R))          # leftmost of two equal

    def test_two_cards_read_as_one_line_are_cut(self):
        joined = {"t": "REACHER PANCHAYAT", "w": [["REACHER", 200, 400, 80, 20],
                                                 ["PANCHAYAT", 700, 400, 100, 20]]}
        got = sf.title_spot([joined], PAGE_R, "Panchayat")
        self.assertEqual(got[1], "PANCHAYAT")
        self.assertEqual(got[0], (PAGE_R[0] + 750, PAGE_R[1] + 410))

    def test_no_match_heading_and_search_box_ignored(self):
        box = line("hunger games catching fire", 300, 20)         # his words in the box
        heading = line("Results for hunger games catching fire", 300, 300)
        self.assertIsNone(sf.title_spot([box, heading], PAGE_R, "Hunger Games Catching Fire"))
        self.assertIsNone(sf.title_spot([line("REACHER", 300, 300)], PAGE_R, "Panchayat"))
        self.assertIsNone(sf.title_spot([line("REACHER", 300, 300)], PAGE_R, ""))

    def test_short_titles_need_the_whole_line(self):
        knight = line("THE DARK KNIGHT", 300, 300)
        self.assertIsNone(sf.title_spot([knight], PAGE_R, "Dark"))
        dark = line("DARK", 900, 300)
        self.assertEqual(sf.title_spot([knight, dark], PAGE_R, "Dark")[1], "DARK")
        sequel = [line("THE HUNGER GAMES", 300, 300), line("CATCHING FIRE", 320, 325)]
        self.assertIsNone(sf.title_spot([sequel[1], line("HUNGER GAMES CATCHING FIRE", 300,
                                                          500)], PAGE_R, "Hunger Games"))

    def test_numbers_and_misreads(self):
        got = sf.title_spot([line("MIRZAPUR II", 300, 300)], PAGE_R, "Mirzapur 2")
        self.assertIsNotNone(got)
        got = sf.title_spot([line("PANCHAYAT", 300, 300)], PAGE_R, "panchayt")
        self.assertIsNotNone(got)
        self.assertEqual(sf.judge("prime", [line("PANCHAYAT", 300, 300)], PAGE_R, "search",
                                  "Panchayat").kind, "title")


# ---- his words --------------------------------------------------------------------------------

class ParseTest(unittest.TestCase):
    def p(self, text):
        got = sf.parse(text)
        return None if got is None else (got[1]["site"], got[1]["op"], got[1]["title"])

    def test_both_sites_every_kind(self):
        for text, want in [
            ("Play Hunger Games Catching Fire on Prime Video.",
             ("prime", "play", "Hunger Games Catching Fire")),
            ("Watch the movie Interstellar on Amazon Prime", ("prime", "play", "Interstellar")),
            ("play The Night Manager on Hotstar", ("hotstar", "play", "The Night Manager")),
            ("stream Aspirants on JioHotstar", ("hotstar", "play", "Aspirants")),
            ("on Prime Video, play Reacher", ("prime", "play", "Reacher")),
            ("prime video pe Mirzapur chalao", ("prime", "play", "Mirzapur")),
            ("Panchayat prime pe lagao", ("prime", "play", "Panchayat")),
            ("hotstar par Aarya dikhao", ("hotstar", "play", "Aarya")),
            ("Search Prime Video for Reacher", ("prime", "search", "Reacher")),
            ("find Aspirants on Hotstar", ("hotstar", "search", "Aspirants")),
            ("Prime Video search Hunger Games", ("prime", "search", "Hunger Games")),
            ("Type Hunger Games Catching Fire on Prime Video.",
             ("prime", "search", "Hunger Games Catching Fire")),
            ("Open Reacher on Prime Video.", ("prime", "open", "Reacher")),
            ("open Aspirants on hotstar", ("hotstar", "open", "Aspirants")),
            ("Play Prime Video", ("prime", "resume", "")),
            ("resume Hotstar", ("hotstar", "resume", "")),
            ("Continue watching on Prime Video", ("prime", "resume", "")),
            ("continue on prime video", ("prime", "resume", "")),
            ("Hotstar chalao", ("hotstar", "resume", "")),
            ("play it on Hotstar", ("hotstar", "resume", "")),
            ("Hey Jarvis, play Reacher on Prime Video please", ("prime", "play", "Reacher")),
        ]:
            self.assertEqual(self.p(text), want, text)

    def test_not_requests_or_not_ours(self):
        for text in ["Open Prime Video.", "Open Prime Video on a new tab.",
                     "pause prime video", "play the next episode on prime video",
                     "I watched Hunger Games on Prime Video", "he said play it on prime",
                     "is Reacher on Prime Video", "Type Hunger Games Catching Fire.",
                     "type what I say", "play Kesariya on Spotify",
                     "play Dark on Netflix", "play prime video on hotstar",
                     "prime video full screen", "",
                     # the fast lane's new_tab / pause_site_tab phrases stay theirs
                     "open Prime Video in a new tab", "play Prime Video in a new tab",
                     "open Reacher in a new tab on Prime Video", "pause Hotstar",
                     "open a new tab on Hotstar", "stop prime video"]:
            self.assertIsNone(self.p(text), text)

    def test_second_hearing(self):
        main = "Play Hunger Games Catching Fire on Prime Video."
        self.assertIsNotNone(sf.match(main, "Play hunger game catching fire on prime video"))
        self.assertIsNotNone(sf.match(main, None))
        # Another site or another kind in the other hearing: Claude decides.
        self.assertIsNone(sf.match(main, "Play Hunger Games Catching Fire on Hotstar."))
        self.assertIsNone(sf.match(main, "Search Prime Video for Hunger Games"))
        # A misheard word is not a veto; a different sentence is.
        self.assertIsNotNone(sf.match(main, "Play Hunger Games Catching Fire on Prime Vidya"))
        self.assertIsNone(sf.match(main, "what a lovely day it is outside"))
        self.assertEqual(sf.asks(main)[1]["op"], "play")

    def test_answers_to_which_show(self):
        a = sf._answer_title
        self.assertEqual(a("Hunger Games", "prime"), "Hunger Games")
        self.assertEqual(a("Play Reacher on Prime Video", "prime"), "Reacher")
        self.assertEqual(a("the movie Interstellar.", "prime"), "Interstellar")
        self.assertEqual(a("Play Mirzapur", "prime"), "Mirzapur")
        self.assertEqual(a("never mind", "prime"), "")
        self.assertIsNone(a("pause the music", "prime"))
        self.assertIsNone(a("open WhatsApp", "prime"))
        self.assertIsNone(a("play Reacher on Hotstar", "prime"))
        self.assertIsNone(a("it", "prime"))


# ---- the flows -----------------------------------------------------------------------------

class ResumeTest(unittest.TestCase):
    def run_resume(self, d, cancel=None):
        return sf.resume("prime", d.open, d=d, cancel=cancel, on_answer="ANSWER")

    def test_already_playing(self):
        d = FakeDesk(url=WATCH, sessions=[ON])
        self.assertEqual(self.run_resume(d), "Prime Video is already playing.")
        self.assertEqual(d.clicks, [])

    def test_its_tab_sounding_means_already_playing(self):
        # Windows often lists no Prime player; Brave's "Audio playing" mark says it plays,
        # and a click would pause it (coordinator note 2026-11-21).
        d = FakeDesk(url=WATCH, sessions=[], mark=True, screens={"watch": []})
        self.assertEqual(self.run_resume(d), "Prime Video is already playing.")
        self.assertEqual((d.clicks, d.ocr_calls), ([], 0))

    def test_the_mark_after_a_background_switch_means_it_started(self):
        d = FakeDesk(url=WATCH, tab=Tab())
        d.at(0.2, mark=True)
        self.assertIsNone(self.run_resume(d))
        self.assertEqual(d.clicks, [])

    def test_the_mark_counts_as_playing_after_a_click(self):
        d = FakeDesk(url=WATCH, screens={"watch": []})
        d.on_click = lambda desk, x, y: desk.at(0.4, mark=True)
        self.assertIsNone(self.run_resume(d))
        self.assertEqual(len(d.clicks), 1)

    def test_a_player_that_sounds_is_never_clicked(self):
        d = FakeDesk(url=WATCH, mark=True)
        self.assertIs(sf.click_to_play("prime", Win(77), d, "watch"), True)
        self.assertEqual(d.clicks, [])

    def test_a_listed_paused_player_goes_to_play_session(self):
        d = FakeDesk(url=WATCH, sessions=[OFF])
        self.assertEqual(self.run_resume(d), "played the paused one")
        self.assertIn(("play_paused", "Paused"), d.events)
        self.assertEqual(d.clicks, [])

    def test_no_tab_opens_home_and_asks(self):
        d = FakeDesk(tab=None)
        got = self.run_resume(d)
        self.assertIsInstance(got, tools.Question)
        self.assertEqual(got.on_answer, "ANSWER")
        self.assertEqual(d.opened, ["https://www.primevideo.com"])

    def test_browse_or_search_asks_which_show(self):
        for url in (HOME, SEARCH):
            d = FakeDesk(url=url)
            got = self.run_resume(d)
            self.assertIsInstance(got, tools.Question, url)
            self.assertIn(("up",), d.events)
            self.assertEqual(d.clicks, [])

    def test_never_page_says_so_and_clicks_nothing(self):
        d = FakeDesk(url="primevideo.com/profiles")
        self.assertIn("who's watching", self.run_resume(d))
        self.assertEqual((d.clicks, d.ocr_calls), ([], 0))

    def test_player_page_centre_click_checked(self):
        d = FakeDesk(url=WATCH, screens={"watch": []})
        d.on_click = lambda desk, x, y: desk.at(0.3, sessions=[ON])
        self.assertIsNone(self.run_resume(d))
        self.assertEqual(d.clicks, [(900, 500)])
        self.assertLess(d.t - d.start, 2.0)

    def test_player_page_started_by_itself_after_a_tab_switch(self):
        d = FakeDesk(url=WATCH, tab=Tab())
        d.at(0.2, sessions=[ON])
        self.assertIsNone(self.run_resume(d))
        self.assertEqual(d.clicks, [])

    def test_slept_tab_waits_longer(self):
        d = FakeDesk(url=WATCH, tab=Tab("Prime Video: X"))           # no "Memory usage"
        d.at(3.0, sessions=[ON])
        self.assertIsNone(self.run_resume(d))
        self.assertEqual(d.clicks, [])

    def test_player_gate_is_never_clicked(self):
        d = FakeDesk(url=WATCH, screens={"watch": [line("Who's watching?", 300, 100)]})
        self.assertIn("who's watching", self.run_resume(d))
        self.assertEqual(d.clicks, [])

    def test_media_list_lag_brave_sound_counts_after_a_click(self):
        d = FakeDesk(url=WATCH, screens={"watch": []})
        d.on_click = lambda desk, x, y: desk.at(0.2, sound=0.2)
        self.assertIsNone(self.run_resume(d))
        self.assertEqual(len(d.clicks), 1)

    def test_sound_of_another_brave_video_does_not_count(self):
        d = FakeDesk(url=WATCH, screens={"watch": []}, other=True)
        d.on_click = lambda desk, x, y: desk.at(0.2, sound=0.2)
        self.assertEqual(self.run_resume(d), "eyes said")
        self.assertEqual(len(d.clicks), 2)
        self.assertIn(("eyes", "watch"), d.events)

    def test_details_page_resume_button(self):
        res = line("Resume S1 E3", 200, 460)
        d = FakeDesk(url=DETAILS, screens={"details": [line("Play", 200, 400),
                                                       line("Trailer", 400, 400), res]},
                     sound=0.0)
        d.on_click = lambda desk, x, y: desk.at(1.5, sessions=[ON])
        self.assertIsNone(self.run_resume(d))
        self.assertEqual(d.clicks, [centre(res, PAGE_R)])

    def test_details_page_buttons_show_up_late(self):
        play = line("Play", 200, 400)
        d = FakeDesk(url=DETAILS)
        t0 = d.t
        d.screens = {"details": lambda desk: [play] if desk.t - t0 >= 1.2 else []}
        d.on_click = lambda desk, x, y: desk.at(1.0, sessions=[ON])
        self.assertIsNone(self.run_resume(d))
        self.assertEqual(d.clicks, [centre(play, PAGE_R)])
        self.assertGreaterEqual(d.ocr_calls, 3)

    def test_money_only_page_is_refused(self):
        d = FakeDesk(url=DETAILS, screens={"details": [line("Rent HD ₹119", 200, 400),
                                                       line("Buy HD ₹399", 200, 440)]})
        got = self.run_resume(d)
        self.assertIn("rent, buy or subscribe", got)
        self.assertEqual((d.clicks, d.opened), ([], []))

    def test_details_button_did_nothing_then_autoplay_address(self):
        d = FakeDesk(url=DETAILS, screens={"details": [line("Play", 200, 400)]})

        def opened(desk, url):
            desk.url_now = bare(url)
            desk.at(1.0, sessions=[ON])
        d.on_open = opened
        self.assertIsNone(self.run_resume(d))
        self.assertEqual(len(d.clicks), 2)
        self.assertEqual(d.opened, [DETAILS_CLEAN + "?autoplay=1"])
        self.assertNotIn(("eyes", "details"), d.events)

    def test_nothing_works_then_the_eyes(self):
        d = FakeDesk(url=DETAILS, screens={"details": [line("Play", 200, 400)]})
        self.assertEqual(self.run_resume(d), "eyes said")
        self.assertEqual(d.opened, [DETAILS_CLEAN + "?autoplay=1"])
        self.assertIn(("eyes", "details"), d.events)

    def test_hotstar_show_button_then_eyes_without_a_watch_address(self):
        d = FakeDesk(url=H_DETAILS, site="hotstar", title="The Night Manager - JioHotstar",
                     screens={"details": [line("Watch First Episode", 200, 400)]})
        got = sf.resume("hotstar", d.open, d=d)
        self.assertEqual(got, "eyes said")
        self.assertEqual(len(d.clicks), 2)
        self.assertEqual(d.opened, [])                               # a show has no /watch

    def test_click_opens_the_player_which_then_starts(self):
        d = FakeDesk(url=DETAILS, screens={"details": [line("Play", 200, 400)], "watch": []})

        def clicked(desk, x, y):
            if sf.page("prime", desk.url_now).kind == "details":
                desk.url_now = WATCH                                 # player, not started
            else:
                desk.at(0.3, sessions=[ON])
        d.on_click = clicked
        self.assertIsNone(self.run_resume(d))
        self.assertEqual(d.clicks[-1], (900, 500))                   # then its middle

    def test_stop_word(self):
        ev = threading.Event()
        ev.set()
        d = FakeDesk(url=WATCH)
        self.assertEqual(self.run_resume(d, ev), sf.STOPPED)
        ev2 = threading.Event()
        d2 = FakeDesk(url=WATCH, screens={"watch": []})
        d2.on_click = lambda desk, x, y: ev2.set()
        self.assertEqual(self.run_resume(d2, ev2), sf.STOPPED)
        self.assertEqual(len(d2.clicks), 1)
        self.assertNotIn(("eyes", "watch"), d2.events)

    def test_brave_not_in_front_no_click(self):
        d = FakeDesk(url=WATCH, front=5, up=False)
        self.assertIn("couldn't bring Prime Video up", self.run_resume(d))
        self.assertEqual(d.clicks, [])


class PlayTitleTest(unittest.TestCase):
    TITLE = "Hunger Games Catching Fire"

    def results(self):
        return [line('Results for "hunger games catching fire"', 20, 120),
                line("THE HUNGER GAMES", 300, 300), line("CATCHING FIRE", 320, 325),
                line("THE HUNGER GAMES", 900, 300), line("MOCKINGJAY PART 1", 900, 325)]

    def desk(self, **kw):
        d = FakeDesk(**kw)

        def opened(desk, url):
            desk.url_now = bare(url)
        d.on_open = opened
        return d

    def test_learned_title_opens_straight_to_its_player(self):
        links = temp_links(self, {"prime": {"Hunger Games Catching Fire": DETAILS_CLEAN}})
        d = self.desk()
        d.on_open = lambda desk, url: (setattr(desk, "url_now", bare(url)),
                                       desk.at(1.5, sessions=[ON]))
        self.assertIsNone(sf.play_title("prime", "hunger games catching fire", d.open, d=d,
                                        links=links))
        self.assertEqual(d.opened, [DETAILS_CLEAN + "?autoplay=1"])
        self.assertEqual((d.ocr_calls, d.clicks), (0, []))
        self.assertLess(d.t - d.start, 3.0)

    def test_learned_hotstar_show_presses_its_button(self):
        links = temp_links(self, {"hotstar": {"The Night Manager": "https://" + H_DETAILS}})
        watch = line("Watch Now", 200, 400)
        d = self.desk(site="hotstar", screens={"details": [watch]})
        d.on_click = lambda desk, x, y: desk.at(1.0, sessions=[ON])
        self.assertIsNone(sf.play_title("hotstar", "The Night Manager", d.open, d=d,
                                        links=links))
        self.assertEqual(d.opened, ["https://" + H_DETAILS])
        self.assertEqual(d.clicks, [centre(watch, PAGE_R)])

    def test_search_result_click_learn_and_play(self):
        links = temp_links(self)
        play = line("Play", 200, 400)
        d = self.desk()
        t0 = d.t
        d.screens = {"search": lambda desk: self.results() if desk.t - t0 >= 0.8 else [],
                     "details": [play]}

        def clicked(desk, x, y):
            if sf.page("prime", desk.url_now).kind == "search":
                desk.at(0.6, url=DETAILS)
            else:
                desk.at(1.2, sessions=[ON])
        d.on_click = clicked
        self.assertIsNone(sf.play_title("prime", self.TITLE, d.open, d=d, links=links))
        self.assertEqual(d.opened, [sf.search_url("prime", self.TITLE)])
        self.assertEqual(len(d.clicks), 2)
        self.assertEqual(d.clicks[1], centre(play, PAGE_R))
        x, y = d.clicks[0]
        self.assertTrue(PAGE_R[0] + 300 <= x <= PAGE_R[0] + 480 and
                        PAGE_R[1] + 300 <= y <= PAGE_R[1] + 345, d.clicks[0])
        self.assertEqual(links.get("prime", self.TITLE), DETAILS_CLEAN)
        self.assertTrue(links.path.exists())                         # kept for next time

    def test_open_stops_on_the_title_page(self):
        links = temp_links(self)
        d = self.desk(screens={"search": self.results(), "details": [line("Play", 200, 400)]})
        d.on_click = lambda desk, x, y: desk.at(0.5, url=DETAILS)
        self.assertIsNone(sf.play_title("prime", self.TITLE, d.open, d=d, links=links,
                                        then="open"))
        self.assertEqual(len(d.clicks), 1)
        self.assertEqual(links.get("prime", self.TITLE), DETAILS_CLEAN)

    def test_no_match_the_eyes_find_it_and_it_is_learned(self):
        links = temp_links(self)
        d = self.desk(screens={"search": [line("REACHER", 300, 300)]})
        d.find_details = [DETAILS_CLEAN]
        d.on_click = None
        orig = d.eyes_find

        def eyes_find(site, win, title, notes):
            d.sess = [ON]
            return orig(site, win, title, notes)
        d.eyes_find = eyes_find
        self.assertIsNone(sf.play_title("prime", self.TITLE, d.open, d=d, links=links))
        self.assertEqual(d.clicks, [])
        self.assertIn(("eyes_find", self.TITLE), d.events)
        self.assertEqual(links.get("prime", self.TITLE), DETAILS_CLEAN)

    def test_no_match_without_eyes(self):
        d = self.desk(screens={"search": []}, find_said="off")
        got = sf.play_title("prime", self.TITLE, d.open, d=d, links=temp_links(self))
        self.assertIn("The search is open", got)
        self.assertNotIsInstance(got, tools.Failed)

    def test_not_found_is_a_failure_for_the_second_try(self):
        d = self.desk(screens={"search": []}, find_said="not_found")
        got = sf.play_title("prime", self.TITLE, d.open, d=d, links=temp_links(self))
        self.assertIsInstance(got, tools.Failed)
        self.assertIn("couldn't find", got)

    def test_open_without_a_match_never_uses_the_eyes(self):
        d = self.desk(screens={"search": []})
        got = sf.play_title("prime", self.TITLE, d.open, d=d, links=temp_links(self),
                            then="open")
        self.assertIn("search for", got)
        self.assertNotIn(("eyes_find", self.TITLE), d.events)

    def test_profile_gate_on_the_results(self):
        d = self.desk(screens={"search": [line("Who's watching?", 300, 200)]})
        got = sf.play_title("prime", self.TITLE, d.open, d=d, links=temp_links(self))
        self.assertIn("who's watching", got)
        self.assertEqual(d.clicks, [])

    def test_a_playing_one_of_the_same_site_is_paused_first(self):
        links = temp_links(self, {"prime": {"Reacher": DETAILS_CLEAN}})
        d = self.desk(sessions=[ON])
        d.on_open = lambda desk, url: (setattr(desk, "url_now", bare(url)),
                                       desk.at(1.0, sessions=[ON]))
        self.assertIsNone(sf.play_title("prime", "Reacher", d.open, d=d, links=links))
        self.assertEqual(d.events[1], ("pause", 1))

    def test_another_prime_tab_in_front_is_not_taken_for_the_new_one(self):
        # Brave already shows another Prime title: its title says Prime Video at once, so
        # the address decides (else that title would be played and learned as this one).
        old = "primevideo.com/dp/amzn1.dv.gti.0ld0ld00-0000-0000-0000-000000000000"
        links = temp_links(self)
        play = line("Play", 200, 400)
        d = FakeDesk(url=old, screens={"search": self.results(), "details": [play]})
        d.on_open = lambda desk, url: desk.at(1.0, url=bare(url))

        def clicked(desk, x, y):
            if sf.page("prime", desk.url_now).kind == "search":
                desk.at(0.5, url=DETAILS)
            else:
                desk.at(1.0, sessions=[ON])
        d.on_click = clicked
        self.assertIsNone(sf.play_title("prime", self.TITLE, d.open, d=d, links=links))
        self.assertEqual(links.get("prime", self.TITLE), DETAILS_CLEAN)
        self.assertGreaterEqual(d.t - d.start, 1.0)

    def test_learned_link_waits_for_its_own_address(self):
        old = "primevideo.com/dp/amzn1.dv.gti.0ld0ld00-0000-0000-0000-000000000000"
        links = temp_links(self, {"prime": {"Reacher": DETAILS_CLEAN}})
        d = FakeDesk(url=old)
        d.on_open = lambda desk, url: (desk.at(0.8, url=bare(url)),
                                       desk.at(2.0, sessions=[ON]))
        self.assertIsNone(sf.play_title("prime", "Reacher", d.open, d=d, links=links))
        self.assertEqual(d.clicks, [])

    def test_the_opened_page_never_shows(self):
        old = "primevideo.com/dp/amzn1.dv.gti.0ld0ld00-0000-0000-0000-000000000000"
        links = temp_links(self)
        d = FakeDesk(url=old, screens={"details": [line("Play", 200, 400)]})
        got = sf.play_title("prime", self.TITLE, d.open, d=d, links=links)
        self.assertIn("Pick it there", got)
        self.assertEqual((d.clicks, links.data), ([], {}))

    def test_a_sounding_tab_with_no_player_listed_is_paused_by_its_key_first(self):
        links = temp_links(self, {"prime": {"Reacher": DETAILS_CLEAN}})
        d = FakeDesk(mark=True)
        d.on_open = lambda desk, url: (setattr(desk, "url_now", bare(url)),
                                       desk.at(3.0, sessions=[ON]))
        self.assertIsNone(sf.play_title("prime", "Reacher", d.open, d=d, links=links))
        self.assertIn(("pause_tab", "prime"), d.events)
        # The old tab's lingering mark was not taken for the new title playing.
        self.assertGreaterEqual(d.t - d.start, 3.0)

    def test_page_never_came_up(self):
        d = self.desk(site_hwnd=None)
        got = sf.play_title("prime", self.TITLE, d.open, d=d, links=temp_links(self))
        self.assertIn("Pick it there", got)

    def test_search_only_opens_results(self):
        d = self.desk()
        self.assertIsNone(sf.search("hotstar", "Aspirants", d.open))
        self.assertEqual(d.opened, ["https://www.hotstar.com/in/explore?search_query=Aspirants"])


class LinksTest(unittest.TestCase):
    def test_store(self):
        links = temp_links(self)
        links.put("prime", "Hunger Games Catching Fire", DETAILS_CLEAN)
        links.put("prime", "Panchayat Season 2 Episode 3", DETAILS_CLEAN)     # an episode
        again = sf.Links(links.path)
        again.load()
        self.assertEqual(again.get("prime", "hunger games: catching fire"), DETAILS_CLEAN)
        self.assertEqual(again.get("prime", "Hunger Games Catching Fir"), DETAILS_CLEAN)
        self.assertIsNone(again.get("prime", "Panchayat Season 2 Episode 3"))
        self.assertIsNone(again.get("hotstar", "Hunger Games Catching Fire"))
        self.assertIsNone(again.get("prime", "Reacher"))

    def test_learning_off_and_a_bad_file(self):
        links = temp_links(self)
        links.learn = False
        links.put("prime", "Reacher", DETAILS_CLEAN)
        self.assertIsNone(links.get("prime", "Reacher"))
        links.path.write_text("{not json", encoding="utf-8")
        links.load()
        self.assertEqual(links.data, {})

    def test_link_notes(self):
        seen = iter(["primevideo.com/search/ref=x?phrase=a", DETAILS, DETAILS, WATCH])
        notes = sf.LinkNotes("prime", read=lambda hwnd: next(seen), ok=lambda hwnd: True)
        for _ in range(4):
            self.assertTrue(notes(5))
        self.assertEqual(notes.details, [DETAILS_CLEAN])


class SessionSiteTest(unittest.TestCase):
    def test_sessions(self):
        self.assertEqual(sf._session_site(ON), "prime")
        yt = Session("Brave", "Playing", "Invincible Season 5 - Official Teaser | Prime Video",
                     "Prime Video")
        self.assertIsNone(sf._session_site(yt))                      # a YouTube video
        self.assertIsNone(sf._session_site(Session("Spotify.exe", "Playing", "Prime Video")))
        hs = Session("Brave", "Paused", "The Night Manager | JioHotstar")
        self.assertEqual(sf._session_site(hs), "hotstar")


class PlanTest(unittest.TestCase):
    class Tools:
        cancel = None

        def __init__(self):
            self.browsed, self.full = [], []

        def _browse(self, url, title=None):
            self.browsed.append(url)

        def _then_full_screen(self, run, site="netflix"):
            def wrapped():
                out = run()
                if out is None:
                    self.full.append(site)
                return out
            return wrapped

    def test_labels_and_full_screen_only_after_a_start(self):
        t = self.Tools()
        p = sf.build_plan(t, "prime", "search", "Reacher")
        self.assertEqual(p.label, "Prime Video  ·  search Reacher")
        self.assertIsNone(p.run())
        self.assertEqual((t.browsed, t.full), ([sf.search_url("prime", "Reacher")], []))
        with mock.patch.object(sf, "play_title", return_value=None) as pt:
            p = sf.build_plan(t, "hotstar", "play", "Aspirants")
            self.assertEqual(p.label, "▶  JioHotstar  ·  Aspirants")
            self.assertIsNone(p.run())
            self.assertEqual(t.full, ["hotstar"])
            self.assertEqual(pt.call_args[0][:2], ("hotstar", "Aspirants"))
            sf.build_plan(t, "prime", "open", "Reacher").run()
            self.assertEqual(t.full, ["hotstar"])                     # open: no full screen
            self.assertEqual(pt.call_args[1]["then"], "open")
        with mock.patch.object(sf, "resume", return_value=tools.Question("Which show or film?")):
            out = sf.build_plan(t, "prime", "resume").run()
            self.assertIsInstance(out, tools.Question)
            self.assertEqual(t.full, ["hotstar"])
        with mock.patch.object(sf, "resume", return_value=None):
            sf.build_plan(t, "prime", "play", "").run()               # no title: resume
            self.assertEqual(t.full, ["hotstar", "prime video"])
        with self.assertRaises(tools.ToolError):
            sf.build_plan(t, "prime", "search", "")
        with self.assertRaises(tools.ToolError):
            sf.build_plan(t, "netflix", "play", "Dark")

    def test_the_answer_to_which_show_plays_it(self):
        t = self.Tools()
        on_answer = sf._answerer(t, "prime")
        with mock.patch.object(sf, "play_title", return_value=None) as pt:
            self.assertEqual(on_answer("Hunger Games"), "")
            self.assertEqual(pt.call_args[0][:2], ("prime", "Hunger Games"))
            self.assertEqual(t.full, ["prime video"])
            self.assertIsNone(on_answer("pause the music"))          # a new command
            self.assertEqual(on_answer("never mind"), "")
            self.assertEqual(pt.call_count, 1)

    def test_feature_plan_needs_its_tools(self):
        with mock.patch.object(sf, "_TOOLS", None):
            p = sf.plan("streaming", {"site": "prime", "op": "play", "title": "Reacher"})
            self.assertIn("aren't set up yet", p.run())
        self.assertIsNone(sf.plan("youtube_play", {}))
        t = self.Tools()
        with mock.patch.object(sf, "_TOOLS", t):
            p = sf.plan("streaming", {"site": "prime", "op": "search", "title": "Reacher"})
            p.run()
            self.assertEqual(t.browsed, [sf.search_url("prime", "Reacher")])

    def test_tools_play_with_nothing_listed_comes_here(self):
        me = SimpleNamespace()
        with mock.patch.object(sf, "resume_plan", return_value="PLAN") as rp:
            self.assertEqual(tools.Tools._open_to_play(me, "Prime Video"), "PLAN")
            self.assertEqual(rp.call_args[0], (me, "prime"))
            self.assertEqual(tools.Tools._open_to_play(me, "hotstar"), "PLAN")
            self.assertEqual(rp.call_args[0], (me, "hotstar"))
        out = tools.Tools._open_to_play(me, "zune")
        self.assertEqual(out.run(), "Zune isn't open.")


class RouterTest(unittest.TestCase):
    def test_wired_into_the_feature_lane_and_the_catalog(self):
        self.assertIn("streaming_flow", extras.MODULES)
        self.assertLess(extras.MODULES.index("streaming_flow"), extras.MODULES.index("fastlane"))
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.streaming_flow"], sf.ACTIONS)
        cards = [e for e in catalog.entries("videos") if e["action"] == "streaming"]
        self.assertGreaterEqual(len(cards), 3)
        text = " ".join(str(c) for c in cards)
        self.assertNotIn(chr(0x2014), text)                           # no em dash

    def test_modules_before_it_leave_these_words(self):
        # The typer leaves a site-named "type X on Prime Video"; nothing else takes ours.
        words = ["play Hunger Games on Prime Video", "search Prime Video for Reacher",
                 "open Aspirants on Hotstar", "Type Reacher on Prime Video",
                 "prime video pe Mirzapur chalao"]
        for name in extras.MODULES[:extras.MODULES.index("streaming_flow")]:
            mod = extras._load(name)
            if mod is None or not hasattr(mod, "match"):
                continue
            on = mock.patch.object(mod, "_on", True) if hasattr(mod, "_on") else \
                mock.patch.object(extras, "_on", extras._on)
            with on:
                for w in words:
                    try:
                        got = mod.match(w, None)
                    except Exception:
                        got = None
                    self.assertFalse(got, (name, w, got))

    def test_route_through_extras(self):
        with mock.patch.object(extras, "_on", True):
            got = extras.match("Play Hunger Games Catching Fire on Prime Video.",
                               "Play Hunger Games Catching Fire on Prime Video")
        self.assertEqual(got, ("streaming", {"site": "prime", "op": "play",
                                             "title": "Hunger Games Catching Fire"}))


if __name__ == "__main__":
    unittest.main()
