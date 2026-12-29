"""A click or a scroll of control mode ends in its result, or says that it did not: the three states, `expect`, the
other ways to press the same thing, hovering, a point on a picture, and scrolling sideways. All on a made-up desk."""
import types
import unittest
import unittest.mock


from jarvis import control_hands as ch

H, L = "HyperlinkControl", "ListItemControl"


def only_real(what):
    """It ignores its accessibility action, and a click with the mouse does `what`."""
    def then(d, c):
        if [x[0] for x in d.log if x[0] in ("press", "click")][-1] == "click":
            what(d, c)
    return then


class TheDesk(unittest.TestCase):
    """The real Desk, with a made-up accessibility tree."""

    def test_a_heading_comes_before_the_same_words_in_a_list_of_contents(self):
        d, went = ch.Desk.__new__(ch.Desk), []
        heads = [types.SimpleNamespace(CurrentName=n) for n in ("Critical reception abroad", "Reception", "Plot")]
        found = types.SimpleNamespace(Length=3, GetElement=heads.__getitem__)
        d._ua = lambda: types.SimpleNamespace(ElementFromHandle=lambda h: types.SimpleNamespace(FindAll=lambda *a: found), CreatePropertyCondition=lambda *a: a)
        d.showing, d.show = lambda e: bool(went), went.append
        d._page_text = lambda hwnd, text: self.fail("it looked at the words")
        self.assertEqual(d.text_at(1, "reception"), "there")
        d.show_text(1, "reception")
        self.assertEqual((went, d.text_at(1, "reception")), ([heads[1]], "showing"))

    def test_a_text_off_to_the_side_does_not_show(self):
        d = ch.Desk.__new__(ch.Desk)
        d.rect, d._heading = lambda hwnd: (0, 0, 1000, 800), lambda hwnd, text: None
        for left, says in ((100, "showing"), (1400, "there"), (-300, "there")):
            d._page_text = lambda hwnd, text: types.SimpleNamespace(GetBoundingRectangles=lambda: (left, 100, 80, 20))
            self.assertEqual(d.text_at(1, "x"), says)


if __name__ == "__main__":
    unittest.main()
