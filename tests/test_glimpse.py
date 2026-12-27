import threading
import unittest
from unittest import mock

from jarvis import handsfree, mac

from support import FakeSession, arguments, folder

EDITOR = {"app": "Xcode", "window": "build.log", "bundle": "com.apple.dt.Xcode"}
JARVIS = {"app": "iTerm2", "window": "jarvis", "bundle": "com.googlecode.iterm2"}
SHOT = [{"type": "text", "text": "Next image: the main display."}, {"type": "image", "data": "x", "mimeType": "image/jpeg"}]


class Remembering(unittest.TestCase):
    def setUp(self):
        self.seen = dict(EDITOR)
        for name, value in (("front_window", lambda: dict(self.seen)), ("capture", lambda seen, wanted: (SHOT, [], ""))):
            patcher = mock.patch(f"jarvis.mac.{name}", value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.glimpse = mac.Glimpse(lambda seen: seen["bundle"] == JARVIS["bundle"])

    def look(self, **values):
        blocks, where = mac.look(glimpse=self.glimpse, **values)
        return blocks, blocks[0]["text"], where

    def test_it_shows_what_was_there_before_jarvis_covered_it(self):
        self.glimpse.take()
        self.seen = dict(JARVIS)
        blocks, text, where = self.look()
        self.assertIn("Xcode — build.log", text)
        self.assertIn("just before it came forward", text)
        self.assertIn("before Jarvis came forward", where)
        self.assertEqual(blocks[1:], SHOT)
        self.assertEqual(self.look(image=False)[0][1:], [])

    def test_calling_again_from_jarvis_keeps_the_earlier_picture(self):
        self.glimpse.take()
        self.seen = dict(JARVIS)
        self.glimpse.take()
        self.assertIn("Xcode", self.look()[1])

    def test_another_window_or_display_is_looked_at_live(self):
        self.glimpse.take()
        self.seen = dict(EDITOR, app="Safari", window="docs")
        self.assertIn("Safari", self.look()[1])
        self.seen = dict(JARVIS)
        self.assertIn("iTerm2", self.look(display="all")[1])

    def test_an_old_picture_is_forgotten_and_it_says_jarvis_is_in_front(self):
        self.glimpse.take()
        self.glimpse.taken -= mac.SNAPSHOT_SECONDS
        self.seen = dict(JARVIS)
        text = self.look()[1]
        self.assertNotIn("Xcode", text)
        self.assertIn(mac.JARVIS_IN_FRONT, text)
        self.assertIsNone(self.glimpse.kept)


class Calling(unittest.TestCase):
    def session(self):
        session = FakeSession(arguments(cwd=folder(self), home=folder(self)))
        self.done = threading.Event()
        self.order = []
        session.glimpse = mock.Mock(take=lambda: self.order.append("look"))
        patcher = mock.patch("jarvis.handsfree.call", lambda home: (self.order.append("come"), self.done.set()))
        patcher.start()
        self.addCleanup(patcher.stop)
        return session

    def test_it_looks_before_coming_forward(self):
        self.session().called()
        self.assertTrue(self.done.wait(2))
        self.assertEqual(self.order, ["look", "come"])

    def test_it_can_be_switched_off(self):
        session = self.session()
        session.config.write("config.json", {"remember_screen": False})
        session.called()
        self.assertEqual(self.order, ["come"])

    def test_only_jarvis_own_tab_counts_as_jarvis(self):
        with mock.patch("jarvis.mac.run", return_value="/dev/ttys001") as run:
            self.assertTrue(handsfree.in_front(JARVIS, "/dev/ttys001", "iTerm.app"))
            self.assertFalse(handsfree.in_front(JARVIS, "/dev/ttys002", "iTerm.app"))
            run.reset_mock()
            self.assertFalse(handsfree.in_front(EDITOR, "/dev/ttys001", "iTerm.app"))
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
