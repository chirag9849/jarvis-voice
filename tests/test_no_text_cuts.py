"""2026-11-18 19:32 (owner: "Text is still cutting out after 3, 4 lines. Can you see why?
Have you not fixed it yet?"): the box grew, but the text was cut before it got there:
every string from Claude at 200 characters (tools.validate), the screen agent's last
sentence at 160, its step lines and the "On screen" label at 48 with an ellipsis, Wispr's
copied text at 60, video titles at 50-60. No real windows, screen or Claude."""
import unittest

from jarvis import agent, tools

LONG = ("Your next meeting is the design review at four, then the call with the Mumbai team "
        "at six, and after that you asked me to remind you about the project report, which "
        "is due tomorrow morning before ten, so you might want to start on it tonight after "
        "dinner if you can find an hour.")


class NoCutsTest(unittest.TestCase):
    def test_answers_and_questions_keep_every_word(self):
        self.assertGreater(len(LONG), 200)
        self.assertEqual(tools.validate("answer", {"text": LONG})["text"], LONG)
        q = LONG + " Which one should I open first?"
        self.assertEqual(tools.validate("ask", {"question": q})["question"], q)

    def test_screen_goal_and_message_keep_their_words(self):
        goal = "In WhatsApp " + LONG
        out = tools.validate("screen_task", {"goal": goal, "message": LONG[:290], "to": "Mom"})
        self.assertEqual(out["goal"], goal)
        self.assertEqual(out["message"], LONG[:290])

    def test_the_agents_last_sentence_is_whole(self):
        said = ("The chat for \"Asha Rao\" is open. WhatsApp's search returned that spelling, "
                "not \"Asha Rao\", so please confirm it's the right contact. I didn't type or "
                "send anything in it.")
        self.assertGreater(len(said), 160)
        self.assertEqual(agent.parse_final("DONE: " + said), ("DONE", said))

    def test_the_on_screen_label_is_whole(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {}, "agent": {}}
        goal = "Open the YouTube settings menu and turn on the stable volume option for me"
        plan = t.plan("screen_task", {"goal": goal, "app": "youtube"})
        self.assertEqual(plan.label, f"On screen  ·  {goal}")
        self.assertNotIn("…", plan.label)


if __name__ == "__main__":
    unittest.main()
