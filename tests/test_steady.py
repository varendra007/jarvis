"""Nothing you asked for is lost when a session, the line, a plan or the sound fails."""

import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from support import FakeSession, arguments, folder

from jarvis import steady


def synthetic(kind, text):
    return [{"type": "assistant", "error": kind, "parent_tool_use_id": None,
             "message": {"model": "<synthetic>", "content": [{"type": "text", "text": text}]}},
            {"type": "result", "subtype": "success", "is_error": True, "result": text}]


class Base(unittest.TestCase):
    def setUp(self):
        home = folder(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=home, home=folder(self)))
        self.addCleanup(self.session.close)
        self.brain = self.session.fleet.primary
        self.now = 0.0
        real = time.time
        patch = mock.patch.object(steady.time, "time", lambda: real() + self.now)
        patch.start()
        self.addCleanup(patch.stop)
        self.hush()

    def hush(self):
        for _ in range(30):
            self.session.update()
            self.session.finish_speaking()

    def later(self, seconds):
        self.now += seconds
        self.hush()

    def heard(self):
        self.hush()
        return " | ".join(self.session.spoken())

    def receive(self, agent, *messages):
        for message in messages:
            self.session.on_process(agent, "message", message)
        self.hush()

    def answer(self, agent, text):
        self.receive(agent, {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}},
                     {"type": "result", "subtype": "success", "result": text})

    def prompts(self, agent):
        return [message["message"]["content"][0]["text"] for message in self.session.sent[agent.id]
                if message.get("type") == "user"]

    def worker(self, engine="claude"):
        agent = self.session.conductor.spawn(self.session.args.cwd, "Fix the login page", engine=engine)
        agent.session_id = agent.session_id or "saved"
        self.hush()
        return agent


