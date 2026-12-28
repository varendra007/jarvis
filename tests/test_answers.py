"""Answering an agent in your own words, without that ever loosening an approval."""

import unittest
from unittest.mock import MagicMock, patch

from jarvis.engines import Approval, Questions
from jarvis.interface import Terminal
from tests.support import FakeSession, arguments, folder


class Base(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.in_background = lambda run: run()
        self.answers, self.decisions = [], []

    def agent(self):
        return self.session.fleet.primary

    def ask(self, *prompts):
        self.session.on_engine("question", Questions(
            len(self.answers), list(prompts), lambda values: self.answers.append(values)), self.agent())
        self.settle()

    def approval(self, destructive=False):
        self.session.on_engine("approval", Approval(
            "a", "Use Bash", "rm -rf build" if destructive else "npm test", self.decisions.append,
            destructive=destructive), self.agent())
        self.settle()

    def settle(self):
        self.session.finish_speaking()
        self.session.front_changed_at = float("-inf")


class StaleDrafts(Base):
    """Words typed for one thing on the Mac never answer what replaced it."""

    def setUp(self):
        super().setUp()
        with patch.object(Terminal, "palette"):  # Colours need a real screen.
            self.terminal = Terminal(MagicMock(), self.session)

    def type(self, text):
        self.terminal.follow()
        for character in text:
            self.terminal.key(character)

    def enter(self):
        self.terminal.follow()
        self.terminal.key("\n")

    def test_a_yes_typed_for_a_question_never_approves_what_replaces_it(self):
        self.ask({"question": "Carry on?"})
        self.type("yes")
        self.session.decide(False)  # Answered elsewhere: the phone, say.
        self.approval(destructive=True)
        self.enter()
        self.enter()
        self.assertEqual(self.decisions, [])
        self.assertEqual(self.terminal.buffer, "")
        self.assertIn("Not sent", self.terminal.notice[1])
        self.type("yes")  # Written for this one, it counts.
        self.enter()
        self.assertEqual(self.decisions, [True])

    def test_a_yes_typed_for_one_approval_never_approves_the_next(self):
        self.approval()
        self.type("yes")
        self.session.decide(False)
        self.approval(destructive=True)
        self.enter()
        self.assertEqual(self.decisions, [False])

    def test_words_set_aside_for_an_approval_come_back_after_it(self):
        self.type("write the docs")
        self.approval()
        self.enter()
        self.assertEqual((self.decisions, self.terminal.buffer), ([], ""))
        self.session.decide(False)
        self.terminal.follow()
        self.assertEqual(self.terminal.buffer, "write the docs")

    def test_a_held_spoken_draft_never_approves(self):
        self.session.review = "yes"
        self.terminal.follow()
        self.approval(destructive=True)
        self.enter()
        self.enter()
        self.assertEqual(self.decisions, [])

    def test_an_answer_begun_before_the_question_changed_takes_a_second_enter(self):
        self.type("use yarn")
        self.ask({"question": "Which tool?"})
        self.enter()
        self.assertEqual((self.answers, self.terminal.buffer), ([], "use yarn"))
        self.enter()
        self.assertEqual(self.answers, [["use yarn"]])


if __name__ == "__main__":
    unittest.main()
