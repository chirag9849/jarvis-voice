"""Control mode, 22 Dec 2026, a day of ordinary use: what goes on after a mail was read (notes, reminders, a site
he names), orders that point at a row of the mail list, "don't save" to Jarvis's own question, and a list of
buttons that Claude asked for without saying what comes after. Fakes only."""
import unittest

from jarvis import control_allow as allow, control_meant as meant
from jarvis.control_parts import Done, Said, Step
from test_control_talk import TalkBase

DAY = {
    "windows": [{"id": "w1", "exe": "brave.exe", "title": "Inbox (3) - Gmail - Brave", "front": True},
                {"id": "w2", "exe": "WINWORD.EXE", "title": "Cover letter.docx - Word", "saved": False},
                {"id": "w3", "exe": "notepad.exe", "title": "list.txt - Notepad"}],
    "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail.com", "title": "Inbox (3)", "showing": True},
             {"id": "t2", "win": "w1", "pos": 2, "site": "economictimes.com", "title": "Rates stay as they are"}],
    "pages": {"t1": "Inbox\n1 HDFC Bank: Your December statement\n2 Placement Office: Interview slot 24 Dec 11:00",
              "t2": "Rates stay as they are\nBank shares rose.", "w2": "Dear Hiring Manager,", "w3": "milk"},
    "elements": {"t1": [{"id": "e10", "label": "HDFC Bank: Your December statement", "role": "row"},
                        {"id": "e11", "label": "Placement Office: Interview slot 24 Dec 11:00", "role": "row"},
                        {"id": "e12", "label": "Delete"}],
                 "t2": [{"id": "e20", "label": "Accept all cookies"}, {"id": "e21", "label": "Bank shares rose", "role": "link"}]}}


class Day(TalkBase):
    scene = DAY


class RowsOfTheList(Day):
    def test_what_points_at_a_row(self):
        for t in ("star the placement one", "snooze the bank one", "delete the bank one", "pin the first one", "open the latest",
                  "archive the mail", "bank wala star karo", "pehla wala delete kar do"):
            self.assertEqual(meant.reads(Said(t), kind="mail"), meant.YES, t)

    def test_what_does_not(self):
        for t in ("close the bank one", "play the first one", "open the first tab", "open the latest excel file",
                  "delete the second file", "switch to the other one", "excel wala save karo", "netflix wala chala do"):
            self.assertNotEqual(meant.reads(Said(t), kind="mail"), meant.YES, t)
        self.assertNotEqual(meant.reads(Said("star the placement one"), kind="bank"), meant.YES)

class DontSave(Day):
    ASKED = 'Word "Cover letter.docx" is still open with unsaved work. Save it, or close it without saving?'
    LINE = "Close Cover letter.docx in Word without saving? If you press don't save, what isn't saved is lost"

    def test_the_question_reads_well(self):
        got = allow.shown_line(Done(False, "", ask=self.LINE, step=Step("B", self.LINE)))
        self.assertEqual(got, "Close Cover letter.docx in Word without saving? Then what isn't saved is lost; to keep it, say \"save it\"")


del Day, TalkBase

if __name__ == "__main__":
    unittest.main()
