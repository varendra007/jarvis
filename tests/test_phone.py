import base64
import hashlib
import json
import os
import socket
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis import mac, phone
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


class Tailscale:
    """Stands in for the tailscale command."""

    def __init__(self, *, running=True, certificates=True, serving=None, funnel=False):
        self.running, self.certificates, self.serving, self.funnel = running, certificates, serving, funnel
        self.calls = []

    def __call__(self, *arguments, timeout=10):
        self.calls.append(arguments)
        if arguments[:1] == ("status",):
            return json.dumps({"BackendState": "Running" if self.running else "Stopped",
                               "Self": {"DNSName": "mac.example.ts.net."},
                               "CertDomains": ["mac.example.ts.net"] if self.certificates else None})
        if arguments[:2] == ("serve", "status"):
            site = "mac.example.ts.net:8443"
            config = {"TCP": {"443": {"HTTPS": True}},
                      "Web": {"mac.example.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}}}
            if self.serving:
                config["TCP"]["8443"] = {"HTTPS": True}
                config["Web"][site] = {"Handlers": {"/": {"Proxy": self.serving}}}
            if self.funnel:
                config["AllowFunnel"] = {site: True}
            return json.dumps(config)
        return ""

    def changes(self):
        return [call for call in self.calls if call[:1] == ("serve",) and call[1] != "status"]


class Web(unittest.TestCase):
    OURS = "http://127.0.0.1:47621"

    def tailscale(self, **state):
        stand_in = Tailscale(**state)
        patch = mock.patch.object(phone, "tailscale", stand_in)
        patch.start()
        self.addCleanup(patch.stop)
        return stand_in

    def test_the_page_is_offered_only_to_your_own_devices(self):
        tailscale = self.tailscale()
        self.assertEqual(phone.publish(), "https://mac.example.ts.net:8443")
        self.assertEqual(tailscale.changes(), [("serve", "--bg", "--https=8443", self.OURS)])
        self.assertNotIn("funnel", str(tailscale.calls))

    def test_it_is_not_set_up_twice(self):
        tailscale = self.tailscale(serving=self.OURS)
        phone.publish()
        self.assertEqual(tailscale.changes(), [])

    def test_it_says_what_is_missing_and_changes_nothing(self):
        for state, words in (({"running": False}, "not running"), ({"certificates": False}, "HTTPS certificates"),
                             ({"serving": "http://127.0.0.1:9999"}, "something else"),
                             ({"serving": self.OURS, "funnel": True}, "whole internet")):
            with self.subTest(words):
                tailscale = self.tailscale(**state)
                with self.assertRaisesRegex(mac.MacError, words):
                    phone.publish()
                self.assertEqual(tailscale.changes(), [])

    def test_the_code_is_kept_only_as_a_salted_hash(self):
        home = folder(self)
        phone.device_file(home).write_text('{"key": "old"}')
        code = phone.pair_web(home, "https://mac.example.ts.net:8443", "Mac")
        self.assertRegex(code, r"^[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$")
        path = phone.pairing_file(home)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        saved = json.loads(path.read_text())
        typed = code.replace("-", "")
        self.assertNotIn(typed, path.read_text())
        self.assertEqual(base64.b64decode(saved["code"]),
                         hashlib.sha256(base64.b64decode(saved["salt"]) + typed.encode()).digest())
        self.assertEqual((saved["kind"], saved["port"]), ("web", 47621))
        self.assertLessEqual(saved["expires"], time.time() + 300)
        self.assertFalse(phone.device_file(home).exists(), "a phone paired before is cut off")

    def test_forgetting_takes_down_our_page_and_nothing_else(self):
        for serving, changes in ((self.OURS, [("serve", "--https=8443", "off")]), ("http://127.0.0.1:9999", [])):
            with self.subTest(serving):
                tailscale = self.tailscale(serving=serving)
                home = folder(self)
                phone.pair_web(home, "https://mac.example.ts.net:8443", "Mac")
                phone.device_file(home).write_text('{"key": "x"}')
                self.assertTrue(phone.forget(home))
                self.assertFalse(phone.pairing_file(home).exists() or phone.device_file(home).exists())
                self.assertEqual(tailscale.changes(), changes)
                self.assertFalse(phone.forget(home))

    def test_the_command_publishes_the_page_and_shows_the_code(self):
        self.tailscale()
        home = folder(self)
        session = FakeSession(arguments(cwd=folder(self), home=folder(self)))
        self.addCleanup(session.close)
        shown = []
        session.phone.show_code = shown.append
        with mock.patch.object(phone, "local_name", return_value="mac"):
            session.phone.pair_page(home)
        session.update()
        self.assertEqual(shown[0]["url"], "https://mac.example.ts.net:8443")
        self.assertEqual(phone.pairing_kind(home), "web")
        logged = " ".join(str(line) for line in session.fleet.primary.notes)
        self.assertIn("Add the page to your Home Screen", logged)
        self.assertNotIn(shown[0]["code"], logged, "the code is only in the window")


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
        self.number = None  # The recording being made, if one is.
        self.numbers = 0

    def talk(self):
        """You press to talk."""
        self.numbers += 1
        self.number = self.numbers
        self.phone.receive({"type": "recording", "id": self.number})
        return self.number

    def came_to_nothing(self, number):
        self.phone.receive({"type": "recorded", "id": number})

    def say(self, text, **more):
        self.phone.receive({"type": "say", "text": text, **more})

    def listen(self):
        """The phone says everything it has been given, one thing at a time."""
        for _ in range(200):
            self.session.update()
            if not self.phone.saying:
                return
            self.played()
        self.fail("the phone never finished")

    def played(self):
        """The phone has played what it is saying to the end."""
        self.phone.receive({"type": "spoken", "id": self.phone.saying[0], "ended": True})

    def asked(self):
        return " ".join(str(message) for message in self.session.sent[self.brain.id])

    def ask(self, **fields):
        answers = []
        request = Approval(("test", len(answers)), "Run a command", "ls", answers.append, **fields)
        self.session.enqueue(request, self.brain)
        self.session.front_changed_at = float("-inf")
        return request, answers

    def test_a_request_reaches_jarvis_and_the_reply_is_heard_on_the_phone_only(self):
        self.say("which task comes first")
        self.assertIn("which task comes first", self.asked())
        before = list(self.session.spoken())
        self.session.on_engine("delta", "You have none.", self.brain)
        self.session.on_engine("done", None, self.brain)
        self.assertEqual(self.session.spoken(), before)
        self.assertTrue(any("none" in line for line in self.voiced))
        self.assertFalse(self.session.listening, "a turn from the phone must not open the Mac's microphone")

    def test_the_mac_stays_quiet_while_the_app_is_open(self):
        self.say("hello there")
        self.session.input("and from the keyboard")
        before = list(self.session.spoken())
        self.voiced.clear()
        self.session.speak("Right here.")
        self.listen()
        self.assertEqual((self.session.spoken(), self.voiced), (before, ["Right here."]))
        self.phone.receive({"type": "phone", "connected": False})
        self.session.speak("Back with you.")
        self.assertIn("Back with you.", self.session.spoken())

    def test_the_mac_does_not_take_the_phone_s_voice_for_yours(self):
        _request, answers = self.ask()
        self.assertEqual(self.session.capture_mode, "wake")
        for heard in ("yes", "okay go ahead"):
            self.session.utterance(heard, confidence=0.95)
        self.assertEqual(answers, [])
        self.listen()
        self.assertEqual(self.session.capture_mode, "approval")

    def test_calling_jarvis_at_the_mac_cuts_the_phone_off(self):
        self.session.speak("A long story about the build.")
        self.session.utterance("Jarvis, stop", confidence=0.95)
        self.assertIsNone(self.phone.saying)
        self.assertIn({"type": "hush"}, self.received)

    def test_the_escape_key_stops_the_phone(self):
        self.session.speak("A long story about the build.")
        self.session.cancel()
        self.assertFalse(self.phone.talking)

    def record(self, words, confidence):
        """What you said arrives, begun now unless ``talk`` began it earlier."""
        if self.number is None:
            self.talk()
        number, self.number = self.number, None
        self.session.in_background = lambda run: run()
        sound = base64.b64encode(b"RIFF....WAVE").decode()
        with mock.patch.object(phone, "whisper_config", return_value={"binary": "w", "model": "m"}), \
                mock.patch.object(phone, "transcribe", return_value=(words, confidence)):
            self.phone.receive({"type": "audio", "id": number, "data": sound})
        self.session.update()

    def test_a_recording_is_heard_on_the_mac_and_acted_on(self):
        self.record("which task comes first", 0.93)
        self.assertIn({"type": "heard", "text": "which task comes first", "sure": True, "agent": None}, self.received)
        self.assertIn("which task comes first", self.asked())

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
        self.say("which task comes first")
        self.assertNotIn("which task comes first", self.asked())

    def test_an_ordinary_approval_can_be_given_by_voice_or_tap(self):
        _request, answers = self.ask()
        self.listen()
        self.say("yes go ahead")
        self.assertEqual(answers, [True])
        request, answers = self.ask()
        number = self.phone.request_view(request)["id"]
        self.phone.receive({"type": "answer", "request": number, "allow": True})
        self.assertEqual(answers, [True])

    def test_a_bare_yes_on_the_phone_sends_nothing_off_the_mac(self):
        self.session.in_background = lambda run: run()
        self.session.judge = lambda question, details, said: ("approve", False)
        answers = []
        request = Approval(("test", "push"), "Use Bash", "git push origin main", answers.append)
        self.session.enqueue(request, self.brain)
        self.session.front_changed_at = float("-inf")
        self.assertIn("off your Mac", self.phone.request_view(request)["warning"])
        for said in ("yes", "okay go ahead", "yes go ahead and push it to the server"):
            self.listen()
            self.say(said)
            self.session.update()
            self.assertEqual(answers, [], said)
        self.listen()
        self.say("Jarvis, yes")
        self.assertEqual(answers, [True])

    def test_a_tap_still_sends_what_leaves_the_mac(self):
        answers = []
        request = Approval(("test", "push"), "Use Bash", "git push origin main", answers.append)
        self.session.enqueue(request, self.brain)
        self.session.front_changed_at = float("-inf")
        self.phone.receive({"type": "answer", "request": self.phone.request_view(request)["id"], "allow": True})
        self.assertEqual(answers, [True])

    def skipped(self):
        """The phone could not play what it was saying, or did not try."""
        self.phone.receive({"type": "spoken", "id": self.phone.saying[0]})

    def test_a_question_that_was_not_played_takes_no_yes_and_is_read_once_more(self):
        _request, answers = self.ask()
        question = self.voiced[-1]
        self.skipped()
        self.say("yes")
        self.assertEqual(answers, [])
        self.assertIn("notice", [message["type"] for message in self.received])
        self.assertEqual(self.voiced.count(question), 2)
        self.skipped()
        self.say("yes")
        self.assertEqual(answers, [])
        self.assertEqual(self.voiced.count(question), 2, "it is not read again and again")

    def test_a_question_read_once_more_and_heard_can_be_answered(self):
        _request, answers = self.ask()
        self.skipped()
        self.say("yes")
        self.listen()
        self.say("yes")
        self.assertEqual(answers, [True])

    def test_a_recording_answers_only_what_had_been_heard_when_it_began(self):
        _request, answers = self.ask()
        self.talk()
        self.listen()  # The question finishes while the recording is being made out.
        self.record("yes", 0.93)
        self.assertEqual(answers, [])
        self.listen()
        self.talk()
        self.record("yes", 0.93)
        self.assertEqual(answers, [True])

    def test_unclear_words_you_confirm_go_by_what_you_had_heard_when_you_spoke(self):
        _request, answers = self.ask()
        self.talk()
        self.record("yes", 0.4)
        self.listen()
        self.say("yes")
        self.assertEqual(answers, [])

    def test_no_needs_nothing_to_have_been_played(self):
        _request, answers = self.ask()
        self.skipped()
        self.say("no")
        self.assertEqual(answers, [False])

    def test_the_app_opening_part_way_through_a_sentence_waits_for_it(self):
        self.phone.receive({"type": "phone", "connected": False})
        self.session.speak("Started on the Mac.")
        self.session.speak("Waiting behind it.")
        self.voiced.clear()
        self.phone.receive({"type": "phone", "connected": True})
        self.session.update()
        self.assertEqual(self.voiced, [])
        self.session.finish_speaking()
        self.listen()
        self.assertEqual(self.voiced, ["Waiting behind it."])
        self.assertNotIn("Waiting behind it.", self.session.spoken())

    def test_a_question_the_phone_had_not_finished_is_asked_on_the_mac_when_it_goes(self):
        _request, answers = self.ask()
        before = len(self.session.spoken())
        self.phone.receive({"type": "phone", "connected": False})
        self.assertEqual(self.session.spoken()[before:], [self.session.question_line])
        self.session.utterance("yes", confidence=0.95)
        self.assertEqual(answers, [], "not before it has been said")
        self.session.finish_speaking()
        self.session.utterance("yes", confidence=0.95)
        self.assertEqual(answers, [True])

    def test_asking_something_else_while_a_decision_waits_is_not_taken_as_an_answer(self):
        _request, answers = self.ask()
        self.say("what is everyone doing")
        self.assertEqual(answers, [])
        self.assertTrue(any("No agents" in line for line in self.voiced))
        self.assertNotIn("yes or no", " ".join(self.voiced))

    def test_saying_the_name_first_changes_nothing(self):
        _request, answers = self.ask()
        self.listen()
        self.voiced.clear()
        self.say("Jarvis, what is everyone doing?")
        self.assertEqual(answers, [])
        self.assertTrue(any("No agents" in line for line in self.voiced), self.voiced)
        self.say("Jarvis, yes")
        self.assertEqual(answers, [True])

    def test_the_phone_is_given_one_request_at_a_time(self):
        self.say("hello")
        _first, first = self.ask()
        _second, second = self.ask()
        self.listen()
        self.voiced.clear()
        view = self.phone.snapshot()
        self.assertEqual(len(view["requests"]), 1)
        self.assertEqual(view["later"], ["Jarvis"])
        self.session.speak("Atlas is done.")
        self.assertEqual(self.voiced, [], "other news waits while you decide")
        self.say("yes")
        self.assertEqual((first, second), ([True], []))
        self.assertTrue(self.voiced[-1].startswith("Okay, going ahead."))
        self.session.front_changed_at = float("-inf")
        self.say("no")
        self.listen()
        self.assertEqual(second, [False])
        self.assertIn("Atlas is done.", self.voiced)

    def test_nothing_said_is_lost_while_you_decide_or_with_the_mac_muted(self):
        self.say("hello")
        _request, _answers = self.ask()
        self.voiced.clear()
        for number in range(12):
            self.session.speak(f"Line {number}.")
        self.session.front_changed_at = float("-inf")
        self.say("no")
        self.listen()
        self.assertEqual([line for line in self.voiced if line.startswith("Line")],
                         [f"Line {number}." for number in range(12)])
        self.voiced.clear()
        self.session.voice = False
        self.session.announce("Atlas is done.")
        self.listen()
        self.assertEqual(self.voiced, ["Atlas is done."])

    def test_the_phone_says_one_thing_at_a_time(self):
        self.say("hello")
        self.listen()
        self.voiced.clear()
        self.received.clear()
        for line in ("First.", "Second.", "Third."):
            self.session.speak(line)
        self.assertEqual(self.voiced, ["First."], "the next waits until the phone has finished")
        self.assertTrue(self.session.talking)
        self.phone.receive({"type": "spoken", "id": 999})
        self.assertEqual(self.voiced, ["First."])
        self.ask()
        self.assertNotIn({"type": "hush"}, self.received, "a question cuts nothing off")
        self.played()
        self.assertEqual(len(self.voiced), 2)
        self.assertNotIn("Second.", self.voiced, "the question is next in line")
        self.session.front_changed_at = float("-inf")
        self.phone.receive({"type": "answer", "request": self.phone.snapshot()["requests"][0]["id"], "allow": True})
        self.assertIn({"type": "hush"}, self.received, "answering stops the question")
        self.listen()
        self.assertEqual([line for line in self.voiced if line in {"Second.", "Third."}], ["Second.", "Third."])

    def test_the_phone_leaves_a_pause_and_takes_no_answer_to_a_question_it_has_not_said(self):
        self.say("hello")
        self.listen()
        self.voiced.clear()
        self.session.pause = 5
        self.session.quiet_until = 0
        self.session.speak("First.")
        _request, answers = self.ask()
        self.played()
        self.assertEqual(self.voiced, ["First."])
        self.session.front_changed_at = float("-inf")
        self.say("yes")
        self.assertEqual(answers, [])
        self.session.quiet_until = 0
        self.session.update()
        self.assertEqual(len(self.voiced), 2)

    def test_only_the_newest_progress_note_waits_for_the_phone(self):
        self.say("hello")
        self.listen()
        self.voiced.clear()
        self.session.speak("Working on it.")
        for note in ("Reading the file.", "Running the tests."):
            self.session.drop_narration()
            self.session.narration = note
            self.session.speak(note)
        self.listen()
        self.assertEqual(self.voiced, ["Working on it.", "Running the tests."])

    def test_a_phone_that_never_says_it_finished_is_not_waited_on_for_ever(self):
        self.say("hello")
        self.listen()
        self.voiced.clear()
        self.session.speak("First.")
        self.session.speak("Second.")
        self.phone.saying = (*self.phone.saying[:3], 0)
        self.session.update()
        self.assertEqual(self.voiced, ["First.", "Second."])

    def test_a_yes_that_cuts_the_question_off_does_not_answer_it(self):
        _request, answers = self.ask()
        question = self.voiced[-1]
        self.session.utterance("Jarvis, yes", confidence=0.95)
        self.assertEqual(answers, [])
        self.assertIn({"type": "hush"}, self.received)
        self.listen()
        self.assertEqual(self.voiced.count(question), 2, "it is read again")
        self.say("yes")
        self.assertEqual(answers, [True])

    def test_nothing_is_said_on_the_phone_while_you_are_talking_into_it(self):
        self.say("hello")
        self.listen()
        self.voiced.clear()
        self.session.speak("Cut into.")
        number = self.talk()
        self.assertIn({"type": "hush"}, self.received)
        self.session.speak("Arrived meanwhile.")
        self.session.update()
        self.assertEqual((self.voiced, self.phone.saying), (["Cut into."], None))
        self.session.pause = 5
        self.came_to_nothing(number)
        self.session.update()
        self.assertEqual(self.voiced, ["Cut into."], "a pause comes first")
        self.session.pause = self.session.quiet_until = 0
        self.listen()
        self.assertEqual(self.voiced, ["Cut into.", "Cut into.", "Arrived meanwhile."])

    def test_the_phone_waits_while_what_you_said_is_made_out(self):
        self.say("hello")
        self.listen()
        self.voiced.clear()
        reading = []
        self.session.in_background = reading.append
        number = self.talk()
        sound = base64.b64encode(b"RIFF....WAVE").decode()
        with mock.patch.object(phone, "whisper_config", return_value={"binary": "w", "model": "m"}), \
                mock.patch.object(phone, "transcribe", return_value=("", 0.0)):
            self.phone.receive({"type": "audio", "id": number, "data": sound})
            self.session.speak("Atlas is done.")
            self.session.update()
            self.assertEqual(self.voiced, [])
            reading[0]()
        self.session.update()
        self.listen()
        self.assertEqual(self.voiced, ["Atlas is done."])

    def test_one_recording_ending_does_not_end_another(self):
        self.say("hello")
        self.listen()
        self.voiced.clear()
        first, second = self.talk(), self.talk()
        self.session.speak("Atlas is done.")
        self.came_to_nothing(first)
        self.listen()
        self.assertEqual(self.voiced, [])
        self.came_to_nothing(second)
        self.listen()
        self.assertEqual(self.voiced, ["Atlas is done."])

    def test_a_yes_from_a_recording_that_was_never_begun_is_not_taken(self):
        _request, answers = self.ask()
        self.listen()
        self.number = 99
        self.record("yes", 0.93)
        self.assertEqual(answers, [])

    def test_stop_drops_what_was_waiting_for_your_answer(self):
        _request, answers = self.ask()
        self.listen()
        self.session.speak("Atlas is done.")
        self.say("stop")
        self.say("no")
        self.listen()
        self.assertEqual(answers, [False])
        self.assertNotIn("Atlas is done.", self.voiced)

    def test_a_pause_comes_before_the_mac_takes_over_a_question(self):
        self.ask()
        before = len(self.session.spoken())
        self.session.pause = 30
        self.phone.receive({"type": "phone", "connected": False})
        self.session.update()
        self.assertEqual(self.session.spoken()[before:], [])
        self.session.quiet_until = 0
        self.session.update()
        self.assertEqual(self.session.spoken()[before:], [self.session.question_line])

    def test_what_destroys_work_is_allowed_by_a_tap_and_never_by_voice(self):
        request, answers = self.ask(destructive=True)
        view = self.phone.request_view(request)
        self.assertEqual((view["mac_only"], bool(view["warning"])), (False, True))
        for heard in ("yes", "approve", "yes please delete it all"):
            self.say(heard)
        self.assertEqual(answers, [])
        self.assertIn(phone.NEEDS_TAP, self.voiced + [line[0] for line in self.phone.lines])
        self.phone.receive({"type": "answer", "request": view["id"], "allow": True})
        self.assertEqual(answers, [True])

    def test_what_you_add_on_the_phone_goes_with_your_tap(self):
        request, answers = self.ask(destructive=True)
        self.listen()
        self.say("no, use yarn instead")
        self.assertEqual(answers, [])
        self.phone.receive({"type": "answer", "request": self.phone.request_view(request)["id"], "allow": False})
        self.assertEqual(answers, [False])
        self.assertEqual(request.note, "no, use yarn instead")

    def test_words_spoken_before_the_question_was_read_are_not_kept_for_it(self):
        request, _answers = self.ask(destructive=True)
        self.say("use yarn instead")
        self.assertEqual(request.remarks, [])

    def test_what_is_not_an_answer_goes_to_jarvis_and_the_question_stays(self):
        worker = self.session.conductor.spawn(folder(self), "task")
        answers = []
        self.session.enqueue(Approval(("test", "w"), "Run a command", "ls", answers.append), worker)
        self.say("fix the readme")  # Before the question was read out.
        self.listen()
        self.say("take one more note, the agents are still confused when they ask for permission")
        self.assertIn("fix the readme", self.asked())
        self.assertIn("take one more note", str(list(self.brain.pending_prompts)))  # Jarvis is still on the first.
        self.assertEqual((answers, len(self.session.requests)), ([], 1))

    def questions(self, *prompts):
        answers = []
        request = Questions("q", list(prompts), answers.append)
        self.session.enqueue(request, self.brain)
        return request, answers

    def reply(self, view, **message):
        self.phone.receive({"type": "answer", "request": view["id"], **message})

    def test_choices_and_your_own_words_reach_whoever_asked(self):
        options = [{"label": "a.txt"}, {"label": "b.txt"}]
        request, answers = self.questions(
            {"question": "Which files?", "multiSelect": True, "options": options},
            {"question": "Which one first?", "options": options},
            {"question": "Anything else?"})
        first = self.phone.request_view(request)
        self.assertEqual((first["multi"], first["custom"]), (True, True))
        self.reply(first, choices=["b.txt", "a.txt"], text="  but not the tests, please ")
        second = self.phone.request_view(request)
        self.assertNotEqual(second["id"], first["id"])
        self.reply(first, choices=["a.txt"], text="")  # Late: it was for the question before.
        self.reply(second, choices=["a.txt", "b.txt"])  # One choice only here.
        self.reply(second, choices=["c.txt"])
        self.assertEqual(len(request.answers), 1)
        self.reply(second, choices=["b.txt"], text="then stop")
        self.reply(self.phone.request_view(request), choices=[], text="=2")
        self.assertEqual(answers, [[["a.txt", "b.txt", "but not the tests, please"], ["b.txt", "then stop"], "=2"]])

    def test_a_tap_for_a_question_answered_at_the_mac_does_not_answer_the_next(self):
        request, _answers = self.questions({"question": "First?"}, {"question": "Second?"})
        view = self.phone.request_view(request)
        self.session.input("mine")
        self.reply(view, choices=[], text="late")
        self.assertEqual(request.answers, ["mine"])

    def test_answer_after_the_name_sends_your_words_exactly_from_the_phone_too(self):
        _request, answers = self.questions({"question": "Which?", "options": [{"label": "one"}]})
        self.listen()
        self.say("Jarvis, answer 1")
        self.assertEqual(answers, [["1"]])

    def test_free_text_on_an_approval_allows_nothing(self):
        request, answers = self.ask()
        view = self.phone.request_view(request)
        self.reply(view, choices=["Allow"], text="yes")
        self.assertEqual(answers, [])

    def test_a_phrase_meant_for_a_question_approves_nothing_from_the_phone(self):
        read = []
        self.session.in_background = lambda run: run()
        self.session.judge = lambda question, details, said: read.append(said) or ("approve", False)
        for destructive in (False, True):
            request, answers = self.ask(destructive=destructive)
            self.listen()
            for text in ("=yes", "=approve", "answer yes", "Jarvis, answer yes", "Hey Jarvis, answer: go ahead"):
                self.say(text)
                self.listen()
            self.assertEqual((answers, read, request.remarks), ([], [], []), destructive)
            self.say("answer use yarn")
            self.listen()
            self.assertEqual((answers, read, request.remarks), ([], [], ["use yarn"]), destructive)
            self.say("no")
            self.listen()
            self.assertEqual(answers, [False])
        _request, answers = self.ask()
        self.listen()
        self.say("yes")
        self.assertEqual(answers, [True])

    def test_a_question_number_from_before_a_restart_answers_nothing(self):
        request, answers = self.questions({"question": "First?"})
        old = self.phone.request_view(request)["id"]
        restarted = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(restarted.close)
        after = Questions("q", [{"question": "Second?"}], answers.append)
        restarted.enqueue(after, restarted.fleet.primary)
        self.assertNotEqual(restarted.phone.request_view(after)["id"], old)
        restarted.phone.answer(old, None, "late", [])
        self.assertEqual(answers, [])

    def test_no_said_on_the_phone_still_declines_what_destroys_work(self):
        _request, answers = self.ask(destructive=True)
        self.say("no")
        self.assertEqual(answers, [False])

    def test_the_keyboard_and_mouse_are_granted_by_a_tap_and_never_by_voice(self):
        answers = []
        request = Approval(("hands", 1), "Take the keyboard and mouse", "tidy", answers.append)
        self.session.enqueue_own(request)
        self.session.front_changed_at = float("-inf")
        view = self.phone.request_view(request)
        self.say("okay go ahead")
        self.assertEqual(answers, [])
        self.assertIn("keyboard and mouse", view["warning"])
        self.phone.receive({"type": "answer", "request": view["id"], "allow": True})
        self.assertEqual(answers, [True])

    def test_what_cannot_be_allowed_is_not_allowed_by_a_tap_either(self):
        request, answers = self.ask(can_allow=False)
        view = self.phone.request_view(request)
        self.assertTrue(view["mac_only"])
        self.phone.receive({"type": "answer", "request": view["id"], "allow": True})
        self.assertEqual(answers, [])

    def test_the_whole_command_is_shown_before_you_allow_it(self):
        command = "echo " + "x" * 5000 + "; rm -rf build"
        request = Approval(("test", "long"), "Run a command", command, lambda allow: None, destructive=True)
        self.assertEqual(self.phone.request_view(request)["details"], command)

    def test_a_tap_meant_for_an_older_request_answers_nothing(self):
        first, _ = self.ask()
        number = self.phone.request_view(first)["id"]
        self.listen()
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
        self.listen()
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
