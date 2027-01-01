import time
import unittest
from unittest import mock

from jarvis import secretary, transport
from jarvis.engines import AROUND
from jarvis.session import Session
from jarvis.usage import spent

from support import FakeSession, arguments, folder


class BrainTokens(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        self.cwd = folder(self)
        self.session = self.open()

    def open(self):
        if hasattr(self, "session"):
            self.session.trail.update()  # What it wrote is on the disk, as when it has ended.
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


class Pauses(unittest.TestCase):
    """The service forgets a conversation after a while. Reading a long one again in full is what costs most."""

    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.brain = self.session.fleet.primary

    def ask(self, text, answer="Done.", context=60_000):
        self.session.input(text)
        self.session.on_engine("delta", answer, self.brain)
        self.session.on_engine("done", None, self.brain)
        self.brain.context = context

    def rest(self, seconds):
        self.brain.rested_at = time.time() - seconds
        before = self.brain.engine
        self.session.finish_speaking()
        self.session.brain.look_at = 0
        self.session.update()
        return self.brain.engine is not before

    def test_what_a_pause_is_worth(self):
        self.assertFalse(spent(200_000, 60))
        self.assertFalse(spent(20_000, 100_000))
        self.assertTrue(spent(60_000, 1000))
        self.assertTrue(spent(35_000, 4000))
        self.assertFalse(spent(35_000, 1000))

    def test_a_long_conversation_ends_in_a_pause_and_nothing_is_lost(self):
        for number in range(8):
            self.ask(f"question {number}", f"answer {number} " + "x" * 3000)
        self.assertFalse(self.rest(300))
        said = len(self.session.spoken())
        self.assertTrue(self.rest(1000))
        self.assertIs(self.session.fleet.primary, self.brain)
        self.assertNotIn("--resume", self.brain.engine.arguments())
        self.assertEqual(len(self.session.spoken()), said, "it happens without a word")
        self.session.input("and the last one?")
        sent = self.session.sent[self.brain.id][-1]["message"]["content"][0]["text"]
        self.assertIn("Launch folder:", sent)
        self.assertNotIn("question 1\n", sent)
        for number in range(2, 8):
            self.assertIn(f"question {number}", sent)
        self.assertLess(len(sent), 8000)
        self.assertIn("and the last one?", sent)
        self.assertFalse(self.rest(1000), "it is at work")

    def test_a_short_one_or_one_in_use_goes_on(self):
        self.ask("hello", context=20_000)
        self.assertFalse(self.rest(9000))
        self.ask("hello")
        with mock.patch.object(Session, "talking", True):
            self.assertFalse(self.rest(9000))
        self.session.transcribing = True
        self.assertFalse(self.rest(9000))
        self.session.transcribing = False
        self.assertTrue(self.rest(9000))
        self.assertFalse(self.rest(0), "a new one has nothing to leave behind")

    def test_the_old_ones_end_is_no_news(self):
        self.ask("hello")
        old = self.brain.engine
        old.transport = mock.Mock()
        self.assertTrue(self.rest(1000))
        old.transport.emit("exit", 0)
        self.session.update()
        self.assertFalse(self.brain.failed)
        old.transport.close.assert_called_once_with(False)

    def test_an_agent_goes_on_with_its_work_in_a_new_conversation(self):
        session = self.session
        old = session.conductor.spawn(folder(self), "build the importer")
        session.on_engine("delta", "The importer reads CSV and Excel.", old)
        session.on_engine("done", None, old)
        old.context, old.rested_at = 140_000, time.time() - 600
        session.dispatch(old, "add JSON")
        self.assertIs(session.fleet.find(old.name), old)
        session.on_engine("delta", "It reads JSON too.", old)
        session.on_engine("done", None, old)
        old.context, old.rested_at = 140_000, time.time() - 7200
        session.dispatch(old, "add XML")
        new = session.fleet.find(old.name)
        self.assertIsNot(new, old)
        self.assertEqual((new.cwd, new.task, new.record), (old.cwd, old.task, old.record))
        self.assertIn("build the importer", new.options.instructions)
        self.assertIn("It reads JSON too.", new.options.instructions)
        self.assertIn("add XML", str(session.sent[new.id][-1]))

    def test_the_secretary_starts_again_after_a_long_day(self):
        first = self.session.conductor.secretary()
        self.assertIs(self.session.conductor.secretary(), first)
        first.context, first.rested_at = 70_000, time.time() - 1000
        self.assertIsNot(self.session.conductor.secretary(), first)


class Equipped(unittest.TestCase):
    """What every session is told before it hears anything."""

    def test_helpers_have_their_own_instructions_alone(self):
        session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(session.close)
        helper = session.conductor.secretary()
        argv = helper.engine.arguments()
        self.assertEqual(argv[argv.index("--system-prompt") + 1], secretary.PERSONA)
        worker = session.conductor.spawn(folder(self), "fix it").engine.arguments()
        self.assertIn("--append-system-prompt", worker)
        self.assertNotIn("--system-prompt", worker)

    def test_an_agent_has_no_tools_that_go_around_jarvis(self):
        for services in (True, False):
            session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
            self.addCleanup(session.close)
            agent = session.conductor.spawn(folder(self), "fix it")
            with mock.patch("jarvis.engines.JsonProcess"), mock.patch.object(
                    session, "mode_settings", return_value={} if services else {"services": False}):
                Session.launch(session, agent)
                Session.launch(session, agent)  # Started again after a fault.
            self.assertEqual([name for name in agent.options.disallowed if name in AROUND], list(AROUND))
            self.assertIn("CronCreate", " ".join(agent.engine.arguments()))
            self.assertNotIn("Bash", agent.options.disallowed)


class Ending(unittest.TestCase):
    def start(self):
        heard = []
        # It ends neither when its input does nor when asked to.
        child = transport.JsonProcess(["/bin/sh", "-c", "trap '' TERM; echo '{}'; while :; do sleep 0.1; done"], folder(self),
                                      lambda kind, data: heard.append(kind))
        deadline = time.monotonic() + 5
        while "message" not in heard and time.monotonic() < deadline:
            time.sleep(0.01)
        return child

    def test_nothing_stands_still_for_one_that_will_not_end(self):
        children = [self.start() for _ in range(3)]
        began = time.monotonic()
        for child in children:
            child.close(wait=False)
        self.assertLess(time.monotonic() - began, 0.2)
        transport.see_out()
        self.assertTrue(all(child.child.poll() is not None for child in children))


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
