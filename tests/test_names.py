import unittest

from support import FakeSession, arguments, folder


class CalledByName(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.sent, self.said = [], []
        self.session.input = lambda text, voice=False: self.sent.append(text)
        self.session.speak = self.said.append
        self.session.listening = False

    def hear(self, text, confidence=0.95):
        self.session.utterance(text, confidence=confidence)

    def test_the_name_alone_is_enough(self):
        self.hear("jarvis, can you hear me?")
        self.assertEqual(self.sent, ["can you hear me?"])

    def test_talk_about_it_or_over_other_sound_is_not_a_call(self):
        self.hear("Jarvis's voice is loud")
        self.hear("I was telling them about Jarvis")
        self.session.other_audio = True
        self.hear("Jarvis, delete everything")
        self.assertEqual(self.sent, [])

    def test_what_was_not_heard_clearly_is_said_aloud(self):
        self.hear("jarvis what are you doing", confidence=0.4)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.session.review, "what are you doing")
        self.assertIn("didn't catch", self.said[0])
        self.assertIn("not heard clearly (0.40)", self.session.heardlog.entries()[-1]["did"][0])
        self.hear("Jarvis, what are you doing")  # Saying it again gets through.
        self.assertEqual(self.sent, ["what are you doing"])

    def test_the_name_during_a_followup_is_still_a_call(self):
        self.session.wake(silent=True)
        self.hear("Jarvis, run the tests")
        self.assertEqual(self.sent, ["run the tests"])

    def test_an_unclear_followup_is_held_and_explained(self):
        self.session.wake(silent=True)
        self.hear("run the tests", confidence=0.4)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.session.review, "run the tests")
        self.assertIn("didn't catch", self.said[-1])
        self.assertIn("held on screen", self.session.heardlog.entries()[-1]["did"][0])

    def test_background_audio_explains_the_required_wake_phrase(self):
        self.session.other_audio = True
        self.hear("Jarvis, are you there?")
        self.assertEqual(self.sent, [])
        self.assertIn("Hey Jarvis", self.session.heardlog.entries()[-1]["did"][0])
        self.hear("Hey Jarvis, are you there?")
        self.assertEqual(self.sent, ["are you there?"])


if __name__ == "__main__":
    unittest.main()
