import unittest
from datetime import time as clock
from pathlib import Path

from jarvis.mind import in_hours
from jarvis.watch import Watcher, think_command, tidy
from jarvis.workspaces import git

from support import FakeSession, arguments, folder
from test_workspaces import repository


class Thoughts(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.mind = self.session.mind
        self.mind.watcher = None
        self.session.finish_speaking()
        self.brain = self.session.fleet.primary

    def thought(self, remark, action="", generation=None):
        self.mind.received((self.mind.generation if generation is None else generation, (remark, action)))

    def propose(self):
        self.thought("The build is broken.", "Start an agent to look")
        self.mind.update()
        self.session.finish_speaking()

    def prompts(self):
        return [message["message"]["content"][0]["text"] for message in self.session.sent[self.brain.id]
                if message["type"] == "user"]

    def test_the_thinker_cannot_use_any_tool(self):
        command = think_command()
        self.assertEqual(command[command.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", command)
        self.assertEqual(command[command.index("--setting-sources") + 1], "")

    def test_the_question_is_not_asked_twice(self):
        self.assertEqual(tidy({"remark": "Broken.", "action": "Should I open the file?"}), ("Broken.", "open the file"))

    def test_a_proposal_does_nothing_until_you_say_yes(self):
        self.propose()
        self.assertEqual(self.session.spoken()[-1], "The build is broken. Should I start an agent to look?")
        self.assertEqual(self.prompts(), [])
        self.assertEqual(self.session.capture_mode, "approval")
        self.session.utterance("Jarvis, yes go ahead", confidence=0.95)
        self.assertIn("go ahead and Start an agent to look", self.prompts()[-1])

    def test_no_and_unrelated_speech_never_reach_the_brain(self):
        self.propose()
        self.session.utterance("yeah the meeting is tomorrow", confidence=0.95)
        self.session.utterance("yes", confidence=0.3)
        self.assertEqual(self.prompts(), [])
        self.session.utterance("no thanks", confidence=0.95)
        self.assertEqual(self.prompts(), [])
        self.assertIsNone(self.mind.proposal)

    def test_an_expired_proposal_cannot_be_accepted(self):
        self.propose()
        self.mind.proposal_until = float("-inf")
        self.mind.update()
        self.session.utterance("yes", confidence=0.95)
        self.assertEqual(self.prompts(), [])

    def test_thoughts_wait_for_a_free_moment_and_respect_quiet(self):
        self.session.listen_key()
        spoken = len(self.session.spoken())
        self.thought("Something.")
        self.mind.update()
        self.assertEqual(len(self.session.spoken()), spoken)
        self.session.listening = False
        self.session.input("be quiet")
        self.session.finish_speaking()
        spoken = len(self.session.spoken())
        self.mind.update()
        self.assertEqual(len(self.session.spoken()), spoken)
        self.session.input("you can speak")
        self.session.finish_speaking()
        self.mind.update()
        self.assertEqual(self.session.spoken()[-1], "Something.")

    def test_a_thought_formed_before_an_approval_was_answered_is_dropped(self):
        before = self.mind.generation
        self.session.conductor.confirm(("merge", "x"), "Merge Orion into main", "", "May I?", lambda: "Merged.")
        self.session.decide(False)
        self.session.conductor.confirm(("merge", "y"), "Merge Orion into main", "", "May I?", lambda: "Merged.")
        self.session.front_changed_at = float("-inf")
        self.session.decide(True)
        self.thought("Orion's work could be lost.", "Copy it over", generation=before)
        self.assertIsNone(self.mind.held)

    def test_the_brain_is_told_what_happened_and_what_is_still_running(self):
        self.session.conductor.confirm(("merge", "x"), "Merge Orion into main", "", "May I?", lambda: "Merged.")
        self.assertIn("Approvals waiting now: Merge Orion into main", self.session.brain.context())
        self.session.front_changed_at = float("-inf")
        self.session.decide(True)
        context = self.session.brain.context()
        self.assertIn("You approved: Merge Orion into main. Merged.", context)
        self.assertIn("Approvals waiting now: none", context)
        self.assertIn("Agents running now: none", context)

    def test_briefing_covers_agents_observations_and_tasks(self):
        self.session.memory.add_task("renew the certificate")
        self.session.conductor.spawn(folder(self), "write docs")
        self.session.input("brief me")
        text = self.brain.notes[-1][1]
        self.assertIn("Atlas", text)
        self.assertIn("renew the certificate", text)

    def test_quiet_hours_may_cross_midnight(self):
        self.assertTrue(in_hours("22:00-08:00", clock(23, 0)))
        self.assertTrue(in_hours("22:00-08:00", clock(7, 59)))
        self.assertFalse(in_hours("22:00-08:00", clock(12, 0)))
        self.assertFalse(in_hours("", clock(12, 0)))


class Watching(unittest.TestCase):
    def test_only_changes_are_news_and_tests_run_when_code_changes(self):
        root = repository(self)
        counter = folder(self) / "runs"
        script = f"import pathlib,sys; p=pathlib.Path({str(counter)!r}); p.write_text(p.read_text()+'x' if p.exists() else 'x'); sys.exit('boom' if 'two' in pathlib.Path('app.py').read_text() else 0)"
        import shlex
        import sys
        entry = {"path": str(root), "test": f"{shlex.quote(sys.executable)} -c {shlex.quote(script)}"}
        watcher = Watcher(lambda: {"demo": entry}, lambda news: None)
        self.assertEqual(watcher.poll(), [])
        self.assertEqual(watcher.poll(), [])
        self.assertEqual(counter.read_text(), "x")
        (root / "app.py").write_text("print('two')\n")
        news = watcher.poll()
        self.assertIn("demo has 1 uncommitted file", news)
        self.assertTrue(any("tests are failing" in item and "boom" in item for item in news))
        self.assertEqual(watcher.poll(), [])
        git(root, "checkout", "--", "app.py")
        self.assertEqual(watcher.poll(), ["demo tests pass again"])


if __name__ == "__main__":
    unittest.main()
