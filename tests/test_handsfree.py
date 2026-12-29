import fcntl
import os
import pty
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis import handsfree, mac
from jarvis.session import as_jarvis

from support import FakeSession, arguments, folder

ROOT = Path(__file__).resolve().parent.parent


class Running(unittest.TestCase):
    def test_only_one_copy_holds_the_lock_and_it_is_free_again_afterwards(self):
        home = folder(self) / "home"
        first = handsfree.claim(home)
        self.assertEqual((home / "running").read_text().split()[0], str(os.getpid()))
        self.assertIsNone(handsfree.claim(home))
        first.close()
        second = handsfree.claim(home)
        self.assertIsNotNone(second)
        second.close()

    def test_a_hands_free_start_leaves_a_running_jarvis_alone_and_calls_it_forward(self):
        home = folder(self)
        held = handsfree.claim(home)
        self.addCleanup(held.close)
        before = (home / "running").read_text()
        leader, follower = pty.openpty()
        self.addCleanup(os.close, leader)
        try:
            process = subprocess.Popen(
                [sys.executable, str(ROOT / "run-jarvis"), "--listen", "--text-only", "--engine", "claude"],
                stdin=follower, stdout=follower, stderr=subprocess.PIPE, cwd=str(folder(self)),
                env=dict(os.environ, JARVIS_HOME=str(home)))
        finally:
            os.close(follower)
        self.addCleanup(process.kill)
        said = process.communicate(timeout=20)[1]
        self.assertEqual(process.returncode, 0)
        self.assertIn(b"already running", said)
        self.assertTrue((home / "show").is_file())
        self.assertEqual((home / "running").read_text(), before)


    def test_a_second_copy_started_by_hand_is_refused(self):
        home = folder(self)
        held = handsfree.claim(home)
        self.addCleanup(held.close)
        leader, follower = pty.openpty()
        self.addCleanup(os.close, leader)
        try:
            process = subprocess.Popen(
                [sys.executable, str(ROOT / "run-jarvis"), "--text-only", "--engine", "claude"],
                stdin=follower, stdout=follower, stderr=subprocess.PIPE, cwd=str(folder(self)),
                env=dict(os.environ, JARVIS_HOME=str(home)))
        finally:
            os.close(follower)
        self.addCleanup(process.kill)
        said = process.communicate(timeout=20)[1]
        self.assertEqual(process.returncode, 1)
        self.assertIn(b"Jarvis is already running", said)


class Listening(unittest.TestCase):
    def session(self, **values):
        session = FakeSession(arguments(home=folder(self), **values))
        self.addCleanup(session.close)
        session.on_engine("ready", None)
        session.finish_speaking()
        return session

    def ready(self, session):
        session.on_audio({"event": "speech_status", "state": "ready", "message": "ok"})

    def heard(self, session, text):
        session.on_audio({"event": "utterance", "text": text, "epoch": session.epoch, "confidence": 0.95})

    def test_started_hands_free_it_listens_once_speech_is_ready(self):
        session = self.session(listen=True)
        session.speech_state = "checking"
        session.update()
        self.assertFalse(session.listening)
        self.ready(session)
        session.update()
        session.finish_speaking()
        session.update()
        self.assertTrue(session.listening)
        self.assertEqual(session.capture_mode, "listen")
        session.listening = False  # The window closed; it must not open again by itself.
        session.update()
        self.assertFalse(session.listening)

    def test_it_waits_for_the_greeting_to_finish(self):
        session = self.session(listen=True)
        self.ready(session)
        session.speak("Welcome back.")
        session.update()
        self.assertFalse(session.listening)
        session.finish_speaking()
        session.update()
        self.assertTrue(session.listening)

    def test_a_normal_start_does_not_open_the_window(self):
        session = self.session()
        self.ready(session)
        session.update()
        self.assertFalse(session.listening)

    def test_a_bare_call_asks_for_the_window_and_a_request_does_not(self):
        session = self.session()
        show = session.home / "show"
        self.heard(session, "Hey Jarvis, what is this error")
        self.assertFalse(show.exists())
        session.finish_speaking()
        session.listening = False
        session.capture(force=True)
        self.heard(session, "Hello Jarvis")
        self.assertTrue(show.exists())
        self.assertTrue(session.listening)

    def test_names_that_sound_like_jarvis_wake_it_after_a_greeting(self):
        for name in ("Javis", "Javas", "Javi", "Javies", "Javers"):
            for greeting in ("Hey", "Hello"):
                with self.subTest(greeting=greeting, name=name):
                    session = self.session()
                    self.heard(session, f"{greeting} {name}")
                    self.assertTrue(session.listening)
                    self.assertTrue((session.home / "show").exists())
                    self.assertEqual(as_jarvis(f"{greeting}, {name}. Open it"), f"{greeting}, Jarvis. Open it")

    def test_a_bare_name_or_a_near_miss_does_not_wake(self):
        for text in ("Jarvis", "Javis", "Javas", "Javi", "Javi, are you there", "Hey Java", "Hello Javier",
                     "Hey Harvey", "Hello Travis", "Hey Javascript", "Hey Javi's brother", "they Javi",
                     "I said hey Javi", "Javi stop"):
            with self.subTest(text=text):
                session = self.session()
                self.assertEqual(as_jarvis(text), text)
                self.heard(session, text)
                self.assertFalse(session.listening)
                self.assertFalse((session.home / "show").exists())

    def test_the_double_clap_follows_the_menu_setting_without_a_restart(self):
        session = self.session()
        settings = session.home / "wake.json"
        settings.write_text('{"clap": false}')
        session.on_audio({"event": "clap", "epoch": session.epoch})
        self.assertFalse(session.listening)
        self.assertFalse((session.home / "show").exists())
        settings.write_text('{"clap": true}')
        session.on_audio({"event": "clap", "epoch": session.epoch})
        self.assertTrue(session.listening)
        self.assertTrue((session.home / "show").exists())

    def test_a_damaged_settings_file_leaves_the_clap_on(self):
        home = folder(self)
        for content in ("not json", "[1]", "{}"):
            (home / "wake.json").write_text(content)
            self.assertTrue(handsfree.clap_enabled(home), content)


