import base64
import hashlib
import json
import re
import shutil
import subprocess
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from jarvis import consent, music, screensaver
from jarvis.engines import Approval

from support import FakeSession, arguments, folder

CHECK = str(Path(__file__).with_name("music_extension_check.js"))
EXTENSION = Path(__file__).resolve().parent.parent / "extension" / "jarvis"


class FakePlayer:
    """The extension, as Jarvis sees it."""

    def __init__(self):
        self.order, self.closed, self.there = {}, False, True
        self.report = {"api": 2, "playing": False, "userPaused": False, "noise": False}

    def publish(self, mode, *, volume=None, start=None, stop=0, skip=0):
        self.order = {"mode": mode, "volume": volume, "start": start, "stop": stop, "skip": skip}

    def playing(self):
        return self.there and self.report["playing"]

    def connected(self):
        return self.there

    def close(self):
        self.closed = True


class Quiet(unittest.TestCase):
    """A session with a clock that only moves when the test says so."""

    def setUp(self):
        self.now = 1000.0
        for target, replacement in (("time.monotonic", lambda: self.now), ("time.time", lambda: self.now)):
            patch = mock.patch(target, replacement)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(screensaver.mac, "open_app")
        self.open_app = patch.start()
        self.addCleanup(patch.stop)
        self.session = session = FakeSession(arguments(cwd=folder(self), home=folder(self)))
        session.player = self.player = FakePlayer()
        session.speech_state = "ready"
        session.in_background = lambda run: run()
        self.saver = session.screensaver

    # --- helpers ----------------------------------------------------------------------------------------

    def tick(self, seconds=0.0):
        self.now += seconds
        self.saver.update()

    def ask(self):
        self.tick(screensaver.DELAY + 1)
        self.assertTrue(self.saver.asking)
        self.session.finish_speaking()
        self.tick(1)

    def say(self, text, confidence=0.95):
        self.session.utterance(text, confidence=confidence)
        while not self.session.events.empty():
            source, _, _, data = self.session.events.get()
            if source == "judged" and data[0] == self.session.judging:
                data[1](data[2])

    def play(self, text="Yes please."):
        self.ask()
        self.say(text)
        self.tick()
        self.player.report.update(playing=True, started=self.saver.starting["id"], result="playing")
        self.tick(1)

    def times_asked(self):
        return self.session.spoken().count(screensaver.ASK)

    def event(self, name, **values):
        self.session.on_audio({"event": name, "epoch": self.session.epoch, **values})


