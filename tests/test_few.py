"""What is put to you: deleting, and taking the keyboard and mouse. Everything else goes ahead."""

import json
import unittest
from pathlib import Path

from jarvis.engines import Approval, Questions
from jarvis.gate import Action
from jarvis.session import Session

from support import FakeSession, arguments, folder
from test_pair import git


class Few(unittest.TestCase):
    def setUp(self):
        self.project = folder(self)
        (self.project / "old.txt").write_text("keep")
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.few = True
        self.agent = self.session.conductor.spawn(self.project, engine="claude")
        self.session.finish_speaking()
        self.answers = []

    def ask(self, title, details="", **more):
        self.answers.clear()
        self.session.on_engine("approval", Approval(1, title, details, self.answers.append, "May I?", **more), self.agent)
        waiting = len(self.session.requests)
        self.session.requests.clear()
        return waiting

    def test_ordinary_work_is_never_asked_about(self):
        for title, details in (
                ("Run a command", "git push origin main"), ("Run a command", "npm publish"), ("Run a command", "make test"),
                ("Run a command", "sudo ls"), ("Network access", "https access to example.com"), ("Grant permissions", "{}"),
                ("Use WebFetch", "{}"), ("Use mcp__claude_ai_Gmail__send_message", "{}"), ("Change files", "a.py")):
            self.assertEqual(self.ask(title, details), 0, title)
            self.assertEqual(self.answers, [True], (title, details))
        self.assertTrue(any("Went ahead · Run a command: git push" in text for _, text in self.agent.notes))
        self.assertEqual(self.session.spoken()[1:], [])

    def test_losing_something_is(self):
        for title, details, more in (
                ("Run a command", "rm old.txt", {}), ("Run a command", "git push --force", {}),
                ("Run a command", "kubectl delete pod x", {}), ("Use mcp__x__delete_event", "{}", {}),
                ("Use Write", json.dumps({"file_path": "old.txt", "content": ""}), {}),
                ("Use Bash", "anything", {"destructive": True})):
            self.assertEqual(self.ask(title, details, **more), 1, (title, details))
            self.assertEqual(self.answers, [])

    def test_your_own_rules_and_questions_still_reach_you(self):
        self.assertEqual(self.ask("Use Bash", "make test", always=True), 1)
        self.agent.engine.permission("2", {"subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "make"},
                                           "decision_reason_type": "rule"})
        self.assertEqual(len(self.session.requests), 1)
        self.session.requests.clear()
        self.session.on_engine("question", Questions(3, [{"question": "Which?"}], self.answers.append), self.agent)
        self.assertEqual(len(self.session.requests), 1)

    def test_what_cannot_be_allowed_is_declined_without_a_word(self):
        self.assertEqual(self.ask("Run a command", "", can_allow=False), 0)
        self.assertEqual(self.answers, [False])

    def test_manual_mode_still_asks_about_everything(self):
        self.session.args.permission_mode = "manual"
        self.assertTrue(Session.asks_everything(self.session))
        self.session.args.permission_mode = "auto"
        self.assertFalse(Session.asks_everything(self.session))

    def test_a_merge_goes_ahead_and_deleting_a_copy_waits(self):
        root = folder(self)
        (root / "app.py").write_text("value = 1\n")
        for command in (("init", "-q"), ("config", "user.name", "t"), ("config", "user.email", "t@example.com"),
                        ("add", "."), ("commit", "-qm", "start")):
            git(root, *command)
        self.session.conductor.spawn(root)
        copy = self.session.conductor.spawn(root)
        Path(copy.cwd, "new.py").write_text("NEW = 1\n")
        self.session.conductor.merge(copy.name)
        self.assertFalse(self.session.requests)
        self.assertTrue((root / "new.py").is_file())
        other = self.session.conductor.spawn(root)
        work = Path(other.cwd, "more.py")
        work.write_text("MORE = 1\n")
        self.session.conductor.discard(other.name)
        self.assertEqual(len(self.session.requests), 1)
        self.assertTrue(work.is_file())

    def test_buying_goes_ahead_only_when_you_asked_for_it(self):
        shop = {"app": "Safari", "bundle": "com.apple.Safari", "url": "https://shop.example/"}
        gate = self.session.gate
        gate.own = {"com.example.host"}
        self.assertTrue(gate.check(Action("click", label="Place order", **shop)).ask)
        self.session.brain.recent.append("order the blue one")
        self.assertEqual(gate.check(Action("click", label="Place order", **shop)).ask, "")
        self.assertTrue(gate.check(Action("click", label="Allow", **shop)).ask)
        self.assertTrue(gate.check(Action("click", label="Delete", **shop)).ask)


if __name__ == "__main__":
    unittest.main()
