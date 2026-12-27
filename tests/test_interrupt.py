import unittest

from jarvis.engines import Approval

from support import FakeSession, arguments, folder


class TalkingOver(unittest.TestCase):
    def session(self, **values):
        session = FakeSession(arguments(cwd=folder(self), home=folder(self), **values))
        session.audio_messages.clear()
        return session

    def speaking(self, session, text="Here is a long answer about the build."):
        session.speak(text)
        return session.audio_messages[-1]

    def barge(self, session, action, number=None):
        session.on_audio({"event": "barge", "action": action, "id": session.playing[0] if number is None else number})

    def test_jarvis_stop_over_a_reply_stops_it_and_drops_what_was_queued(self):
        session = self.session()
        self.assertTrue(self.speaking(session)["interrupt"])
        session.speak("And one more thing.")
        session.announcements.append("Atlas is done.")
        self.barge(session, "stop")
        self.assertFalse(session.speaking)
        self.assertFalse(session.audio_queue or session.announcements)
        self.assertEqual(session.audio_messages[-1], {"action": "stop"})

    def test_hey_jarvis_stops_the_reply_and_listens(self):
        session = self.session()
        self.speaking(session)
        self.barge(session, "wake")
        self.assertFalse(session.speaking)
        self.assertTrue(session.listening)
        self.assertEqual(session.capture_mode, "listen")

    def test_cancel_also_interrupts_the_engine(self):
        session = self.session()
        session.input("Do the thing.")
        self.speaking(session)
        self.barge(session, "cancel")
        self.assertEqual(session.sent[session.fleet.primary.id][-1]["request"]["subtype"], "interrupt")

    def test_a_late_report_about_another_sentence_is_ignored(self):
        session = self.session()
        self.speaking(session)
        self.barge(session, "stop", number=session.playing[0] - 1)
        self.assertTrue(session.speaking)

    def test_talking_over_a_prompt_answers_nothing(self):
        decisions = []
        session = self.session()
        session.on_engine("approval", Approval(1, "Run a command", "make", decisions.append))
        self.assertTrue(session.speaking)
        for action in ("stop", "wake", "cancel"):
            if session.playing:
                self.barge(session, action)
            session.utterance("Jarvis, approve", confidence=0.99)  # Inside the echo gate.
        self.assertEqual(decisions, [])
        self.assertEqual(len(session.requests), 1)

    def test_a_sentence_that_says_the_name_cannot_interrupt_itself(self):
        session = self.session()
        for text in ("To approve, say: Jarvis, approve.", "Say Hey Javis to start.", "Java is installed."):
            self.assertFalse(self.speaking(session, text)["interrupt"], text)
            session.finish_speaking()

    def test_it_can_be_switched_off(self):
        self.assertFalse(self.speaking(self.session(voice_interrupt=False))["interrupt"])
        session = self.session()
        session.config.write("config.json", {"voice_interrupt": False})
        self.assertFalse(self.speaking(session)["interrupt"])


if __name__ == "__main__":
    unittest.main()
