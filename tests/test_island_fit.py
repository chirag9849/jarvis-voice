"""The box never cuts text with "..." (design note): long text first widens the
box to 90% of the screen, then makes it taller; short text keeps today's size. Layout
maths only (no windows, nothing on screen), deterministic."""
import unittest

from jarvis import island

SCREEN_W, SCREEN_H = 1920, 1040          # usable area of one of his 1920 x 1080 screens
LONG = ("You have spent about 41 rupees this month on Claude and 12 on ElevenLabs, the "
        "most on any day was the 14th with 6 rupees, and at this pace the month ends "
        "near 90, well under your 300 limit. ") * 3
SCALES = (1.0, 1.25)
THEMES = ("glass", "sui")


def make(s, theme="glass"):
    margin = round(28 * 0.6 * s)
    return island.Island(s, max_w=SCREEN_W - 2 * margin, theme=theme, screen_w=SCREEN_W,
                         screen_h=SCREEN_H)


def words(lay):
    return " ".join(lay.lines).split()


def all_words(isl, lay, text, theme_state=None):
    """Every word over all pages (one page unless it was far too long)."""
    st = island.State("message", "Jarvis", text)
    return [w for p in range(lay.pages) for w in words(isl.layout(st, p))]


class FitTest(unittest.TestCase):
    def test_short_text_keeps_the_small_size(self):
        for s in SCALES:
            for theme in THEMES:
                isl = make(s, theme)
                lay = isl.layout(island.State("done", "Got it", "Play Sidhe Maut on Spotify",
                                              action="Spotify  Sidhe Maut"))
                self.assertLess(lay.w, isl.max_w)
                self.assertEqual(len(lay.lines), 1)
                # three lines at the small width are still today's box, no wider
                three = isl.layout(island.State("message", "Jarvis", "word " * 20))
                self.assertLessEqual(three.w, isl.max_w)
                self.assertLessEqual(len(three.lines), isl.MAX_LINES)

    def test_long_text_widens_first_up_to_90_percent_then_grows_taller(self):
        for s in SCALES:
            for theme in THEMES:
                isl = make(s, theme)
                w_prev = 0
                for n in (50, 80, 120, 400, 2000):
                    lay = isl.layout(island.State("message", "Jarvis", "word " * n))
                    if lay.f_text.size == isl.f_text.size:     # (a smaller font may trim it)
                        self.assertGreaterEqual(lay.w, w_prev)
                        w_prev = lay.w
                    self.assertLessEqual(lay.w, round(0.9 * SCREEN_W) + 1)
                    if len(lay.lines) > isl.MAX_LINES:
                        # more than three lines only once it is as wide as allowed
                        self.assertGreater(lay.w, 0.85 * SCREEN_W)
                    self.assertEqual(all_words(isl, lay, "word " * n), ["word"] * n)  # all of it
                big = isl.layout(island.State("message", "Jarvis", "word " * 2000))
                self.assertGreater(big.w, 0.85 * SCREEN_W)

    def test_width_grows_before_height(self):
        isl = make(1.25)
        a = isl.layout(island.State("message", "Jarvis", "word " * 30))
        b = isl.layout(island.State("message", "Jarvis", "word " * 60))
        self.assertGreater(b.w, a.w)                      # wider for more words ...
        self.assertEqual(len(a.lines), len(b.lines))      # ... on the same three lines
        self.assertEqual(a.h, b.h)

    def test_no_ellipsis_anywhere(self):
        texts = [LONG, "word " * 3000, "x" * 1200, "a b " * 700, LONG * 4,
                 "A very long question " * 30 + "?"]
        for s in SCALES:
            for theme in THEMES:
                isl = make(s, theme)
                for t in texts:
                    for full in (False, True):
                        st = island.State("message", "Jarvis asks", t,
                                          action="Play something " * 12, full=full)
                        for page in range(3):
                            lay = isl.layout(st, page)
                            for line in lay.lines + lay.action_lines:
                                self.assertNotIn("…", line)
                                self.assertNotIn("...", line)
                        lay = isl.layout(st)
                        if lay.pages == 1:
                            self.assertEqual("".join(" ".join(lay.lines).split()),
                                             "".join(t.split()))

    def test_every_word_of_a_long_action_line_is_shown(self):
        isl = make(1.0)
        act = "YouTube  Think School  the second video on the channel " * 5
        lay = isl.layout(island.State("done", "Got it", "Play it", action=act))
        self.assertEqual(" ".join(lay.action_lines).split(), act.split())

    def test_a_word_wider_than_the_box_is_broken_not_dropped(self):
        isl = make(1.0)
        url = "https://example.com/" + "a" * 3000
        lay = isl.layout(island.State("message", "Jarvis", url))
        self.assertEqual("".join(lay.lines), url)
        f = lay.f_text
        for line in lay.lines:
            self.assertLessEqual(f.getlength(line), lay.w - lay.text_x)

    def test_full_answers_keep_their_line_breaks_and_are_not_cut(self):
        isl = make(1.25)
        text = "\n".join(f"Line {i}: " + "detail " * 6 for i in range(30))
        lay = isl.layout(island.State("message", "Jarvis", text, full=True))
        self.assertTrue(lay.pages > 1 or len(lay.lines) >= 30)
        self.assertEqual(lay.lines[0].split()[0], "Line")

    def test_tall_text_fits_the_screen_height(self):
        for s in SCALES:
            for theme in THEMES:
                isl = make(s, theme)
                for n in (300, 2000, 20000):
                    lay = isl.layout(island.State("message", "Jarvis", "word " * n))
                    self.assertLessEqual(lay.h, round(0.9 * SCREEN_H))
                    self.assertLessEqual(lay.h + 2 * isl.pad, SCREEN_H)

    def test_a_step_smaller_font_before_paging(self):
        isl = make(1.25)
        fits_big = isl.layout(island.State("message", "Jarvis", "word " * 400))
        self.assertEqual(fits_big.pages, 1)
        self.assertEqual(fits_big.f_text.size, isl.f_text.size)      # no shrinking needed
        # a text that only fits one font step smaller
        n = 400
        while True:
            lay = isl.layout(island.State("message", "Jarvis", "word " * n))
            if lay.f_text.size < isl.f_text.size or lay.pages > 1 or n > 20000:
                break
            n += 100
        self.assertTrue(lay.f_text.size < isl.f_text.size)
        # far beyond that: paged, every page the same box, the pages cover all the words
        huge = "word " * 20000
        st = island.State("message", "Jarvis", huge)
        first = isl.layout(st)
        self.assertGreater(first.pages, 1)
        got = []
        for p in range(first.pages):
            lay = isl.layout(st, p)
            self.assertEqual((lay.w, lay.h), (first.w, first.h))
            self.assertIn(f"{p + 1}/{first.pages}", lay.status)
            got += words(lay)
        self.assertEqual(got, ["word"] * 20000)

    def test_both_scalings_use_their_own_pixels(self):
        a, b = make(1.0), make(1.25)
        la = a.layout(island.State("message", "Jarvis", "word " * 200))
        lb = b.layout(island.State("message", "Jarvis", "word " * 200))
        self.assertLessEqual(la.w, 0.9 * SCREEN_W + 1)
        self.assertLessEqual(lb.w, 0.9 * SCREEN_W + 1)
        self.assertGreater(lb.h, la.h)                    # the 125% screen has bigger text

    def test_layout_is_cached_and_stable(self):
        isl = make(1.25)
        st = island.State("message", "Jarvis", LONG)
        self.assertIs(isl.layout(st), isl.layout(st))

    def test_the_listening_wait_mark_is_not_a_cut(self):
        isl = make(1.0)
        lay = isl.layout(island.State("listening", "Listening", ""))
        self.assertEqual(lay.lines, ["…"])


