"""The small agent's place in an app of fakes: app.brain.decide (a fake) says what an order no lane takes becomes."""
from types import SimpleNamespace


class FakeSmall:
    _ends = staticmethod(lambda x, tab: "")

    redo = SimpleNamespace(last=None)
    note, model = "", "fake"

    def __init__(self, app):
        self.app = app

    def takes(self, text, meta, pending):
        return self.app.brain.decide(text, None)

    def lets(self, decided, text, meta):
        return decided

    def retry(self, *a, **k):
        return False

    asked = gave_up = retry
