"""Talking with Jarvis: replies said as they are written, and words it is not sure of."""

import time
import unittest
from unittest import mock

from jarvis.engines import Approval, Questions
from jarvis.session import UNSURE

from support import FakeSession, arguments, folder


class Natural(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.brain = self.session.fleet.primary
        self.session.finish_speaking()
        self.session.audio_messages.clear()

    def hear(self, text, confidence=0.95):
        self.session.utterance(text, confidence=confidence)

    def write(self, text):
        self.session.on_engine("delta", text, self.brain)

    def done(self):
        self.session.on_engine("segment", None, self.brain)
        self.session.on_engine("done", None, self.brain)

    def asked(self):
        return [str(message) for message in self.session.sent[self.brain.id]]


class SaidAsWritten(Natural):
    def test_the_first_sentence_does_not_wait_for_the_rest(self):
        self.hear("Hey Jarvis, how was the build?")
        self.assertNotIn("jarvis-voice", self.asked()[-1])  # Nothing is written twice.
        self.write("It went through this time. The slow ")
        self.assertEqual(self.session.spoken(), ["It went through this time."])
        self.write("part was the tests.")
        self.done()
        self.session.finish_speaking()
        self.assertEqual(self.session.spoken(), ["It went through this time.", "The slow part was the tests."])
        self.assertEqual(self.session.last_said, "It went through this time. The slow part was the tests.")

    def test_one_answer_has_no_pause_inside_it_and_one_after_it(self):
        self.session.pause = 30
        self.session.quiet_until = 0.0
        self.hear("Hey Jarvis, how was the build?")
        self.write("It went through this time. ")
        self.session.finish_speaking()  # It has caught up with what is written so far.
        self.write("The slow part was the tests. ")
        self.assertEqual(len(self.session.spoken()), 2)
        self.done()
        self.session.finish_speaking()
        self.session.speak("Something else entirely.")
        self.assertEqual(len(self.session.spoken()), 2)

    def test_stop_ends_the_rest_of_the_answer(self):
        self.hear("Hey Jarvis, how was the build?")
        self.write("It went through this time. ")
        self.session.barge_in("stop")
        self.write("The slow part was the tests. ")
        self.done()
        self.session.finish_speaking()
        self.assertEqual(self.session.spoken(), ["It went through this time."])

    def test_an_error_already_said_as_written_is_not_said_again(self):
        self.hear("Hey Jarvis, how was the build?")
        self.write("API Error: the service is overloaded. Try again shortly.")
        self.session.on_engine("error", "API Error: the service is overloaded. Try again shortly.", self.brain)
        self.done()
        self.session.finish_speaking()
        self.assertEqual(" ".join(self.session.spoken()),
                         "API Error: the service is overloaded. Try again shortly.")

    def test_an_error_that_was_not_written_is_still_said(self):
        self.hear("Hey Jarvis, how was the build?")
        self.write("Let me look. ")
        self.session.on_engine("error", "The connection dropped.", self.brain)
        self.done()
        self.session.finish_speaking()
        self.assertIn("The connection dropped.", " ".join(self.session.spoken()))

    def test_stop_reaches_it_while_an_agent_is_on_screen(self):
        self.hear("Hey Jarvis, start on the build")
        worker = self.session.conductor.spawn(self.session.args.cwd, "Build it", engine="claude")
        self.session.fleet.focus_id = worker.id
        self.write("I've started on that now. ")
        self.session.silence_reply()
        self.write("There is a good deal more to say. ")
        self.done()
        self.session.finish_speaking()
        self.assertNotIn("There is a good deal more to say.", self.session.spoken())

    def test_what_led_up_to_a_question_is_said_before_it(self):
        self.hear("Hey Jarvis, message Sam")
        self.write("I found two people called Sam. One is at work. ")
        self.session.enqueue(Questions(1, [{"question": "Which one?", "options": []}], lambda answers: None), self.brain)
        self.session.finish_speaking()
        self.assertEqual([line.strip() for line in self.session.spoken()],
                         ["I found two people called Sam.", "One is at work. Which one?"])

    def test_an_agent_still_briefs_you_when_it_has_finished(self):
        worker = self.session.conductor.spawn(self.session.args.cwd, "Build it", engine="claude")
        self.session.on_engine("delta", "I am building it now. More to come. ", worker)
        self.assertNotIn("I am building it now.", self.session.spoken())


class HeardUnclearly(Natural):
    def test_a_fair_guess_goes_to_jarvis_marked(self):
        self.hear("Jarvis, what are you doing", confidence=0.6)
        self.assertIn("what are you doing" + UNSURE, self.asked()[-1])
        self.assertFalse(self.session.review)

    def test_a_fair_guess_is_never_carried_out_as_a_command(self):
        with mock.patch.object(self.session.conductor, "interrupt_all") as stop:
            self.hear("Hey Jarvis, stop the agents", confidence=0.6)
            stop.assert_not_called()

    def test_you_can_just_say_it_again(self):
        self.hear("Jarvis, wad ar yu", confidence=0.3)
        self.assertIn("didn't catch", self.session.spoken()[-1])
        self.session.finish_speaking()
        self.assertTrue(self.session.listening)
        self.assertEqual(self.session.capture_mode, "listen")
        self.hear("what are you doing")
        self.assertIn("what are you doing", self.asked()[-1])
        self.assertNotIn(UNSURE, self.asked()[-1])
        self.assertFalse(self.session.review)

    def test_reviewing_everything_still_holds_a_fair_guess(self):
        self.session.review_enabled = True
        self.hear("Hey Jarvis, what are you doing", confidence=0.6)
        self.assertEqual(self.session.review, "what are you doing")
        self.assertFalse(self.asked())

    def test_an_unclear_yes_is_asked_about_aloud_and_decides_nothing(self):
        decisions = []
        self.session.on_engine("approval", Approval(1, "Run tests", "make test", decisions.append, "May I test?"))
        self.session.front_changed_at = float("-inf")
        self.session.finish_speaking()
        self.hear("yes", confidence=0.6)
        self.assertEqual(decisions, [])
        self.assertIn("yes or a no", self.session.spoken()[-1])
        self.session.finish_speaking()
        self.hear("yes")
        self.assertEqual(decisions, [True])


if __name__ == "__main__":
    unittest.main()
