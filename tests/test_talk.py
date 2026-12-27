import unittest

from support import FakeSession, arguments, folder


class Talking(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.brain = self.session.fleet.primary
        self.session.finish_speaking()

    def hear(self, text, confidence=0.95):
        self.session.finish_speaking()
        self.session.utterance(text, confidence=confidence)

    def asked(self):
        return [str(message) for message in self.session.sent[self.brain.id]]

    def answer(self):
        self.session.on_engine("delta", "Sure.", self.brain)
        self.session.on_engine("done", None, self.brain)
        self.session.finish_speaking()
        self.session.update()

    def start(self):
        self.hear("Hey Jarvis, stay with me")
        self.session.finish_speaking()
        self.session.update()
        self.assertTrue(self.session.conversing and self.session.listening)

    def test_you_can_keep_talking_without_the_name(self):
        self.start()
        self.hear("what are my tasks")
        self.answer()
        self.session.deadline = 0
        self.session.update()
        self.hear("and the second one")
        self.assertEqual(sum("what are my tasks" in item for item in self.asked()), 1)
        self.assertEqual(sum("and the second one" in item for item in self.asked()), 1)

    def test_thats_all_ends_it(self):
        self.start()
        self.hear("that's all")
        self.session.finish_speaking()
        self.session.update()
        self.assertFalse(self.session.conversing or self.session.listening)
        before = len(self.asked())
        self.hear("this was for someone else")
        self.assertEqual(len(self.asked()), before)

    def test_murmurs_unclear_words_and_other_sound_are_left_alone(self):
        self.start()
        before = len(self.asked())
        self.hear("um hmm")
        self.hear("garbled words here", confidence=0.3)
        self.session.other_audio = True
        self.hear("a line from a video")
        self.assertEqual(len(self.asked()), before)
        self.assertFalse(self.session.review)

    def test_news_is_still_spoken_while_it_listens(self):
        self.start()
        self.session.announce("That's done.")
        self.assertIn("That's done.", self.session.spoken())

    def test_it_ends_after_a_quiet_spell(self):
        self.start()
        self.session.conversed -= 1000
        self.session.update()
        self.assertFalse(self.session.conversing)

    def test_turning_the_microphone_off_ends_it(self):
        self.start()
        self.session.mic = False
        self.session.update()
        self.assertFalse(self.session.conversing)


if __name__ == "__main__":
    unittest.main()
