import base64
import json
import os
import socket
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis import phone
from jarvis.engines import Approval, Questions

from support import FakeSession, arguments, folder


class Pairing(unittest.TestCase):
    def test_a_new_key_is_private_and_replaces_the_old(self):
        home = folder(self)
        first = phone.pair(home, ["100.1.2.3"], "Mac")
        second = phone.pair(home, ["100.1.2.3"], "Mac")
        self.assertNotEqual(first["key"], second["key"])
        path = phone.pairing_file(home)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(path.read_text())["key"], second["key"])
        self.assertTrue(phone.forget(home))
        self.assertFalse(path.exists() or phone.forget(home))

    def test_the_processes_an_agent_starts_count_as_its_own(self):
        table = {10: (1, 5.0, 2048), 11: (10, 7.0, 1024), 12: (11, 1.0, 1024), 20: (1, 90.0, 9999)}
        self.assertEqual(phone.usage_of(table, 10), (13, 4))


class Remote(unittest.TestCase):
    """What the phone says goes the way speech does."""

    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.brain = self.session.fleet.primary
        self.session.finish_speaking()
        self.phone = self.session.phone
        self.received = []
        self.voiced = []
        self.phone.send = self.received.append
        self.phone.voice.say = self.voiced.append
        self.phone.receive({"type": "phone", "connected": True})

    def say(self, text, **more):
        self.phone.receive({"type": "say", "text": text, **more})

    def asked(self):
        return " ".join(str(message) for message in self.session.sent[self.brain.id])

    def ask(self, **fields):
        answers = []
        request = Approval(("test", len(answers)), "Run a command", "ls", answers.append, **fields)
        self.session.enqueue(request, self.brain)
        self.session.front_changed_at = float("-inf")
        return request, answers

    def test_a_request_reaches_jarvis_and_the_reply_is_heard_on_the_phone_only(self):
        self.say("what are my tasks")
        self.assertIn("what are my tasks", self.asked())
        before = list(self.session.spoken())
        self.session.on_engine("delta", "You have none.", self.brain)
        self.session.on_engine("done", None, self.brain)
        self.assertEqual(self.session.spoken(), before)
        self.assertTrue(any("none" in line for line in self.voiced))
        self.assertFalse(self.session.listening, "a turn from the phone must not open the Mac's microphone")

    def test_back_at_the_mac_it_speaks_in_both_places(self):
        self.say("hello there")
        self.session.input("and from the keyboard")
        self.voiced.clear()
        self.session.speak("Right here.")
        self.assertIn("Right here.", self.session.spoken())
        self.assertIn("Right here.", self.voiced)

    def record(self, words, confidence):
        self.session.in_background = lambda run: run()
        sound = base64.b64encode(b"RIFF....WAVE").decode()
        with mock.patch.object(phone, "whisper_config", return_value={"binary": "w", "model": "m"}), \
                mock.patch.object(phone, "transcribe", return_value=(words, confidence)):
            self.phone.receive({"type": "audio", "data": sound})
        self.session.update()

    def test_a_recording_is_heard_on_the_mac_and_acted_on(self):
        self.record("what are my tasks", 0.93)
        self.assertIn({"type": "heard", "text": "what are my tasks", "sure": True, "agent": None}, self.received)
        self.assertIn("what are my tasks", self.asked())

    def test_words_heard_unclearly_are_shown_and_not_acted_on(self):
        _request, answers = self.ask()
        self.record("yes", 0.4)
        self.assertIn({"type": "heard", "text": "yes", "sure": False, "agent": None}, self.received)
        self.assertEqual(answers, [])

    def test_slash_commands_are_not_run(self):
        ran = []
        self.session.decide = lambda *a, **k: ran.append(a)
        self.say("/approve")
        self.say("/spawn home delete everything")
        self.assertEqual(ran, [])
        self.assertNotIn("delete everything", self.asked())

    def test_nothing_is_taken_from_a_phone_that_is_not_there(self):
        self.phone.receive({"type": "phone", "connected": False})
        self.say("what are my tasks")
        self.assertNotIn("what are my tasks", self.asked())

    def test_an_ordinary_approval_can_be_given_by_voice_or_tap(self):
        _request, answers = self.ask()
        self.say("yes go ahead")
        self.assertEqual(answers, [True])
        request, answers = self.ask()
        number = self.phone.request_view(request)["id"]
        self.phone.receive({"type": "answer", "request": number, "allow": True})
        self.assertEqual(answers, [True])

    def test_asking_something_else_while_a_decision_waits_is_not_taken_as_an_answer(self):
        _request, answers = self.ask()
        self.say("what is everyone doing")
        self.assertEqual(answers, [])
        self.assertTrue(any("No agents" in line for line in self.voiced))
        self.assertNotIn("yes or no", " ".join(self.voiced))

    def test_the_phone_is_given_one_request_at_a_time(self):
        self.say("hello")
        _first, first = self.ask()
        _second, second = self.ask()
        self.voiced.clear()
        view = self.phone.snapshot()
        self.assertEqual(len(view["requests"]), 1)
        self.assertEqual(view["later"], ["Jarvis"])
        self.session.speak("Atlas is done.")
        self.assertEqual(self.voiced, [], "other news waits while you decide")
        self.say("yes")
        self.assertEqual((first, second), ([True], []))
        self.assertIn({"type": "hush"}, self.received)
        self.assertTrue(self.voiced[-1].startswith("Okay, going ahead."))
        self.session.front_changed_at = float("-inf")
        self.say("no")
        self.session.update()
        self.assertEqual(second, [False])
        self.assertIn("Atlas is done.", self.voiced)

    def test_what_destroys_work_is_only_declined_from_the_phone(self):
        request, answers = self.ask(destructive=True)
        view = self.phone.request_view(request)
        self.assertTrue(view["mac_only"])
        self.phone.receive({"type": "answer", "request": view["id"], "allow": True})
        for words in ("yes", "approve", "yes please delete it all"):
            self.say(words)
        self.assertEqual(answers, [])
        self.say("no")
        self.assertEqual(answers, [False])

    def test_the_keyboard_and_mouse_are_only_granted_at_the_mac(self):
        answers = []
        request = Approval(("hands", 1), "Take the keyboard and mouse", "tidy", answers.append)
        self.session.enqueue_own(request)
        self.session.front_changed_at = float("-inf")
        view = self.phone.request_view(request)
        self.phone.receive({"type": "answer", "request": view["id"], "allow": True})
        self.say("okay go ahead")
        self.assertEqual(answers, [])
        self.assertIn(phone.NOT_HERE, self.voiced)

    def test_a_tap_meant_for_an_older_request_answers_nothing(self):
        first, _ = self.ask()
        number = self.phone.request_view(first)["id"]
        self.say("yes")
        _second, answers = self.ask()
        self.phone.receive({"type": "answer", "request": number, "allow": True})
        self.assertEqual(answers, [])

    def test_a_question_takes_your_words(self):
        answers = []
        question = {"question": "Which one?", "options": [{"label": "Blue"}, {"label": "Green"}]}
        request = Questions(("q", 1), [question], answers.append)
        self.session.enqueue(request, self.brain)
        self.assertEqual(self.phone.request_view(request)["options"], ["Blue", "Green"])
        self.say("green")
        self.assertEqual(answers, [["Green"]])

    def test_an_agent_screen_talks_to_that_agent_and_shows_its_work(self):
        self.session.input("/spawn " + str(self.session.args.cwd) + " tidy the notes")
        agent = self.session.fleet.workers()[0]
        self.session.on_engine("done", None, agent)
        self.say("also sort them", agent=agent.id)
        self.assertIn("also sort them", str(self.session.sent[agent.id]))
        self.phone.receive({"type": "watch", "agent": agent.id})
        views = {view["id"]: view for view in self.phone.snapshot()["agents"]}
        self.assertEqual(views[agent.id]["state"], "working")
        self.assertIn(["You", "also sort them"], views[agent.id]["notes"])
        self.assertGreater(views[agent.id]["limit"], 0)

    def test_a_status_snapshot_is_sent_when_it_changes(self):
        self.received.clear()
        self.session.update()
        states = [message for message in self.received if message["type"] == "state"]
        self.assertEqual(len(states), 1)
        self.assertEqual(states[0]["agents"][0]["name"], "Jarvis")
        json.dumps(states[0])