class Asking(Quiet):
    def test_it_asks_after_a_quiet_minute_and_not_before(self):
        self.tick(screensaver.DELAY - 5)
        self.assertFalse(self.saver.asking)
        self.tick(6)
        self.assertEqual(self.times_asked(), 1)

    def test_using_the_keyboard_or_talking_to_jarvis_starts_the_minute_again(self):
        self.tick(50)
        self.event("input")
        self.tick(50)
        self.assertFalse(self.saver.asking)
        self.session.input("/music")
        self.tick(50)
        self.assertFalse(self.saver.asking)
        self.tick(11)
        self.assertTrue(self.saver.asking)

    def test_the_delay_can_be_set(self):
        self.session.input("/music after 10")
        self.tick(11)
        self.assertTrue(self.saver.asking)

    def test_no_answer_means_no_music_and_no_second_question(self):
        self.ask()
        self.tick(screensaver.ANSWER + 1)
        self.assertFalse(self.saver.asking)
        for _ in range(20):
            self.tick(600)
        self.assertEqual(self.times_asked(), 1)
        self.assertFalse(self.saver.wanted)
        self.event("input")  # You came back and left again.
        self.tick(screensaver.DELAY + 1)
        self.assertEqual(self.times_asked(), 2)

    def test_two_questions_are_never_close_together(self):
        self.ask()
        self.tick(screensaver.ANSWER + 1)
        self.event("input")
        self.tick(screensaver.DELAY + 1)
        self.assertEqual(self.times_asked(), 1)

    def test_after_a_no_it_leaves_you_alone_for_an_hour(self):
        self.ask()
        self.say("No thanks.")
        self.assertFalse(self.saver.asking)
        self.event("input")
        self.tick(screensaver.GAP + screensaver.DELAY)
        self.assertEqual(self.times_asked(), 1)
        self.tick(screensaver.AFTER_NO)
        self.assertEqual(self.times_asked(), 2)

    def test_stop_said_to_the_question_is_a_no(self):
        self.ask()
        self.say("Jarvis stop")
        self.assertFalse(self.saver.asking)
        self.assertGreater(self.saver.snooze_until, self.now + screensaver.GAP)

    def test_talking_over_the_question_to_stop_it_is_a_no(self):
        self.tick(screensaver.DELAY + 1)
        self.session.barge_in("stop")
        self.assertFalse(self.saver.asking)
        self.assertIsNone(self.saver.starting)

    def test_when_it_does_not_ask(self):
        def blocked(name, change, undo):
            change()
            self.event("input")
            self.tick(screensaver.GAP)
            self.assertFalse(self.saver.asking, name)
            undo()

        def other(**values):
            return lambda: self.event("other_audio", **{"playing": False, **values})

        blocked("another application is playing", other(playing=True), other())
        blocked("a call", other(microphone=True), other())
        blocked("the screen is locked", other(locked=True), other())
        report = self.player.report
        blocked("music is playing", lambda: report.update(playing=True), lambda: report.update(playing=False))
        blocked("another tab is playing", lambda: report.update(noise=True), lambda: report.update(noise=False))
        session = self.session
        blocked("voice is off", lambda: setattr(session, "voice", False), lambda: setattr(session, "voice", True))
        blocked("the microphone is off", lambda: setattr(session, "mic", False), lambda: setattr(session, "mic", True))
        blocked("switched off", lambda: session.input("/music off"), lambda: session.input("/music on"))
        self.session.config.write("config.json", {})  # As if the extension had never been seen.
        blocked("never connected", lambda: setattr(self.player, "there", False), lambda: None)
        self.assertEqual(self.times_asked(), 0)

    def test_the_music_command_says_why_it_would_not_ask(self):
        self.event("other_audio", playing=False, microphone=True)
        logged = []
        self.session.log = lambda kind, text: logged.append(text)
        self.session.input("/music")
        self.assertIn("not asking now: another application has a microphone open", logged[-1])

    def test_it_is_not_asked_while_an_approval_waits(self):
        self.session.input("Do the thing.")
        self.session.on_engine("approval", Approval(1, "Run a command", "make", lambda _: None))
        self.session.finish_speaking()
        self.tick(screensaver.GAP)
        self.assertFalse(self.saver.asking)


class Answering(Quiet):
    def test_a_natural_yes_starts_what_was_there(self):
        for reply in ("Yes.", "Yeah, sure.", "Hey Jarvis, yes please."):
            self.setUp()
            self.ask()
            self.say(reply)
            self.tick()
            self.assertEqual((self.player.order["mode"], self.player.order["start"]["query"]), ("play", ""), reply)

    def test_what_you_name_is_searched_for(self):
        for reply, query in (("Yes, play some jazz.", "jazz"), ("Play Arijit Singh", "arijit singh"),
                             ("Sure, put on lofi beats please", "lofi beats"), ("Yeah play some music", "")):
            self.setUp()
            self.ask()
            self.say(reply)
            self.tick()
            self.assertEqual(self.player.order["start"]["query"], query, reply)

    def test_a_longer_reply_is_read(self):
        read = []
        self.saver.judge = lambda reply: read.append(reply) or ("yes", "Arijit Singh")
        self.ask()
        self.say("Sure, something by Arijit would be really nice")
        self.tick()
        self.assertEqual(self.player.order["start"]["query"], "Arijit Singh")
        self.assertEqual(len(read), 1)

    def test_an_unclear_or_conditional_reply_starts_nothing(self):
        self.saver.judge = lambda reply: ("unclear", "")
        self.ask()
        for reply in ("Yeah no, wait.", "Okay, but which music would that be then"):
            self.say(reply)
            self.tick()
            self.assertIsNone(self.player.order["start"], reply)

    def test_background_talk_is_not_an_answer(self):
        self.ask()
        self.say("We should ship it on Monday.")
        self.tick()
        self.assertTrue(self.saver.asking)
        self.assertIsNone(self.player.order["start"])
        self.assertEqual(self.session.sent[self.session.selected and self.session.fleet.focused.id], [])

    def test_a_request_instead_of_an_answer_is_still_a_request(self):
        self.ask()
        self.say("Hey Jarvis, run the tests")
        self.tick()
        self.assertFalse(self.saver.asking)
        self.assertIn("run the tests", json.dumps(self.session.sent))
        self.say("yes")
        self.assertIsNone(self.saver.starting)

    def test_an_approval_that_arrives_takes_the_question_away_and_a_yes_does_not_approve_it(self):
        answers = []
        self.session.input("Do the thing.")
        self.session.on_engine("done", None)
        self.session.finish_speaking()
        self.session.listening = False
        self.ask()
        self.session.on_engine("approval", Approval(1, "Run a command", "make", answers.append))
        self.assertFalse(self.saver.asking)
        self.session.finish_speaking()
        self.now += 1
        for stray in ("Yes.", "Yeah, play some jazz."):
            self.say(stray)
        self.assertEqual(answers, [], "it may have been said to the music question")
        self.session.finish_speaking()  # The reminder to start with the name.
        self.say("Jarvis, yes.")
        self.assertEqual(len(answers), 1)
        self.assertIsNone(self.saver.starting)

    def test_just_after_an_unanswered_question_an_approval_still_needs_the_name(self):
        answers = []
        self.ask()
        self.tick(screensaver.ANSWER + 1)
        self.session.input("Do the thing.")
        self.session.on_engine("approval", Approval(1, "Run a command", "make", answers.append))
        self.session.finish_speaking()
        self.now += 1
        self.say("Yes.")
        self.assertEqual(answers, [])
        self.now += consent.REPLY_WINDOW
        self.session.finish_speaking()
        self.session.asked_at = self.now
        self.say("Yes.")
        self.assertEqual(len(answers), 1)


