"""Jarvis waits its turn: for the sentence being said, for you, and for a pause after either."""

import time
import unittest
from unittest import mock

from jarvis.engines import Approval
from jarvis.session import SPEECH_PAUSE, Session

from support import FakeSession, arguments, folder


class Turns(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self), home=folder(self)))
        self.session.pause = 1.0
        self.now = time.monotonic() + 100
        clock = mock.patch("time.monotonic", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def later(self, seconds):
        self.now += seconds
        self.session.update()

    def said(self):
        return self.session.spoken()

    def finish(self):
        self.session.on_audio({"event": "speaking", "active": False, "id": self.session.playing[0]})

    def microphone(self, event, **fields):
        self.session.on_audio({"event": event, "epoch": self.session.epoch, **fields})

    def test_a_pause_comes_between_one_thing_and_the_next(self):
        self.session.speak("First.")
        self.session.speak("Second.")
        self.finish()
        self.later(0.9)
        self.assertEqual(self.said(), ["First."])
        self.later(0.2)
        self.assertEqual(self.said(), ["First.", "Second."])

    def test_nothing_is_said_over_you_or_right_after_you(self):
        self.microphone("speech_activity")
        self.session.speak("Atlas is done.")
        self.later(3)
        self.assertEqual(self.said(), [])
        self.microphone("no_transcript", message="")
        self.later(0.9)
        self.assertEqual(self.said(), [])
        self.later(0.2)
        self.assertEqual(self.said(), ["Atlas is done."])

    def test_words_still_arriving_keep_it_waiting(self):
        self.microphone("partial", text="and another thing")
        self.session.speak("Atlas is done.")
        self.later(3)
        self.microphone("partial", text="and another thing about it")
        self.later(3)
        self.assertEqual(self.said(), [])

    def test_a_reply_during_a_second_request_does_not_drop_its_audio(self):
        self.session.input("First request", voice=True)
        self.microphone("speech_activity", wait=14)
        epoch = self.session.epoch
        self.session.on_engine("delta", "First answer.")
        self.session.on_engine("done", None)
        self.later(1)
        self.assertEqual(self.session.epoch, epoch)
        self.microphone("utterance", text="Hey Jarvis, second request", confidence=0.95)
        self.assertIn(("You", "second request"), self.session.notes)
        self.assertFalse(self.session.followup_pending)

    def test_a_deferred_followup_does_not_accept_background_speech_retroactively(self):
        self.session.input("First request", voice=True)
        self.microphone("speech_activity")
        self.session.on_engine("done", None)
        self.microphone("utterance", text="across the room", confidence=0.95)
        self.later(0.1)
        self.assertFalse(self.session.busy)
        self.assertTrue(self.session.listening)

    def test_a_noise_that_comes_to_nothing_is_soon_forgotten(self):
        self.microphone("speech_activity")
        self.session.speak("Atlas is done.")
        self.later(4.1)
        self.assertEqual(self.said(), ["Atlas is done."])
        self.assertFalse(self.session.transcribing)

    def test_a_noise_cannot_hold_announcements_indefinitely(self):
        self.microphone("speech_activity")
        self.session.announce("The report is ready.")
        self.later(4.1)
        self.assertEqual(self.said(), ["The report is ready."])

    def test_words_begun_before_an_approval_cannot_allow_it_even_when_muted(self):
        self.session.voice = False
        self.microphone("speech_activity", wait=14)
        epoch = self.session.epoch
        decisions = []
        self.session.on_engine("approval", Approval(1, "Run tests", "make", decisions.append))
        self.later(5)
        self.assertEqual(self.session.epoch, epoch)
        self.microphone("utterance", text="Jarvis, yes", confidence=0.99)
        self.assertFalse(decisions)
        self.assertGreater(self.session.epoch, epoch)
        self.assertEqual(self.session.capture_mode, "approval")
        self.assertFalse(self.session.audio_messages[-1]["predecode"])
        self.microphone("utterance", text="Jarvis, yes", confidence=0.99)
        self.assertEqual(decisions, [True])

    def test_a_missing_transcript_releases_the_waiting_approval(self):
        self.microphone("speech_activity")
        self.session.on_engine("approval", Approval(1, "Run tests", "make", lambda _: None, "Run tests?"))
        self.later(4.1)
        self.assertEqual(self.session.capture_mode, "approval")
        self.assertEqual(self.said(), ["Run tests?"])

    def test_a_long_recording_being_made_out_is_waited_for(self):
        self.microphone("speech_activity", wait=30)
        self.session.speak("Atlas is done.")
        self.later(25)
        self.assertEqual(self.said(), [])

    def test_however_long_you_talk_it_waits(self):
        self.session.speak("First.")
        self.finish()
        self.microphone("speech_activity")
        self.session.speak("Atlas is done.")
        for _ in range(200):
            self.later(2)
            self.microphone("speech_activity")
        self.assertEqual(self.said(), ["First."])
        self.later(5)
        self.assertEqual(self.said(), ["First.", "Atlas is done."])

    def test_a_question_cut_off_part_way_takes_no_yes(self):
        decisions = []
        self.session.on_engine("approval", Approval(1, "Run tests", "make test", decisions.append, "May I test?"))
        self.session.front_changed_at = float("-inf")
        self.assertTrue(self.session.playing)
        self.session.stop_speech()
        self.later(5)
        self.session.utterance("yes", confidence=0.95)
        self.assertEqual(decisions, [])

    def test_a_question_that_could_not_be_played_takes_no_yes(self):
        decisions = []
        self.session.on_engine("approval", Approval(1, "Run tests", "make test", decisions.append, "May I test?"))
        self.session.on_audio({"event": "error", "source": "speaker", "message": "That could not be played."})
        self.finish()
        self.later(5)
        self.session.utterance("yes", confidence=0.99)
        self.assertEqual(decisions, [])
        self.later(2)
        self.finish()  # It was asked again, and this time it played.
        self.later(1)
        self.session.utterance("yes", confidence=0.99)
        self.assertEqual(decisions, [True])

    def test_stop_drops_the_news_waiting_behind_it(self):
        self.session.speak("A long report.")
        self.session.announce("Atlas is done.")
        self.session.cancel()
        self.later(5)
        self.assertEqual(self.said(), ["A long report."])

    def test_stop_is_immediate(self):
        self.session.speak("A long report.")
        self.session.speak("And more.")
        self.microphone("speech_activity")
        self.microphone("utterance", text="Jarvis, stop", confidence=0.99)
        self.assertIn("stop", [message["action"] for message in self.session.audio_messages])
        self.later(5)
        self.assertEqual(self.said(), ["A long report."])

    def test_the_sound_that_says_it_is_listening_does_not_wait(self):
        self.session.breathe()
        self.session.speak("", path="listening.wav")
        self.assertEqual(self.session.audio_messages[-1]["action"], "play")

    def test_a_question_waits_for_you_too(self):
        self.microphone("speech_activity")
        self.session.on_engine("approval", Approval(1, "Run tests", "make test", lambda allow: None, "May I test?"))
        self.later(1)
        self.assertEqual(self.said(), [])
        self.later(4)
        self.assertEqual(self.said(), ["May I test?"])

    def test_a_question_you_can_only_decline_waits_while_you_go_on_talking(self):
        self.microphone("speech_activity")
        self.session.on_engine("approval", Approval(1, "Run a command", "", lambda allow: None, "", False))
        self.assertEqual(self.session.capture_mode, "meter")
        for _ in range(5):
            self.later(1.5)
            self.microphone("speech_activity")
        self.assertEqual(self.said(), [])
        self.assertFalse(self.session.transcribing)  # No words are being made out.
        self.later(5)
        self.assertEqual(len(self.said()), 1)

    def test_nothing_answers_a_question_that_has_not_been_said(self):
        decisions = []
        self.session.speak("Checking the project.")
        self.session.on_engine("approval", Approval(1, "Run tests", "make test", decisions.append, "May I test?"))
        self.finish()
        self.later(0.5)
        self.session.utterance("yes", confidence=0.99)
        self.assertEqual(decisions, [])
        self.later(0.6)
        self.assertEqual(self.said()[-1], "May I test?")
        self.finish()
        self.later(0.5)
        self.session.utterance("yes", confidence=0.99)
        self.assertEqual(decisions, [True])

    def test_an_offer_not_yet_made_cannot_be_taken_up(self):
        self.session.speak("First.")
        self.session.speak("Should I run the tests?")
        self.session.mind.proposal = {"remark": "", "action": "run the tests", "line": "Should I run the tests?"}
        self.finish()
        with mock.patch.object(self.session.mind, "answer") as answer:
            self.session.utterance("yes", confidence=0.99)
            answer.assert_not_called()
            self.later(1.1)
            self.finish()
            self.session.utterance("yes", confidence=0.99)
            answer.assert_called_once()

    def test_the_length_of_the_pause_is_yours_to_set(self):
        for value, pause in ((None, SPEECH_PAUSE), (0, 0), (2.5, 2.5), (99, 10),
                             (-1, SPEECH_PAUSE), ("2", SPEECH_PAUSE), (True, SPEECH_PAUSE),
                             (float("nan"), SPEECH_PAUSE)):
            settings = {} if value is None else {"speech_pause_seconds": value}
            with mock.patch.object(self.session.config, "read", return_value=settings):
                self.assertEqual(Session.speech_pause(self.session), pause, value)


if __name__ == "__main__":
    unittest.main()