class Dropped(Base):
    def test_jarvis_comes_back_and_does_what_you_had_asked(self):
        self.brain.session_id = "brain-1"
        self.session.input("What is on my list?")
        self.receive(self.brain, {"type": "stream_event", "event": {}},
                     {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", "name": "Read"}]}})
        self.session.input("And add milk.")
        self.session.on_process(self.brain, "exit", 1)
        self.hush()
        self.assertIs(self.session.fleet.primary, self.brain)
        self.assertEqual(self.brain.options.resume, "brain-1")
        again = self.prompts(self.brain)
        self.assertEqual(len(again), 1)
        self.assertIn("What is on my list?", again[0])
        self.assertIn("do not repeat it", again[0])
        self.answer(self.brain, "Milk and bread.")
        self.assertIn("And add milk.", self.prompts(self.brain)[-1])
        self.assertIn("Milk and bread.", self.heard())

    def test_one_that_cannot_go_on_with_its_conversation_gets_a_new_one(self):
        self.brain.session_id, self.brain.alive = "brain-1", True
        self.session.on_process(self.brain, "exit", 1)
        self.hush()
        self.session.input("Hello?")
        self.session.on_process(self.brain, "exit", 1)  # It ended at once this time.
        self.later(5)
        self.assertEqual(self.brain.options.resume, "")
        self.assertIn("Hello?", self.prompts(self.brain)[-1])

    def test_you_are_told_when_it_keeps_happening_and_it_goes_on_trying(self):
        self.brain.session_id = "brain-1"
        self.session.input("Still there?")
        for _ in range(8):
            self.session.on_process(self.brain, "exit", 1)
            self.later(61)
        self.assertEqual(self.heard().count("keep losing my connection"), 1)
        self.assertTrue(self.brain.ready)
        self.assertIn("Still there?", self.prompts(self.brain)[-1])

    def test_an_agent_carries_on_and_is_given_up_after_two_tries(self):
        agent = self.worker()
        for _ in range(2):
            self.session.on_process(agent, "exit", 1)
            self.later(6)
            self.assertFalse(agent.failed)
            self.assertIn("Fix the login page", self.prompts(agent)[-1])
        self.session.on_process(agent, "exit", 1)
        self.assertTrue(agent.failed)
        self.assertIn("stopped unexpectedly", self.heard())

    def test_one_you_stopped_does_not_start_its_work_again(self):
        agent = self.worker()
        self.session.conductor.interrupt(agent)
        self.session.on_process(agent, "exit", 1)
        self.later(6)
        self.assertEqual(self.prompts(agent), [])

    def test_one_that_gives_no_sign_of_life_is_started_again(self):
        self.session.input("Hello?")
        closed = []
        self.brain.engine.close = lambda *_: closed.append(True)
        self.session.steady.watch(self.brain, time.monotonic() + 60)
        self.assertFalse(closed)
        self.brain.in_tool = True
        self.session.steady.watch(self.brain, time.monotonic() + 400)
        self.assertFalse(closed, "a tool may take a while")
        self.brain.in_tool = False
        self.session.steady.watch(self.brain, time.monotonic() + 400)
        self.assertTrue(closed)


class Faults(Base):
    def test_a_request_the_service_failed_on_is_sent_again(self):
        self.session.input("What is on my list?")
        self.receive(self.brain, *synthetic("overloaded", "API Error: 529 Overloaded. inference gateway"))
        self.assertNotIn("529", self.heard())
        self.assertIn("I've kept your request", self.heard())
        self.assertTrue(self.brain.busy)
        self.later(6)
        self.assertEqual(len(self.prompts(self.brain)), 2)
        self.assertIn("What is on my list?", self.prompts(self.brain)[-1])
        self.answer(self.brain, "Milk.")
        self.assertIn("Milk.", self.heard())
        self.assertFalse(self.brain.busy)

    def test_in_the_end_you_are_told_that_it_did_not_work(self):
        self.session.input("What is on my list?")
        for _ in range(5):
            self.receive(self.brain, *synthetic("server_error", "API Error: 500"))
            self.later(121)
        self.assertIn("500", self.heard())
        self.assertFalse(self.brain.busy)

    def test_stop_ends_the_waiting(self):
        self.session.input("What is on my list?")
        self.receive(self.brain, *synthetic("overloaded", "Overloaded"))
        self.session.conductor.interrupt(self.brain)
        self.assertFalse(self.brain.busy)
        self.later(60)
        self.assertEqual(len(self.prompts(self.brain)), 1)

    def test_not_signed_in_is_said_plainly(self):
        self.session.input("Hello?")
        self.receive(self.brain, *synthetic("authentication_failed", "Invalid API key"))
        self.assertIn("isn't signed in", self.heard())
        self.assertFalse(self.brain.busy)

    def test_an_error_of_the_work_is_not_tried_again(self):
        self.session.input("Hello?")
        self.receive(self.brain, {"type": "result", "subtype": "error_max_turns", "is_error": True, "errors": ["Too many turns"]})
        self.assertIn("Too many turns", self.heard())
        self.assertFalse(self.session.steady.held)

    def test_you_hear_it_when_the_cli_itself_keeps_trying(self):
        self.session.input("Hello?")
        for attempt in range(1, 6):
            self.receive(self.brain, {"type": "system", "subtype": "api_retry", "attempt": attempt, "error": "unknown"})
        self.assertEqual(self.heard().count("isn't answering yet"), 1)


class Limits(Base):
    def reached(self, hours=2):
        self.resets = time.time() + hours * 3600
        self.session.ledger.limit("claude", [{"window": "5-hour limit", "reached": True, "resets": self.resets}])

    def test_jarvis_waits_for_the_limit_to_end_and_then_answers(self):
        self.session.input("What is on my list?")
        self.reached()
        self.receive(self.brain, *synthetic("rate_limit", "You've hit your limit"))
        self.assertIn("Claude's limit is used up until", self.heard())
        self.session.input("And one more thing.")
        self.assertIn("I've kept that too", self.heard())
        self.later(3600)
        self.assertEqual(len(self.prompts(self.brain)), 1)
        self.later(3700)
        self.assertIn("What is on my list?", self.prompts(self.brain)[-1])

    def test_an_agent_carries_on_with_the_other_engine(self):
        agent = self.worker()
        goals = self.session.goals
        goals.links[agent.id] = ("", 1)
        self.reached()
        self.receive(agent, *synthetic("rate_limit", "You've hit your limit"))
        fresh, = self.session.fleet.workers()
        self.assertEqual((fresh.engine_key, fresh.name, fresh.cwd, fresh.task), ("codex", agent.name, agent.cwd, agent.task))
        self.assertIn(fresh.id, goals.links)
        self.assertIn("carries on with Codex", self.heard())
        asked = json.dumps(self.session.sent[fresh.id])
        self.assertIn("Fix the login page", asked)
        self.assertIn("already changed in this folder", asked)

    def test_the_other_engine_is_left_alone_when_you_say_so(self):
        self.session.config.write("config.json", {"fallback": False})
        agent = self.worker()
        self.reached()
        self.receive(agent, *synthetic("rate_limit", "You've hit your limit"))
        self.assertEqual(self.session.fleet.workers(), [agent])
        self.assertIn(f"{agent.label} carries on then", self.heard())

    def test_codex_says_which_errors_are_its_service(self):
        agent = self.worker("codex")
        self.session.has_engine = lambda engine: engine == "codex"
        agent.engine.receive({"method": "turn/completed", "params": {"turn": {
            "status": "failed", "error": {"message": "Limit", "codexErrorInfo": "usageLimitExceeded"}}}})
        self.assertIn(agent.id, self.session.steady.held)


class Silence(Base):
    def test_an_answer_with_no_words_is_not_silence(self):
        self.session.input("Hello?")
        self.receive(self.brain, {"type": "result", "subtype": "success", "result": ""})
        self.assertIn("Could you say it again?", self.heard())

    def test_a_long_think_after_your_voice_is_acknowledged_once(self):
        self.session.dispatch(self.brain, "What do you make of it?", voice=True)
        for seconds in (4, 9, 12, 40):
            self.session.steady.watch(self.brain, time.monotonic() + seconds)
        self.assertEqual(self.heard().count("One moment."), 1)

    def test_a_helper_that_takes_long_says_so(self):
        secretary = self.session.conductor.secretary()
        self.session.send_prompt(secretary, "What is on today?")
        for seconds in (20, 31, 60, 155):
            self.session.steady.watch(secretary, time.monotonic() + seconds)
            secretary.heard_at = time.monotonic() + seconds
        self.assertEqual(self.heard().count("calendar and mail"), 2)

    def test_it_also_says_so_on_a_mac_that_has_just_started(self):
        secretary = self.session.conductor.secretary()
        self.session.send_prompt(secretary, "What is on today?")
        secretary.turn_at = secretary.heard_at = 5.0
        self.session.steady.watch(secretary, 37.0)
        secretary.turn_at = secretary.heard_at = time.monotonic()  # The clock of this computer again.
        self.assertEqual(self.heard().count("calendar and mail"), 1)

    def test_what_you_type_while_it_works_waits_its_turn(self):
        self.session.input("First.")
        self.session.input("Second.")
        self.answer(self.brain, "Done with the first.")
        self.assertIn("Second.", self.prompts(self.brain)[-1])


class Sound(Base):
    def test_the_microphone_and_the_voice_come_back(self):
        session, started = self.session, []
        session.binary = "helper"

        def start():
            started.append(True)
            session.audio = SimpleNamespace(send=session.audio_messages.append, close=lambda: None)

        session.start_audio = start
        session.speak("The build is done.")
        session.events.put(("audio", None, "exit", 1))
        session.update()
        self.assertFalse(session.mic or session.voice)
        session.speak("And the tests pass.")
        before = len(session.audio_messages)
        self.later(2)
        self.assertTrue(started and session.mic and session.voice)
        self.hush()
        self.assertEqual([message["text"] for message in session.audio_messages[before:] if message["action"] == "speak"],
                         ["The build is done.", "And the tests pass."])
        self.assertTrue(any(message["action"] == "capture" for message in session.audio_messages[before:]))

    def test_it_gives_up_on_one_that_never_stays(self):
        session = self.session
        session.binary = "helper"
        session.start_audio = lambda: setattr(session, "audio", SimpleNamespace(send=lambda message: None, close=lambda: None))
        for _ in range(12):
            session.events.put(("audio", None, "exit", 1))
            session.update()
            self.later(61)
        self.assertIsNone(session.steady.sound)
        self.assertFalse(session.voice)


class Phone(Base):
    def test_what_the_phone_sends_twice_is_taken_once(self):
        phone, sent = self.session.phone, []
        phone.send = sent.append
        phone.receive({"type": "phone", "connected": True})
        for _ in range(2):
            phone.receive({"type": "say", "text": "Tell me about tomorrow", "key": "abc"})
        self.assertEqual(sent.count({"type": "got", "key": "abc"}), 2)
        self.assertEqual(len(self.prompts(self.brain)), 1)
        self.assertFalse(self.brain.pending_prompts)
        self.assertTrue(phone.snapshot()["receipts"])


if __name__ == "__main__":
    unittest.main()
