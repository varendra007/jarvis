import unittest
from unittest import mock

from jarvis import handsfree, mac
from jarvis.engines import Approval, Questions

from support import FakeSession, arguments, folder


class Notices(unittest.TestCase):
    def session(self, **values):
        session = FakeSession(arguments(cwd=folder(self), home=folder(self), **values))
        self.posted = []
        session.notifier = self.posted.append
        return session

    def test_waiting_approvals_and_questions_are_announced_without_their_details(self):
        session = self.session()
        session.on_engine("approval", Approval(1, "Run a command", "rm -rf secret-folder", lambda _: None))
        session.on_engine("question", Questions(2, [{"question": "Which password?"}], lambda _: None))
        self.assertEqual(len(self.posted), 1, "one at a time")
        self.assertIn("waiting for your approval", self.posted[0])
        session.front_changed_at = float("-inf")
        session.decide(False)
        self.assertEqual(len(self.posted), 2)
        self.assertIn("has a question", self.posted[1])
        self.assertNotIn("secret", " ".join(self.posted))
        self.assertNotIn("password", " ".join(self.posted))

    def test_an_agent_that_finishes_or_fails_is_announced(self):
        session = self.session()
        label = session.fleet.primary.label
        session.input("Do the thing.")
        session.on_engine("delta", "Done, all good.")
        session.on_engine("done", None)
        session.input("Do another.")
        session.on_engine("error", "It broke: token=abc")
        session.on_engine("done", None)
        self.assertEqual(self.posted, [f"{label} finished.", f"{label} failed."])

    def test_an_agent_that_exits_is_announced(self):
        session = self.session()
        session.on_process(session.fleet.primary, "exit", 1)
        self.assertEqual(self.posted, [f"{session.fleet.primary.label} failed."])

    def test_jarvis_own_replies_are_not(self):
        session = self.session(engine=None, brain=True)
        session.input("Hello there.")
        session.on_engine("delta", "Hello.")
        session.on_engine("done", None)
        self.assertEqual(self.posted, [])

    def test_they_can_be_switched_off(self):
        session = self.session()
        session.config.write("config.json", {"notifications": False})
        session.on_engine("approval", Approval(1, "Run a command", "make", lambda _: None))
        self.assertEqual(self.posted, [])


class Posting(unittest.TestCase):
    def test_not_while_you_are_looking_at_jarvis(self):
        with mock.patch("jarvis.mac.front_window", return_value={}), mock.patch("jarvis.mac.notify") as notify:
            with mock.patch("jarvis.handsfree.in_front", return_value=True):
                handsfree.tell("Nova finished.", "/dev/ttys001", "iTerm.app")
            notify.assert_not_called()
            with mock.patch("jarvis.handsfree.in_front", return_value=False):
                handsfree.tell("Nova finished.", "/dev/ttys001", "iTerm.app")
            notify.assert_called_once_with("Nova finished.")

    def test_it_still_posts_when_the_front_window_is_unknown(self):
        with mock.patch("jarvis.mac.front_window", side_effect=mac.MacError("no")):
            with mock.patch("jarvis.mac.notify") as notify:
                handsfree.tell("Nova failed.", "/dev/ttys001", "iTerm.app")
        notify.assert_called_once_with("Nova failed.")


if __name__ == "__main__":
    unittest.main()