class FullScreen(unittest.TestCase):
    def fill(self, window="412 false", result="full", program="iTerm.app", tty="/dev/ttys004"):
        self.commands = []

        def run(command, timeout=15):
            self.commands.append(command)
            answer = window if command[0] == "osascript" else result
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch("jarvis.mac.run", run), mock.patch("jarvis.mac.helper", return_value=Path("/h/JarvisWindow")):
            return handsfree.fill_screen(tty, program)

    def test_only_the_window_holding_this_terminal_is_made_full_screen(self):
        self.assertEqual(self.fill(), "")
        self.assertEqual(self.commands[0][-1], "/dev/ttys004")
        self.assertEqual(self.commands[1], ["/h/JarvisWindow", "com.googlecode.iterm2", "412"])
        self.assertEqual(self.fill(result="already"), "")

    def test_a_window_with_other_tabs_or_panes_keeps_its_size(self):
        self.assertIn("other tabs", self.fill(window="412 true"))
        self.assertEqual(len(self.commands), 1)

    def test_an_unknown_terminal_or_tmux_is_left_alone(self):
        for program, tty in (("tmux", "/dev/ttys004"), ("", "/dev/ttys004"), ("iTerm.app", "")):
            self.assertEqual(self.fill(program=program, tty=tty), "")
            self.assertEqual(self.commands, [])

    def test_problems_are_explained_and_nothing_else_is_touched(self):
        self.assertIn("Could not find", self.fill(window=""))
        self.assertEqual(len(self.commands), 1)
        self.assertIn("Accessibility", self.fill(result="untrusted"))
        self.assertIn("Could not make", self.fill(result="refused"))
        self.assertIn("Could not make", self.fill(window=mac.MacError("not allowed")))

    def test_the_scripts_compile_and_never_press_a_toggle(self):
        self.assertNotIn("toggle", handsfree.WINDOW_SOURCE.read_text().replace("never toggles", ""))
        for application, script in handsfree.FIND.items():
            if subprocess.run(["osascript", "-e", f'id of application id "{application}"'], capture_output=True).returncode:
                continue
            out = folder(self) / "script.scpt"
            done = subprocess.run(["osacompile", "-o", str(out), "-e", script], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)

    def watched(self, **values):
        home = folder(self)
        (home / "fullscreen").write_text("")  # Left over from an earlier run.
        os.utime(home / "fullscreen", (1, 1))
        session = FakeSession(arguments(home=home, **values))
        self.addCleanup(session.close)
        filled = []
        session.full_screen = lambda: filled.append(True)
        return session, home, filled

    def test_a_hands_free_start_fills_the_screen_once(self):
        session, _, filled = self.watched(listen=True)
        session.update()
        session.update()
        self.assertEqual(len(filled), 1)

    def test_a_normal_start_waits_to_be_brought_forward(self):
        session, home, filled = self.watched()
        session.update()
        self.assertEqual(filled, [])
        os.utime(home / "fullscreen")  # Jarvis Wake brought the window forward.
        session.update()
        session.update()
        self.assertEqual(len(filled), 1)
        later = time.time() + 5
        os.utime(home / "fullscreen", (later, later))
        session.update()
        self.assertEqual(len(filled), 2)


if __name__ == "__main__":
    unittest.main()