class Playing(Quiet):
    def test_it_listens_only_for_its_name_over_music_and_pauses_when_spoken_to(self):
        self.play()
        self.assertEqual((self.session.capture_mode, self.player.order["mode"]), ("music", "play"))
        self.event("spotted", action="wake")
        self.tick()
        self.assertTrue(self.session.listening)
        self.assertEqual((self.session.capture_mode, self.player.order["mode"]), ("listen", "quiet"))

    def test_it_pauses_to_speak_and_comes_back_when_things_settle(self):
        self.play()
        self.session.speak("Here is what I found.")
        self.tick()
        self.assertEqual(self.player.order["mode"], "quiet")
        self.session.finish_speaking()
        self.tick(screensaver.SETTLE + 1)
        self.assertEqual(self.player.order["mode"], "quiet", "not straight back")
        self.tick(screensaver.DELAY)
        self.tick(screensaver.SETTLE)
        self.assertEqual(self.player.order["mode"], "play")

    def test_saying_stop_the_music_ends_it(self):
        for said in ("Jarvis, stop the music.", "Hey Jarvis, turn off the music", "Turn the music off, Jarvis",
                     "Jarvis, stop the music for a minute"):
            self.setUp()
            self.play()
            self.say(said)
            self.tick()
            self.assertFalse(self.saver.wanted, said)
            self.assertGreater(self.player.order["stop"], 0, said)
            self.assertEqual(self.player.order["mode"], "idle", said)

    def test_stop_heard_over_the_music_ends_it(self):
        self.play()
        self.event("spotted", action="music")
        self.tick()
        self.assertGreater(self.player.order["stop"], 0)
        self.assertFalse(self.saver.wanted)

    def test_a_plain_stop_or_pause_only_hushes_it(self):
        for how in (lambda: self.say("Jarvis stop"), lambda: self.say("Jarvis, pause the music."),
                    lambda: self.event("spotted", action="stop")):
            self.setUp()
            self.play()
            how()
            self.tick()
            self.assertTrue(self.saver.wanted)
            self.assertEqual((self.player.order["mode"], self.player.order["stop"]), ("quiet", 0))

    def test_stopping_over_jarvis_voice_tells_stop_from_stop_the_music(self):
        for action, kept in (("stop", True), ("music", False)):
            self.setUp()
            self.play()
            self.session.speak("Here is what I found.")
            self.assertTrue(self.session.audio_messages[-1]["music"])
            self.session.barge_in(action)
            self.assertEqual(self.saver.wanted, kept, action)

    def test_with_no_music_of_ours_stopping_the_music_is_a_request_like_any_other(self):
        self.say("Hey Jarvis, stop the music")
        self.assertIn("stop the music", json.dumps(self.session.sent))
        self.assertEqual(self.saver.stopped, 0)


    def test_beats_do_not_count_as_claps(self):
        self.play()
        self.event("clap")
        self.assertFalse(self.session.listening)

    def test_if_youtube_music_is_closed_it_is_opened(self):
        self.saver.settings()
        self.tick()  # Seen connected once.
        self.player.there = False
        with mock.patch.object(screensaver, "APP", Path(__file__)):
            self.ask()
        self.say("Yes.")
        self.open_app.assert_called_once_with("YouTube Music")
        self.tick(screensaver.START_WAIT + 1)
        self.assertIn("can't reach YouTube Music", self.session.spoken()[-1])

    def test_failures_are_said(self):
        for report, words in (({"result": "notfound"}, "couldn't find qqqq"), ({"result": "failed"}, "didn't start"),
                              ({"api": None}, "Reload")):
            self.setUp()
            self.ask()
            self.say("Play qqqq")
            self.tick()
            self.player.report.update({"started": self.saver.starting["id"], **report})
            self.tick()
            self.assertIn(words, self.session.spoken()[-1])
            self.assertTrue(self.saver.wanted, "only you end a yes")

    def test_it_can_be_switched_off_and_on_and_the_volume_set(self):
        self.play()
        self.session.input("/music off")
        self.tick()
        self.assertEqual(self.player.order["mode"], "off")
        self.assertIs(self.session.config.read("config.json", {})["music"], False)
        self.session.input("/music 40%")
        self.session.input("/music on")
        self.tick()
        self.assertEqual(self.player.order["volume"], 0.4)
        self.session.input("/music default")
        self.tick()
        self.assertIsNone(self.player.order["volume"])
        self.session.close()
        self.assertTrue(self.player.closed)

    def test_the_old_off_switch_still_counts(self):
        self.session.config.write("config.json", {"thinking_music": False})
        self.tick(screensaver.DELAY + 1)
        self.assertFalse(self.saver.asking)


