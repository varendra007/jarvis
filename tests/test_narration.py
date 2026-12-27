import unittest
from unittest import mock

from jarvis import secretary
from jarvis.engines import Claude, Options
from jarvis.session import Session
from jarvis.speech import gist

from support import FakeSession, arguments


def mode_of(argv):
    return argv[argv.index("--permission-mode") + 1]


class NarrationTests(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession()
        self.addCleanup(self.session.close)
        self.session.finish_speaking()
        self.agent = self.session.fleet.focused
        self.session.send_prompt(self.agent, "fix the tests", voice=True)
        self.session.audio_messages.clear()

    def note(self, text):
        self.session.on_engine("delta", text, self.agent)
        self.session.on_engine("segment", None, self.agent)

    def work(self):
        self.session.on_engine("activity", "Bash", self.agent)

    def test_progress_note_is_spoken_once_work_follows(self):
        self.note("I'll look at the tests first.")
        self.assertEqual(self.session.spoken(), [])
        self.work()
        self.assertEqual(self.session.spoken(), ["I'll look at the tests first."])

    def test_final_answer_is_not_narrated_twice(self):
        self.note("All the tests pass.")
        self.session.on_engine("done", None, self.agent)
        self.assertEqual(self.session.spoken(), ["All the tests pass."])

    def test_only_the_newest_note_waits(self):
        for text in ("First step.", "Second step.", "Third step."):
            self.note(text)
            self.work()
        self.session.finish_speaking()
        self.assertEqual(self.session.spoken(), ["First step.", "Third step."])

    def test_a_permission_question_drops_the_note(self):
        self.note("I'll delete the old build.")
        self.work()
        self.agent.engine.permission("1", {"subtype": "can_use_tool", "tool_name": "Bash",
                                           "input": {"command": "rm -r build"}})
        self.session.finish_speaking()
        self.assertEqual(self.session.spoken()[1:], ["Can I run the command shown in the terminal?"])

    def test_silenced_turn_stays_quiet(self):
        self.session.silence_reply()
        self.note("Still going.")
        self.work()
        self.assertEqual(self.session.spoken(), [])

    def test_gist_keeps_whole_sentences_and_skips_code(self):
        self.assertEqual(gist("Running it now.\n\n```\nrm -r build\n```"), "Running it now.")
        self.assertEqual(gist("One two three. " + "word " * 80, limit=40), "One two three.")
        self.assertEqual(gist("```\ncode\n```"), "")


class PermissionModeTests(unittest.TestCase):
    def launched(self, role="solo", options=None, **overrides):
        session = FakeSession(arguments(**overrides))
        self.addCleanup(session.close)
        agent = session.fleet.focused
        agent.role, agent.options = role, options
        with mock.patch.object(Claude, "start"):
            Session.launch(session, agent)
        return mode_of(agent.engine.arguments())

    def test_auto_by_default_and_overridable(self):
        self.assertEqual(mode_of(Claude(".", None, Options()).arguments()), "auto")
        self.assertEqual(self.launched(), "auto")
        self.assertEqual(self.launched(permission_mode="manual"), "manual")

    def test_secretary_is_never_put_in_auto(self):
        self.assertEqual(self.launched(role="secretary", options=secretary.options()), "manual")
