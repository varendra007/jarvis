"""Speech that was not meant for Jarvis must never approve anything or answer a question."""

import unittest
from pathlib import Path

from jarvis.engines import Approval, Questions

from support import FakeSession, arguments, folder
from test_workspaces import repository

# What a call, a video or a person nearby might say while something is waiting.
OVERHEARD = ("okay", "Okay.", "yeah", "yes", "sure", "ok", "yep", "go ahead", "approve", "do it",
             "sounds good", "yeah, go ahead", "okay, sure", "that works", "proceed")


class Base(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self), home=folder(self)))
        self.decisions = []

    def hear(self, text, confidence=0.95):
        """A clearly recognised utterance, well after Jarvis stopped talking."""
        self.session.finish_speaking()
        self.session.utterance(text, confidence=confidence)

    def approval(self, title="Run a command", details="make test"):
        self.session.on_engine("approval", Approval(1, title, details, self.decisions.append, "Can I run it?"))


class Overheard(Base):
    def test_overheard_words_do_not_approve(self):
        self.approval()
        for phrase in OVERHEARD:
            self.hear(phrase)
            self.assertEqual(self.decisions, [], phrase)
        self.assertEqual(len(self.session.requests), 1)

    def test_overheard_speech_does_not_answer_a_question(self):
        answers = []
        self.session.on_engine("question", Questions(
            2, [{"question": "Delete the old data?", "options": [{"label": "Yes"}, {"label": "No"}]}],
            answers.append))
        for phrase, confidence in (("yes", 0.95), ("okay", 0.95), ("no", 0.95), ("see you on Monday", 0.95),
                                   ("Jarvis, yes", 0.3)):
            self.hear(phrase, confidence)
            self.assertEqual(answers, [], phrase)
        self.assertEqual(len(self.session.requests), 1)

    def test_an_overheard_okay_does_not_accept_a_proposal(self):
        self.session.mind.proposal = {"remark": "Tests fail.", "action": "fix them"}
        self.session.mind.proposal_until = float("inf")
        self.session.capture()
        for window_open in (False, True):  # Also inside the follow-up window after a reply.
            self.session.listening = window_open
            for phrase in OVERHEARD:
                self.hear(phrase)
                self.assertFalse(self.session.busy, phrase)
        self.assertIsNotNone(self.session.mind.proposal)


class Addressed(Base):
    def test_saying_jarvis_first_approves(self):
        for phrase in ("Jarvis, approve", "Hey Jarvis, go ahead", "Hello Jarvis, approve it.",
                       "Jarvis yes, go ahead", "Jarvis, please proceed", "Hey Javis, allow it"):
            self.setUp()
            self.approval()
            self.hear(phrase)
            self.assertEqual(self.decisions, [True], phrase)

    def test_a_vague_reply_is_not_enough_even_with_the_name(self):
        self.approval()
        for phrase in ("Jarvis, yes", "Jarvis, okay", "Jarvis, sounds good", "Hey Jarvis", "Jarvis, not yet",
                       "Jarvis, go ahead and tell me about it first", "I told Jarvis approve", "approve, Jarvis said"):
            self.hear(phrase)
            self.assertEqual(self.decisions, [], phrase)

    def test_declining_stays_easy(self):
        for phrase in ("no", "don't run it", "Jarvis, decline", "Hey Jarvis, no"):
            self.setUp()
            self.approval()
            self.hear(phrase)
            self.assertEqual(self.decisions, [False], phrase)

    def test_the_keyboard_still_approves(self):
        for press in (lambda: self.session.decide(True), lambda: self.session.input("yes"),
                      lambda: self.session.input("/approve")):
            self.setUp()
            self.approval("Run a command", "rm -rf build")
            press()
            self.assertEqual(self.decisions, [True])

    def test_an_addressed_answer_reaches_the_question_without_the_name(self):
        answers = []
        self.session.on_engine("question", Questions(
            2, [{"question": "Which format?", "options": [{"label": "Plain text"}]},
                {"question": "Which folder?"}], answers.append))
        self.hear("Jarvis, plain text")
        self.hear("Hey Jarvis, the billing one")
        self.assertEqual(answers, [["Plain text", "the billing one"]])

    def test_an_addressed_reply_accepts_a_proposal(self):
        self.session.mind.proposal = {"remark": "Tests fail.", "action": "fix them"}
        self.session.mind.proposal_until = float("inf")
        self.hear("Jarvis, go ahead")
        self.assertTrue(self.session.busy)


class Guidance(Base):
    def test_a_short_reply_is_told_how_to_approve_once(self):
        self.approval()
        for phrase in ("see you on Monday", "okay", "yeah", "sure"):
            self.hear(phrase)
        reminders = [text for text in self.session.spoken() if "Jarvis, approve" in text]
        self.assertEqual(reminders, ["To approve, say: Jarvis, approve."])

    def test_approve_is_answered_with_the_phrase_a_destructive_request_needs(self):
        self.approval(details="rm -rf build")
        self.hear("Jarvis, approve")
        self.assertIn("say: Jarvis, confirm this action.", self.session.spoken()[-1])

    def test_the_screen_says_how_to_answer(self):
        from jarvis.interface import Terminal
        terminal = Terminal.__new__(Terminal)
        terminal.session = self.session
        self.approval()
        self.session.finish_speaking()
        request = self.session.requests[0]
        self.assertIn("Jarvis, approve", terminal.stage_status(request, False, "")[1])


class Destructive(Base):
    def test_destructive_commands_need_the_confirm_phrase(self):
        for details in ("rm -rf build", '{\n  "command": "cd x &&\\nrm notes.txt"\n}', "git push --force origin main",
                        "git reset --hard HEAD~1", "psql -c 'DROP TABLE users'", "kubectl -n prod delete pod web",
                        "aws s3 rm s3://bucket --recursive", "find . -name '*.log' -delete"):
            self.setUp()
            self.approval(details=details)
            for phrase in (*OVERHEARD, "Jarvis, approve", "Hey Jarvis, go ahead", "confirm this action",
                           "Jarvis, confirm"):
                self.hear(phrase)
                self.assertEqual(self.decisions, [], f"{details}: {phrase}")
            self.hear("Jarvis, confirm this action")
            self.assertEqual(self.decisions, [True], details)

    def test_ordinary_requests_need_only_approve(self):
        for title, details in (("Run a command", "python -m unittest"), ("Run a command", "git status"),
                               ("Use Write", '{"file_path": "a.md", "content": "never run rm -rf /"}'),
                               ("Run a command", "npm run format")):
            self.setUp()
            self.approval(title, details)
            self.hear("Jarvis, approve")
            self.assertEqual(self.decisions, [True], details)

    def test_deleting_an_agents_copy_names_the_agent(self):
        root = repository(self)
        self.session.conductor.spawn(root)
        nova = self.session.conductor.spawn(root)
        work = Path(nova.cwd, "new.py")
        work.write_text("NEW = 1\n")
        self.session.input("/discard Nova")
        for phrase in (*OVERHEARD, "Jarvis, approve", "Jarvis, confirm this action", "Jarvis, confirm discard",
                       "Jarvis, confirm discard Atlas", "Jarvis, confirm merge Nova"):
            self.hear(phrase)
            self.assertTrue(work.is_file(), phrase)
        self.assertIn("confirm discard Nova", self.session.spoken()[-1])
        self.hear("Hey Jarvis, confirm discard Nova")
        self.assertFalse(work.exists())


if __name__ == "__main__":
    unittest.main()