class UntilYouSayStop(Quiet):
    """One yes lasts. Nothing but "stop the music" or /music off ends it."""

    def hushed(self):
        """The music was playing, then you talked to Jarvis."""
        self.play()
        self.session.speak("Here is what I found.")
        self.tick()
        self.player.report.update(playing=False)
        self.session.finish_speaking()
        self.tick(1)

    def test_it_comes_back_after_a_quiet_minute_and_not_before(self):
        self.hushed()
        self.tick(screensaver.DELAY - 5)
        self.assertEqual(self.player.order["mode"], "quiet")
        self.tick(6)
        self.tick(screensaver.SETTLE)
        self.assertEqual(self.player.order["mode"], "play")
        self.assertEqual(self.times_asked(), 1)

    def test_using_the_keyboard_does_not_hold_it_back(self):
        self.hushed()
        for _ in range(14):
            self.event("input")
            self.tick(5)
        self.assertEqual(self.player.order["mode"], "play")

    def test_a_page_with_nothing_to_carry_on_is_asked_to_start_without_a_word(self):
        self.hushed()
        spoken = len(self.session.spoken())
        self.tick(screensaver.DELAY)
        self.tick(screensaver.SETTLE)
        self.assertIsNone(self.player.order["start"], "a moment to carry on by itself first")
        self.tick(screensaver.NUDGE)
        self.tick()
        self.assertEqual(self.player.order["start"]["query"], "")
        self.player.report.update(started=self.saver.starting["id"], result="failed")
        for _ in range(10):
            self.tick(60)
        self.assertIsNone(self.player.order["start"], "one try until you next talk")
        self.assertTrue(self.saver.wanted)
        self.assertEqual(len(self.session.spoken()), spoken, "nobody asked, so nothing is said")

    def test_a_pause_you_made_in_youtube_music_is_left_alone_and_nothing_is_asked(self):
        self.play()
        self.player.report.update(playing=False, userPaused=True)
        for _ in range(20):
            self.event("input")
            self.tick(600)
        self.assertIsNone(self.player.order["start"])
        self.assertTrue(self.saver.wanted)
        self.assertEqual(self.times_asked(), 1)

    def test_it_does_not_start_into_a_call_a_video_or_a_locked_room(self):
        for values in ({"microphone": True}, {"playing": True}, {"locked": True}):
            self.setUp()
            self.hushed()
            self.event("other_audio", **{"playing": False, **values})
            for _ in range(5):
                self.tick(screensaver.DELAY)
            self.assertEqual(self.player.order["mode"], "quiet", values)
            self.assertIsNone(self.player.order["start"], values)
            self.event("other_audio", playing=False)
            for _ in range(3):
                self.tick(screensaver.DELAY)
            self.tick()
            self.assertIsNotNone(self.player.order["start"], values)

    def test_a_closed_app_is_not_opened_again_and_nothing_is_asked(self):
        self.hushed()
        self.player.there = False
        for _ in range(5):
            self.tick(screensaver.GAP)
        self.open_app.assert_not_called()
        self.assertEqual(self.times_asked(), 1)

    def again(self):
        """Jarvis restarted, with the same settings."""
        config = self.session.config.read("config.json", {})
        self.now += 5
        self.setUp()
        self.session.config.write("config.json", config)
        self.saver = self.session.screensaver = screensaver.ScreenSaver(self.session)

    def test_a_yes_survives_a_restart_and_starts_after_the_quiet_minute(self):
        self.play()
        self.again()
        self.player.report.update(playing=False)
        self.tick(screensaver.DELAY - 5)
        self.assertIsNone(self.player.order["start"])
        self.tick(6)
        self.tick(screensaver.NUDGE)
        self.tick()
        self.assertIsNotNone(self.player.order["start"])
        self.assertEqual(self.times_asked(), 0)

    def test_after_stop_it_does_not_ask_for_an_hour_even_across_a_restart(self):
        for end in ("Jarvis, stop the music", "/music off"):
            self.setUp()
            self.play()
            if end.startswith("/"):
                self.session.input(end)
                self.session.input("/music on")
                self.assertFalse(self.saver.wanted, end)
                continue
            self.say(end)
            self.again()
            self.assertFalse(self.saver.wanted)
            self.tick(screensaver.GAP)
            self.assertEqual(self.times_asked(), 0)
            self.tick(screensaver.AFTER_NO)
            self.assertEqual(self.times_asked(), 1)