class FrameTest(unittest.TestCase):
    def test_big_frames_draw_in_both_themes(self):
        for theme in THEMES:
            isl = make(1.25, theme)
            st = island.State("message", "Jarvis", LONG * 2)
            lay = isl.layout(st)
            img = isl.frame(st, lay.w, lay.h, 1.0, lay=lay)
            self.assertEqual(img.size, (lay.w + 2 * isl.pad, lay.h + 2 * isl.pad))
            a = img.getchannel("A")
            self.assertEqual(a.getpixel((0, 0)), 0)
            self.assertGreater(a.getpixel((img.width // 2, img.height // 2)), 200)

    def test_small_frames_are_still_full_resolution(self):
        isl = make(1.25)
        st = island.State("message", "Jarvis", "word " * 40)       # a three-line box
        lay = isl.layout(st)
        self.assertEqual(isl._quality(lay.w, lay.h), 1)
        self.assertGreater(isl._quality(1700, 500), 1)


class OverlayGrowTest(unittest.TestCase):
    """The real overlay loop with fakes: the frames grow with the text and never pass the
    screen (nothing is shown on a real screen)."""
    def test_a_long_message_grows_the_window_within_the_screen(self):
        import tempfile
        from pathlib import Path
        from unittest import mock

        from jarvis import overlay
        frames = []
        tmp = tempfile.TemporaryDirectory()
        patches = [mock.patch.object(overlay, "update_layered",
                                     side_effect=lambda h, img, x, y: frames.append(
                                         (img.size, x, y)) or True),
                   mock.patch.object(overlay.user32, "SetWindowPos"),
                   mock.patch.object(overlay.user32, "ShowWindow"),
                   mock.patch.object(overlay, "_settings_file",
                                     return_value=Path(tmp.name) / "s.json"),
                   mock.patch.object(overlay, "screen",
                                     return_value=((0, 0, SCREEN_W, SCREEN_H), 1.25))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        ov = overlay.Overlay({"position": "bottom", "screen": "active", "margin": 28,
                              "opacity": 1.0, "live_glass": False})
        self.addCleanup(ov.root.destroy)

        def pump(n):
            for _ in range(n):
                ov._poll_once()
                ov._tick_once()
        ov.message("Stopped.")
        pump(60)
        small = frames[-1][0]
        ov.message(LONG * 6)
        pump(120)
        big = frames[-1][0]
        self.assertGreater(big[0], small[0] * 3)
        self.assertGreater(big[1], small[1])
        for (w, h), x, y in frames:
            self.assertLessEqual(w, SCREEN_W)
            self.assertLessEqual(h, SCREEN_H)
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
        tmp.cleanup()


class SuiLabelTest(unittest.TestCase):
    """2026-12-25: the words in the white label sat against its top edge."""

    def test_words_sit_in_the_middle_of_the_label(self):
        np = island.np
        for s in (1.0, 1.25, 1.5, 2.0):
            isl = make(s, "sui")
            for st in (island.State("listening", "Listening", "play it"),
                       island.State("message", "Jarvis", "No.", error=True),
                       island.State("answer", "Jarvis", extra={"text": "Three plans."})):
                lay = isl.layout(st)
                img = island.Image.new("RGBA", (lay.w, lay.h))
                if st.mode == "answer":
                    isl._answer_text(img, 0, 0, lay.w, lay.h, lay, False)
                else:
                    isl._sui_text(img, st, 0, 0, lay.w, lay.h, lay)
                px = np.asarray(img).astype(int)
                ys, xs = np.nonzero((px == (240, 243, 250, 255)).all(-1))
                tag = px[ys.min():ys.max() + 1, xs.min():xs.max() + 1, :3]
                # near black, by capital height: a row holding only the apostrophe's thin
                # stroke (Consolas lifts it over the capitals) does not count
                words = np.nonzero((tag.max(-1) < 128).sum(1) > 3 * s)[0]
                above, below = words.min(), len(tag) - 1 - words.max()
                self.assertLessEqual(abs(above - below), 1, (s, st.mode, above, below))
                if st.error:                                          # the triangle too
                    self.assertTrue((tag == island.SUI_WARN_RGB).all(-1).any(), s)


class FallbackFontTest(unittest.TestCase):
    """Without Segoe UI (Linux, Mac, a trimmed Windows) the stand-in font keeps the size
    asked for: before 2026-12-02 it was always Pillow's 10 px default, so previews drew
    tiny text and the fit tests measured the wrong widths."""

    def test_the_stand_in_font_has_the_size_asked_for(self):
        from unittest import mock
        from pathlib import Path
        island.font.cache_clear()
        island.mono_font.cache_clear()
        island.symbol_font.cache_clear()
        try:
            with mock.patch.object(island, "FONTS", Path("/no/fonts/here")):
                for fn in (island.font, island.mono_font, island.symbol_font):
                    f = fn(24)
                    self.assertEqual(getattr(f, "size", None), 24, fn.__name__)
        finally:
            island.font.cache_clear()
            island.mono_font.cache_clear()
            island.symbol_font.cache_clear()

    def test_previews_switch_to_open_fonts_only_off_windows(self):
        # scripts/preview_island.py and scripts/readme_images.py call use_open_fonts().
        from unittest import mock
        from pathlib import Path
        saved = (island.font, island.mono_font, island.symbol_font)
        try:
            with mock.patch.object(island, "FONTS", Path(island.__file__)):   # exists
                self.assertFalse(island.use_open_fonts())
            self.assertIs(island.font, saved[0])
            with mock.patch.object(island, "FONTS", Path("/no/fonts/here")):
                self.assertTrue(island.use_open_fonts())
            for fn in (island.font, island.mono_font, island.symbol_font):
                self.assertEqual(getattr(fn(22), "size", None), 22)
            self.assertIs(island.font(22, "bold"), island.font(22, "bold"))  # cached
        finally:
            island.font, island.mono_font, island.symbol_font = saved


class ReadableTest(unittest.TestCase):
    """2026-12-25: a wrapped message has no lone last word, and failure words can be read."""

    def test_lines_come_out_about_equal(self):
        text = 'Send "On my way" to Asha on WhatsApp? Say yes or no.'
        for theme in THEMES:
            isl = make(1.0, theme)
            lay = isl.layout(island.State("message", "Jarvis asks", text))
            self.assertEqual(len(lay.lines), 2)
            self.assertEqual(" ".join(lay.lines), text)
            self.assertGreater(len(lay.lines[1]), 0.6 * len(lay.lines[0]), lay.lines)

    def test_failure_words_stand_out_on_glass(self):
        def light(c):
            c = [v / 255 for v in c[:3]]
            c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

        isl = make(1.0)
        for behind in ((22, 24, 40), (240, 242, 248)):
            for restricted in (False, True):
                st = island.State("message", "Jarvis", "I couldn't find it.", error=True,
                                  restricted=restricted)
                lay = isl.layout(st)
                m = isl.margin
                bg = island.Image.new("RGB", (lay.w + 2 * m, lay.h + 2 * m), behind)
                col, _, lum = isl._glass(st, lay.w, lay.h, isl.radius(lay.h), 1.5, -1, bg)
                rows = col[lay.text_y:lay.text_y + lay.line_h, lay.text_x:-20].reshape(-1, 3)
                body = sorted(light(c) for c in rows.tolist())[len(rows) // 2]
                a, b = sorted((body, light(island._glass_warn(st, lum > 0.58))))
                self.assertGreaterEqual((b + 0.05) / (a + 0.05), 4.5, (behind, restricted))


if __name__ == "__main__":
    unittest.main()
