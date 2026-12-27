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

from jarvis import music
from jarvis.engines import Approval

from support import FakeSession, arguments, folder

CHECK = str(Path(__file__).with_name("music_extension_check.js"))
EXTENSION = Path(__file__).resolve().parent.parent / "extension" / "jarvis"


class FakePlayer:
    def __init__(self):
        self.orders, self.audible, self.closed = [], False, False

    def publish(self, mode, *, volume=None, allow=False, may_start=True):
        order = {"mode": mode, "volume": volume, "allow": allow, "may_start": may_start}
        if not self.orders or allow or order != self.orders[-1]:
            self.orders.append(order)

    def playing(self):
        return self.audible

    def connected(self):
        return True

    def close(self):
        self.closed = True


class When(unittest.TestCase):
    def session(self, **values):
        session = FakeSession(arguments(cwd=folder(self), home=folder(self), **values))
        session.player = FakePlayer()
        return session

    def tick(self, session, later=2.0):
        session.pump_music()
        session.music_due = (session.music_due[0], session.music_due[1] - later)
        session.pump_music()
        return session.player.orders[-1]["mode"]

    def thinking(self):
        session = self.session()
        session.input("Do the thing.")
        self.assertEqual(self.tick(session), "thinking")
        session.player.audible = True
        return session

    def heard(self, session, event, **values):
        session.on_audio({"event": event, "epoch": session.epoch, **values})

    def test_it_waits_a_moment_before_playing(self):
        session = self.session()
        session.input("Do the thing.")
        session.pump_music()
        self.assertEqual(session.music_mode, "idle")
        self.assertEqual(self.tick(session), "thinking")
        session.on_engine("done", None)
        session.listening = False
        self.assertEqual(self.tick(session), "idle")

    def test_speech_approvals_and_listening_silence_it_at_once(self):
        session = self.thinking()
        session.speak("Here is what I found.")
        session.pump_music()
        self.assertEqual(session.music_mode, "quiet")
        session.finish_speaking()
        session.pump_music()
        self.assertEqual(session.music_mode, "quiet", "not back between two sentences")
        self.assertEqual(self.tick(session), "thinking")
        session.on_engine("approval", Approval(1, "Run a command", "make", lambda _: None))
        session.finish_speaking()
        self.assertEqual(self.tick(session), "quiet")
        session.decide(False)
        session.finish_speaking()
        self.assertEqual(self.tick(session), "thinking")
        session.wake(silent=True)
        self.assertEqual(self.tick(session), "quiet")

    def test_it_stops_while_you_talk_and_gives_up_if_it_keeps_hearing_something(self):
        session = self.thinking()
        for expected in ("thinking", "quiet"):
            self.heard(session, "speech_activity")
            self.assertEqual(self.tick(session), "quiet")
            session.transcribing = False
            self.assertEqual(self.tick(session), expected)

    def test_a_stray_sound_while_idle_leaves_your_music_alone(self):
        session = self.session()
        session.player.audible = True
        self.heard(session, "speech_activity")
        self.assertEqual(self.tick(session), "idle")

    def test_jarvis_stop_and_voice_off_mean_no_thinking_music(self):
        session = self.thinking()
        session.utterance("Jarvis stop", confidence=0.95)
        self.assertEqual(self.tick(session), "idle")
        session = self.session()
        session.voice = False
        session.input("Do the thing.")
        self.assertEqual(self.tick(session), "idle")

    def test_no_new_song_over_another_application(self):
        session = self.session()
        session.on_audio({"event": "other_audio", "playing": True})
        session.input("Do the thing.")
        self.tick(session)
        self.assertFalse(session.player.orders[-1]["may_start"])

    def test_beats_do_not_count_as_claps(self):
        session = self.session()
        session.player.audible = True
        session.on_audio({"event": "clap", "epoch": session.epoch})
        self.assertFalse(session.listening)

    def test_it_can_be_switched_off_and_on_and_the_volume_set(self):
        session = self.thinking()
        session.input("/music off")
        self.assertEqual(self.tick(session), "off")
        self.assertIs(session.config.read("config.json", {})["thinking_music"], False)
        session.input("/music 40%")
        session.input("/music on")
        self.assertEqual(self.tick(session), "thinking")
        self.assertEqual(session.player.orders[-1]["volume"], 0.4)
        self.assertEqual([order["allow"] for order in session.player.orders].count(True), 1)
        session.input("/music default")
        self.assertIsNone(self.tick(session) and session.player.orders[-1]["volume"])
        session.close()
        self.assertTrue(session.player.closed)

    def test_saying_it_works_but_other_music_requests_reach_jarvis(self):
        session = self.thinking()
        session.utterance("Turn off the music in Spotify", confidence=0.95)
        self.assertNotIn("thinking_music", session.config.read("config.json", {}))
        for phrase, expected in (("Music off.", False), ("Hey Jarvis, turn on the thinking music", True),
                                 ("Jarvis, stop the thinking music", False)):
            session.utterance(phrase, confidence=0.95)
            self.assertIs(session.config.read("config.json", {})["thinking_music"], expected, phrase)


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
        self.player.publish("thinking")
        waiting.join(3)
        self.assertEqual((replies[0]["mode"], replies[0]["seq"]), ("thinking", 1))


class Manifest(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((EXTENSION / "manifest.json").read_text())

    def test_it_reaches_only_what_music_control_needs(self):
        """Widen this only for a feature that needs it, and say so in its notes."""
        self.assertEqual(self.manifest["name"], "Jarvis")
        self.assertEqual(self.manifest["host_permissions"], ["http://127.0.0.1/*"])
        self.assertEqual([entry["matches"] for entry in self.manifest["content_scripts"]],
                         [["https://music.youtube.com/*"]])
        for key in ("permissions", "optional_permissions", "optional_host_permissions", "externally_connectable",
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
            self.assertEqual((first["mode"], first["mayStart"]), ("idle", True))
            player.publish("thinking")
            self.assertEqual(read()["mode"], "thinking")
            player.close()
            self.assertEqual(read()["mode"], "idle")
        finally:
            watchdog.cancel()
            worker.kill()
            worker.wait()
            worker.stdout.close()


if __name__ == "__main__":
    unittest.main()