class Reading(unittest.TestCase):
    def test_anything_but_a_clear_answer_is_unclear(self):
        def answered(output):
            with mock.patch.object(consent.subprocess, "run", return_value=mock.Mock(stdout=output)):
                return consent.judge_music("sure, some jazz")

        good = {"structured_output": {"verdict": "yes", "query": " jazz  music "}}
        self.assertEqual(answered(json.dumps(good)), ("yes", "jazz music"))
        for output in ("", "not json", "{}", json.dumps({"structured_output": {"verdict": "maybe", "query": ""}})):
            self.assertEqual(answered(output), ("unclear", ""), output)


class Server(unittest.TestCase):
    def setUp(self):
        self.player = music.Player(port=0)
        self.addCleanup(self.player.close)

    def ask(self, origin=music.EXTENSION, host=None, **body):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.player.port}/music", data=json.dumps(body).encode(),
            headers={"Origin": origin, **({"Host": host} if host else {})}, method="POST")
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    def test_only_the_extension_is_answered(self):
        for values in ({"origin": "https://example.com"}, {"origin": "null"},
                       {"host": f"evil.example:{self.player.port}"}):
            with self.assertRaises(urllib.error.HTTPError) as refused:
                self.ask(seq=-1, **values)
            self.assertEqual(refused.exception.code, 403)
        self.assertFalse(self.player.connected())
        self.assertEqual(self.ask(seq=-1, playing=True)["mode"], "idle")
        self.assertTrue(self.player.playing())

    def test_a_waiting_question_is_answered_when_the_order_changes(self):
        replies = []
        waiting = threading.Thread(target=lambda: replies.append(self.ask(seq=0, wait=True)))
        waiting.start()
        waiting.join(0.3)
        self.assertEqual(replies, [])
        self.player.publish("play", start={"id": 5, "query": "jazz"})
        waiting.join(3)
        self.assertEqual((replies[0]["mode"], replies[0]["seq"]), ("play", 1))
        self.assertEqual((replies[0]["start"], replies[0]["stop"]), ({"id": 5, "query": "jazz"}, 0))