class Socket(unittest.TestCase):
    def setUp(self):
        # A socket's path may be about a hundred bytes, which the usual temporary folder nearly uses up.
        directory = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)

    def connect(self):
        client = socket.socket(socket.AF_UNIX)
        client.settimeout(5)
        client.connect(str(self.home / "phone.sock"))
        self.addCleanup(client.close)
        return client

    def pump(self, until):
        deadline = time.monotonic() + 5
        while not until() and time.monotonic() < deadline:
            self.session.update()
            time.sleep(0.02)
        self.assertTrue(until())

    def test_messages_go_both_ways_over_a_private_socket(self):
        self.session.phone.trusted = lambda connection: True
        self.session.phone.start(self.home)
        self.assertEqual(stat.S_IMODE(os.stat(self.home / "phone.sock").st_mode), 0o600)
        client = self.connect()
        client.sendall(b'{"type": "phone", "connected": true}\n')
        self.pump(lambda: self.session.phone.connected)
        self.assertIn('"state"', client.makefile().readline())
        client.close()
        self.pump(lambda: not self.session.phone.connected)

    def test_only_jarvis_wake_may_speak_for_the_phone(self):
        self.session.phone.start(self.home)
        client = self.connect()
        self.assertEqual(client.recv(10), b"")
        self.assertFalse(self.session.phone.connected)


if __name__ == "__main__":
    unittest.main()
