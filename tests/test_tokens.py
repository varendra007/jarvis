import time
import unittest

from support import FakeSession, arguments, folder


class BrainTokens(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        self.cwd = folder(self)
        self.session = self.open()

    def open(self):
        session = FakeSession(arguments(engine=None, brain=True, cwd=self.cwd, home=self.home))
        self.addCleanup(session.close)
        return session

    def ask(self, session, text):
        brain = session.fleet.primary
        session.input(text)
        sent = session.sent[brain.id][-1]["message"]["content"][0]["text"]
        brain.engine.receive({"type": "system", "subtype": "init", "session_id": "brain-1"})
        session.on_engine("delta", f"Answer to {text}", brain)
        session.on_engine("done", None, brain)
        return sent

    def test_only_what_changed_is_sent_again(self):
        first = self.ask(self.session, "one")
        self.assertIn("Launch folder:", first)
        second = self.ask(self.session, "two")
        self.assertNotIn("Launch folder:", second)
        self.assertIn("Approvals waiting now: none", second)
        self.assertIn("unchanged since your last message", second)
        self.session.memory.add_task("Write the docs")
        third = self.ask(self.session, "three")
        self.assertIn("Write the docs", third)
        self.session.memory.finish_task("docs")
        self.assertIn("Open tasks: none", self.ask(self.session, "four"))

    def test_compaction_sends_the_whole_state_again(self):
        self.ask(self.session, "one")
        self.session.fleet.primary.engine.receive({"type": "system", "subtype": "compact_boundary"})
        self.assertIn("Launch folder:", self.ask(self.session, "two"))

    def test_a_recent_small_conversation_is_continued(self):
        self.ask(self.session, "one")
        again = self.open()
        self.assertEqual(again.fleet.primary.options.resume, "brain-1")

    def test_a_stale_or_large_conversation_starts_fresh_with_a_note(self):
        self.ask(self.session, "fix the login bug")
        for change in ({"used": time.time() - 25 * 3600}, {"context": 160_000}):
            memory = self.session.memory
            memory.write("brain.json", {**memory.read("brain.json", {}), "used": time.time(), "context": 0, **change})
            again = self.open()
            self.assertEqual(again.fleet.primary.options.resume, "")
            sent = self.ask(again, "carry on")
            self.assertIn("User: fix the login bug", sent)
            self.assertIn("Answer to fix the login bug", sent)
            self.assertNotIn("previous conversation", self.ask(again, "and then"))
            memory.cache.clear()
            memory.write("brain.json", {"session": "brain-1", "handoff": [["fix the login bug",
                                                                            "Answer to fix the login bug"]]})


class NewTopic(unittest.TestCase):
    def test_unrelated_work_gets_a_new_conversation_under_the_same_name(self):
        session = FakeSession(arguments(cwd=folder(self)))
        old = session.conductor.spawn(folder(self), "fix the tests")
        old.engine.receive({"type": "system", "subtype": "init", "session_id": "first"})
        session.on_engine("done", None, old)
        new = session.conductor.renew(old, "write the docs")
        self.assertEqual((new.name, new.cwd, new.task), (old.name, old.cwd, "write the docs"))
        self.assertNotIn("--resume", new.engine.arguments())
        self.assertEqual(session.fleet.workers(), [new])
        self.assertEqual({record["task"] for record in session.memory.sessions()}, {"fix the tests", "write the docs"})
        session.events.put(("engine", old.id, "exit", 0))
        session.update()
        self.assertFalse(new.failed)


if __name__ == "__main__":
    unittest.main()