class NextSong(Quiet):
    def test_a_spoken_skip_reaches_the_page(self):
        self.play()
        self.player.report.update(skips=True, track=True)
        self.say("Jarvis, skip this song.")
        self.tick()
        self.assertGreater(self.player.order["skip"], 0)

    def test_skip_this_is_the_song_only_while_music_is_on(self):
        self.assertFalse(self.saver.skip_phrase("next song"))
        self.play()
        for said in ("next song", "skip this", "play the next track"):
            self.assertTrue(self.saver.skip_phrase(said), said)
        self.session.requests.append(object())
        self.assertFalse(self.saver.skip_phrase("skip this"))
        self.assertTrue(self.saver.skip_phrase("skip this song"))
        self.session.requests.clear()
        self.assertFalse(self.saver.skip_phrase("skip the tests"))

    def test_an_older_extension_is_named_and_nothing_is_sent(self):
        self.play()
        self.assertIn("Reload", self.saver.skip())
        self.tick()
        self.assertEqual(self.player.order["skip"], 0)


class Manifest(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((EXTENSION / "manifest.json").read_text())

    def test_it_reaches_only_what_its_features_need(self):
        """Widen this only for a feature that needs it, and say so in its notes. Browser control needs every
        site; nothing runs in a page until Jarvis asks, and no web page can talk to the extension."""
        self.assertEqual(self.manifest["name"], "Jarvis")
        self.assertEqual(self.manifest["host_permissions"], ["<all_urls>"])
        self.assertEqual(sorted(self.manifest["permissions"]), [
            "alarms", "bookmarks", "debugger", "downloads", "history", "nativeMessaging", "scripting", "sessions",
            "tabGroups", "tabs", "webNavigation"])
        self.assertEqual([entry["matches"] for entry in self.manifest["content_scripts"]],
                         [["https://music.youtube.com/*"]])
        for key in ("optional_permissions", "optional_host_permissions", "externally_connectable",
                    "web_accessible_resources"):
            self.assertNotIn(key, self.manifest)

    def test_jarvis_answers_the_id_its_key_gives(self):
        digest = hashlib.sha256(base64.b64decode(self.manifest["key"])).hexdigest()[:32]
        identifier = "".join(chr(ord("a") + int(digit, 16)) for digit in digest)
        self.assertEqual(music.EXTENSION, f"chrome-extension://{identifier}")

    def test_every_file_it_loads_is_there(self):
        worker = self.manifest["background"]["service_worker"]
        files = [worker, *re.findall(r'importScripts\("([^"]+)"\)', (EXTENSION / worker).read_text())]
        files += [name for entry in self.manifest["content_scripts"] for name in entry["js"]]
        self.assertIn("features/youtube-music/background.js", files)
        for name in files:
            self.assertTrue((EXTENSION / name).is_file(), name)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Extension(unittest.TestCase):
    def test_its_rules(self):
        result = subprocess.run(["node", CHECK], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_its_worker_receives_orders_and_stops_when_jarvis_quits(self):
        player = music.Player(port=0)
        worker = subprocess.Popen(["node", CHECK, str(player.port)], stdout=subprocess.PIPE, text=True)
        watchdog = threading.Timer(15, worker.kill)
        watchdog.start()
        try:
            read = lambda: json.loads(worker.stdout.readline())
            first = read()
            self.assertEqual((first["mode"], first["start"]), ("idle", None))
            player.publish("play", start={"id": 5, "query": ""})
            order = read()
            self.assertEqual((order["mode"], order["start"]["id"]), ("play", 5))
            player.publish("play", start={"id": 5, "query": ""}, skip=7)
            self.assertEqual(read()["skip"], 7)
            player.publish("quiet", skip=7)
            order = read()
            self.assertEqual((order["mode"], order["skip"]), ("quiet", 0), "asked of a page once")
            player.close()
            self.assertEqual(read()["mode"], "idle")
        finally:
            watchdog.cancel()
            worker.kill()
            worker.wait()
            worker.stdout.close()


if __name__ == "__main__":
    unittest.main()
