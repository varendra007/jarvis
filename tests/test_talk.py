import unittest

from jarvis.bridge import Call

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
        self.hear("which task comes first")
        self.answer()
        self.session.deadline = 0
        self.session.update()
        self.hear("and the second one")
        self.assertEqual(sum("which task comes first" in item for item in self.asked()), 1)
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


class InYourOwnWords(unittest.TestCase):
    """What the brain can do once it has understood you, whatever words you used."""

    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.finish_speaking()

    def use(self, tool, **values):
        call = Call(tool, values)
        self.session.brain.handle(call)
        return call.content[0]["text"], call.is_error

    def test_conversation_quiet_speech_and_replies(self):
        self.use("jarvis_setting", what="conversation", value="on")
        self.assertTrue(self.session.conversing)
        self.assertIn("Conversation mode is on", self.session.brain.context())
        self.use("jarvis_setting", what="conversation", value="off")
        self.assertFalse(self.session.conversing)
        self.use("jarvis_setting", what="quiet", value="on")
        self.assertTrue(self.session.mind.quiet)
        self.use("jarvis_setting", what="replies", value="full")
        self.assertEqual(self.session.voice_replies, "verbose")
        self.use("jarvis_setting", what="speech", value="off")
        self.assertFalse(self.session.voice)

    def test_a_value_that_does_not_fit_is_refused(self):
        self.assertTrue(self.use("jarvis_setting", what="quiet", value="full")[1])
        self.assertTrue(self.use("jarvis_setting", what="lookup", value="off")[1])

    def test_stopping_a_lookup(self):
        self.use("look_up", question="Which release is newest?")
        self.assertFalse(self.use("jarvis_setting", what="lookup", value="off")[1])
        self.assertEqual(self.session.progress.jobs, {})

    def test_briefing_status_and_music(self):
        self.use("add_task", task="call the bank")
        self.assertIn("Do not repeat", self.use("briefing")[0])
        self.assertTrue(any("call the bank" in line for line in self.session.spoken()))
        self.assertIn("Nothing is being worked on", self.use("status_report")[0])
        text, failed = self.use("music", action="play", query="lofi")
        self.assertTrue(failed, text)

    def test_any_wording_of_stop_gives_the_mouse_back(self):
        self.session.hands.granted = True
        self.session.utterance("no no wait, that's the wrong window", confidence=0.9)
        self.assertFalse(self.session.hands.granted)


if __name__ == "__main__":
    unittest.main()
