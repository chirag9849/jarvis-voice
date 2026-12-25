"""jarvis.promises: "check promises for <company>" (2026-12-25). Made-up companies, a temp folder and a
fake browser; never his data folder, never a real window."""
from __future__ import annotations

import shutil
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from jarvis import browser, extras, promise_rules as pt, promises
from jarvis.chats import BoxOnly

SAMPLE = Path(__file__).parent / "promises_sample"


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        shutil.copytree(SAMPLE, self.dir / "Kesarwood")
        (self.dir / "Neelgiri Foods").mkdir()
        self.opened = []
        self.tools = types.SimpleNamespace(screen_allowed=True)
        for p in (mock.patch.object(promises, "DIR", self.dir),
                  mock.patch.object(browser, "open_page", lambda exe, url, **kw: self.opened.append(url))):
            p.start()
            self.addCleanup(p.stop)
        promises.enable({}, tools=self.tools, browser="brave.exe")
        self.addCleanup(promises.stop)

    def run_words(self, text):
        return promises.plan(*promises.match(text)).run()


class Phrases(Case):
    def test_each_phrase(self):
        for text in ("check promises for Kesarwood", "Check the promises of Kesarwood.",
                     "promise tracker for kesarwood", "promise report of Kesarwood",
                     "did Kesarwood keep its promises?", "did kesarwood meet their promises",
                     "Kesarwood ke promises check karo", "Hey Jarvis, can you check promises for Kesarwood please"):
            self.assertEqual(promises.match(text), ("promises", {"do": "check", "name": "Kesarwood"}), text)
        self.assertEqual(promises.match("check promises for neelgiri foods")[1]["name"], "Neelgiri Foods")
        for text in ("which companies can you check promises for", "check promises"):
            self.assertEqual(promises.match(text), ("promises", {"do": "list"}), text)
        for card in promises.COMMANDS:
            for text in card["say"]:
                self.assertIsNotNone(promises.match(text), text)

    def test_other_words_are_left_alone(self):
        for text in ("I promise to call", "check promises for Zed Motors", "did Zed Motors keep its promises",
                     "check my email", "did he keep the change", "promise me you will check"):
            self.assertIsNone(promises.match(text), text)

    def test_two_hearings(self):
        said = "check promises for Kesarwood"
        self.assertIsNotNone(promises.match(said, "did Kesarwood keep its promises"))
        self.assertIs(promises.match(said, "check promises for Neelgiri Foods"), False)
        self.assertIsNone(promises.match(said, "how was the pretty account"))

    def test_off(self):
        promises.stop()
        self.assertIsNone(promises.match("check promises for Kesarwood"))

    def test_the_router_reaches_it(self):
        with mock.patch.object(extras, "_on", True):
            self.assertEqual(extras.match("check promises for Kesarwood"),
                             ("promises", {"do": "check", "name": "Kesarwood"}))
        self.assertLess(extras.MODULES.index("promises"), extras.MODULES.index("snippets"))


class Report(Case):
    def test_a_check_writes_and_opens_the_report(self):
        got = self.run_words("check promises for Kesarwood")
        out = self.dir / "Kesarwood" / "report.html"
        self.assertIn("Kesarwood", out.read_text(encoding="utf-8"))
        self.assertEqual(self.opened, [out.as_uri()])
        self.assertIsInstance(got, BoxOnly)
        self.assertNotIn("Kesarwood", str(got))
        c, judged = pt.score(pt.run(self.dir / "Kesarwood", promises.date.today())[0])
        unsure = c["can't tell"]
        self.assertTrue(got.box.startswith(f"Kesarwood: {c['met']} of {judged} due promises met, {c['partly']} partly, "
                                           f"{c['missed']} missed. {c['not due yet']} not due, {unsure} "))
        self.assertIn("Report opened.", got.box)
        self.assertEqual("Small sample." in got.box, judged < pt.MIN_DUE)
        self.assertNotIn("results file", got.box)

    def test_a_bad_line_in_the_results_is_said(self):
        with open(self.dir / "Kesarwood" / "actuals.csv", "a", encoding="utf-8") as f:
            f.write("someday,revenue,1,Rs crore\n")
        self.assertIn("Check the results file, see the report.", self.run_words("check promises for Kesarwood").box)

    def test_screen_not_allowed(self):
        self.tools.screen_allowed = False
        self.assertEqual(self.run_words("check promises for Kesarwood"), promises.AT_PC)
        self.assertFalse((self.dir / "Kesarwood" / "report.html").exists())
        self.assertEqual(self.opened, [])

    def test_empty_folder(self):
        got = self.run_words("check promises for Neelgiri Foods")
        self.assertEqual(got.box, "No transcripts in that folder yet. Put them in data\\promises\\Neelgiri Foods.")
        self.assertNotIn("Neelgiri", str(got))
        self.assertEqual(self.opened, [])

    def test_pdf_or_word_only_names_the_command_and_converts_nothing(self):
        folder = self.dir / "Neelgiri Foods"
        (folder / "2025-05-20 call.pdf").write_bytes(b"%PDF-1.4")
        (folder / "2025-08-12 call.docx").write_bytes(b"PK")
        got = self.run_words("check promises for Neelgiri Foods")
        self.assertIn('markitdown "2025-05-20 call.pdf" -o "2025-05-20 call.md"', got.box)
        self.assertIn("data\\promises\\Neelgiri Foods", got.box)
        self.assertIn("markitdown", str(got))
        self.assertNotIn("Neelgiri", str(got))
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["2025-05-20 call.pdf", "2025-08-12 call.docx"])
        self.assertEqual(self.opened, [])

    def test_old_word_file(self):
        (self.dir / "Neelgiri Foods" / "call.doc").write_bytes(b"x")
        box = self.run_words("check promises for Neelgiri Foods").box
        self.assertIn("save it as .docx first", box)
        self.assertIn('markitdown "call.docx" -o "call.md"', box)

    def test_a_broken_file_gives_the_failure_line_and_logs_no_name(self):
        (self.dir / "Kesarwood" / "actuals.csv").unlink()
        (self.dir / "Kesarwood" / "actuals.csv").mkdir()
        with self.assertLogs("jarvis.promises", "WARNING") as logs:
            self.assertEqual(self.run_words("check promises for Kesarwood"), promises.FAILED)
        self.assertNotIn("Kesarwood", "\n".join(logs.output))
        self.assertEqual(self.opened, [])

    def test_list(self):
        got = self.run_words("check promises")
        self.assertEqual(got.box, "You have: Kesarwood, Neelgiri Foods.")
        self.assertNotIn("Kesarwood", str(got))
        with mock.patch.object(promises, "DIR", self.dir / "nothing"):
            self.assertEqual(self.run_words("check promises"), promises.NONE_YET)


if __name__ == "__main__":
    unittest.main()
