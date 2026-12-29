import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis.engines import Approval, Claude, Codex, Questions
from jarvis.session import Session, approval_reply


class Conversation(unittest.TestCase):
    def setUp(self):
        args = SimpleNamespace(engine="codex", demo=True, no_mic=False, mute=True,
                               mic_test=False, speech_locale="", confirm_voice=False,
                               wake_audio=None, voice="auto", voice_profile="studio", cwd=Path.cwd())
        self.session = Session(args, None)
        self.session.speech_pause = lambda: 0
        self.messages = []
        self.session.audio = SimpleNamespace(send=self.messages.append)
        self.session.voice = self.session.mic = True
        self.session.capture()

    def finish(self, message):
        self.session.on_audio({"event": "speaking", "active": False, "id": message["id"]})

    def spoken(self):
        return [message for message in self.messages if message["action"] == "speak"]

    def connect_engine(self, engine_type):
        self.session.args.demo = False
        engine = engine_type(Path.cwd(), self.session.on_engine)
        sent = []
        engine.send = sent.append
        self.session.engine = engine
        return engine, sent

    def test_spoken_engine_choice_is_accepted_after_startup_playback(self):
        state = self.session
        state.select(None)
        self.assertTrue(state.speaking)
        self.assertEqual(state.capture_mode, "engine")
        epoch = state.epoch
        state.on_audio({"event": "partial", "epoch": epoch, "text": "Use Codex"})
        self.assertIsNone(state.selected)
        state.on_audio({
            "event": "utterance", "epoch": epoch, "text": "Use Codex.",
            "final": False, "overlap": True,
        })
        self.assertIsNone(state.selected)
        self.finish(self.spoken()[-1])
        state.on_audio({
            "event": "utterance", "epoch": epoch, "text": "Use Codex.", "final": False,
        })
        self.assertEqual(state.selected, "codex")
        self.assertTrue(state.ready)
        self.assertFalse(state.busy)

    def test_engine_picker_accepts_polite_commands_and_rejects_ambiguous_phrases(self):
        state = self.session
        state.select(None)
        state.utterance("Which engine would you like? Codex or Claude Code.", overlap=True)
        self.assertIsNone(state.selected)
        self.finish(self.spoken()[-1])
        for phrase in ("Don't use Codex", "Codex or Claude Code", "Tell me about Codex"):
            with self.subTest(phrase=phrase):
                state.utterance(phrase)
                self.assertIsNone(state.selected)
                self.assertEqual(state.picker_heard, phrase)
        state.utterance("Hey Jarvis, could you use Claude Code, please?")
        self.assertEqual(state.selected, "claude")

    def test_streamed_reply_plays_all_prose_without_replacing_current_audio(self):
        self.session.input("/voice verbose")
        self.session.input("Check the project")
        self.session.on_engine("delta", "The checkout is ready. Here is the ")
        self.session.on_engine("delta", "result.\n``")
        self.session.on_engine("delta", "`sh\nprivate_example\n```\nThe tests also passed.")
        self.session.on_engine("segment", None)
        self.session.on_engine("delta", "You can run it locally.")
        self.session.on_engine("done", None)
        self.assertEqual(len(self.spoken()), 1)
        for _ in range(5):
            self.finish(self.spoken()[-1])
        self.assertEqual([item["text"] for item in self.spoken()], [
            "The checkout is ready.", "Here is the result.", "I've put the code in the terminal.",
            "The tests also passed.", "You can run it locally.",
        ])

    def test_codex_summary_waits_for_done_and_stays_out_of_the_terminal(self):
        state = self.session
        engine, sent = self.connect_engine(Codex)
        state.input("Check the project")
        prompt = sent[0]["params"]["input"][0]["text"]
        voice = state.spoken_reply
        self.assertIn(voice.opening, prompt)
        self.assertIn(("You", "Check the project"), state.notes)
        body = "The checks passed.\n\n```sh\npython -m unittest\n```"
        summary = "Everything passed. You can keep going."
        reply = f"{body}\n\n{voice.opening}\n{summary}\n{voice.closing}"
        for character in reply:
            engine.receive({"method": "item/agentMessage/delta", "params": {"itemId": "a", "delta": character}})
        engine.receive({"method": "item/completed", "params": {"item": {
            "id": "a", "type": "agentMessage", "text": reply,
        }}})
        self.assertIn(("Jarvis", body), state.notes)
        self.assertFalse(self.spoken())
        engine.receive({"method": "turn/completed", "params": {"turn": {}}})
        self.assertEqual([item["text"] for item in self.spoken()], [summary])

    def test_claude_summary_works_with_result_only_replies(self):
        state = self.session
        engine, sent = self.connect_engine(Claude)
        state.input("Explain the result")
        voice = state.spoken_reply
        self.assertIn(voice.closing, sent[0]["message"]["content"][0]["text"])
        body = "The result includes measurements for both groups."
        summary = "Both groups were measured."
        engine.receive({"type": "result", "result": f"{body}\n\n{voice.opening}{summary}{voice.closing}"})
        self.assertIn(("Jarvis", body), state.notes)
        self.assertEqual([item["text"] for item in self.spoken()], [summary])

    def test_long_reply_without_a_complete_summary_is_still_told_to_you(self):
        state = self.session
        engine, _ = self.connect_engine(Claude)
        state.input("Show the details")
        reply = "Here are the details.\n" + "An extended technical explanation. " * 10 + state.spoken_reply.opening
        engine.receive({"type": "result", "result": reply})
        self.assertIn(("Jarvis", reply), state.notes)
        self.assertEqual([item["text"] for item in self.spoken()],
                         ["Here are the details. An extended technical explanation. An extended technical explanation."])

    def test_verbose_mode_sends_the_original_prompt_to_the_engine(self):
        state = self.session
        _, sent = self.connect_engine(Claude)
        state.input("/voice verbose")
        state.input("Show the full result")
        self.assertEqual(sent[0]["message"]["content"][0]["text"], "Show the full result")

    def test_cancelled_turn_does_not_speak_its_summary(self):
        state = self.session
        engine, sent = self.connect_engine(Claude)
        state.input("Check the project")
        voice = state.spoken_reply
        state.cancel()
        self.assertEqual(sent[-1]["request"]["subtype"], "interrupt")
        engine.receive({"type": "result", "result": f"Stopped.\n{voice.opening}I stopped.{voice.closing}"})
        self.assertIn(("Jarvis", "Stopped."), state.notes)
        self.assertFalse(self.spoken())

    def test_a_question_waits_for_the_sentence_being_said_and_cuts_nothing_off(self):
        state = self.session
        decisions = []
        state.speak("Checking the project.")
        original = self.spoken()[-1]
        state.speak("And then the notes.")
        state.on_engine("approval", Approval(9, "Run tests", "python -m unittest", decisions.append))
        self.assertEqual(self.spoken(), [original], "nothing cuts off the sentence being said")
        self.assertNotIn("stop", [message["action"] for message in self.messages])
        state.utterance("approve", final=True, confidence=0.99, overlap=True)
        self.assertEqual(decisions, [])
        self.finish(original)
        request = self.spoken()[-1]
        self.assertNotEqual(request["text"], "And then the notes.", "the question is next in line")
        self.assertTrue(state.speaking)
        self.finish(request)
        state.utterance("approve", final=True, confidence=0.99)
        self.assertEqual(decisions, [])  # Playback echo tail still falls inside the approval gate.
        state.decide(True)
        self.assertEqual(decisions, [True])
        self.assertEqual(self.spoken()[-1]["text"], "And then the notes.")
        self.assertEqual([message["text"] for message in self.spoken()].count("Checking the project."), 1)

    def test_stopping_the_talk_before_a_question_is_heard_still_asks_it(self):
        state = self.session
        state.speak("A long report.")
        state.on_engine("approval", Approval(9, "Run tests", "python -m unittest", lambda allow: None))
        state.silence_reply()
        self.assertEqual(len(self.spoken()), 2)
        self.assertNotEqual(self.spoken()[-1]["text"], "A long report.")
        state.decide(False)
        self.assertFalse(state.audio_queue)

    def test_codex_reads_the_purpose_instead_of_the_shell_command(self):
        state = self.session
        engine = Codex(Path.cwd(), state.on_engine)
        replies = []
        engine.send = replies.append
        question = "May I test Apple’s on-device Speech Transcriber with a synthetic sentence?"
        command = "/bin/zsh -lc '.build/speech-check/probe probe.aiff speech'"
        engine.receive({
            "id": 71, "method": "item/commandExecution/requestApproval",
            "params": {"command": command, "reason": question},
        })
        prompt = self.spoken()[-1]
        self.assertEqual(prompt["text"], question)
        self.assertIn(command, state.requests[0].details)
        self.finish(prompt)
        state.approval_voice_at = 0
        state.utterance("Yes, go ahead.", confidence=0.95)
        self.assertEqual(replies, [{"id": 71, "result": {"decision": "accept"}}])

    def test_natural_typed_refusal_answers_just_the_pending_request(self):
        state = self.session
        decisions = []
        state.on_engine("approval", Approval(9, "Run tests", "python -m unittest", decisions.append))
        state.input("Yes, but wait until I see the file")
        self.assertEqual(decisions, [])
        self.assertTrue(state.approval_feedback)
        state.input("No, don't run it.")
        self.assertEqual(decisions, [False])
        self.assertFalse(state.requests)

    def test_binary_engine_question_returns_the_engine_option_label(self):
        decisions = []
        self.session.on_engine("question", Questions(9, [{
            "question": "May I proceed?",
            "options": [{"label": "Accept"}, {"label": "Decline"}],
        }], decisions.append))
        self.session.input("Yes, go ahead.")
        self.assertEqual(decisions, [["Accept"]])

    def test_approval_language_matches_the_whole_reply(self):
        positive = ("yes", "approve", "go ahead", "go head", "yes please", "Yeah, go ahead",
                    "Jarvis, please proceed", "yes please do", "Sounds good")
        negative = ("no", "no thanks", "don’t run it", "do not approve", "no, do not run that", "No, skip it")
        unclear = ("yes or no", "yes but not now", "did you say yes?", "no go ahead", "no longer needed")
        for phrase in positive:
            self.assertIs(approval_reply(phrase), True, phrase)
        for phrase in negative:
            self.assertIs(approval_reply(phrase), False, phrase)
        for phrase in unclear:
            self.assertIsNone(approval_reply(phrase), phrase)

    def test_uncertain_voice_is_editable_before_a_turn_starts(self):
        self.session.utterance("Hey Jarvis, remove the main file", confidence=0.39)
        self.assertEqual(self.session.review, "remove the main file")
        self.assertFalse(self.session.busy)
        self.session.submit_review("Show me the main file")
        self.assertTrue(self.session.busy)
        self.assertIn(("You", "Show me the main file"), self.session.notes)

    def test_echo_cannot_stop_playback_and_f4_opens_a_followup(self):
        state = self.session
        state.busy = True
        state.speak("The implementation is ready to review.")
        state.on_audio({"event": "partial", "epoch": state.epoch, "text": "Hey Jarvis"})
        for text in ("Hey Jarvis, run the tests", "Jarvis stop", "Jarvis cancel"):
            state.on_audio({"event": "utterance", "epoch": state.epoch, "text": text, "overlap": True})
        self.assertTrue(state.speaking)
        self.assertFalse(state.pending_prompts)
        state.on_audio({"event": "microphone", "active": False})
        self.assertFalse(state.transcribing)
        state.listen_key()
        self.assertFalse(state.speaking)
        self.assertTrue(state.listening)
        state.on_audio({"event": "microphone", "active": True})
        state.utterance("Run the tests", confidence=0.91)
        self.assertEqual(list(state.pending_prompts), ["Run the tests"])
        state.on_engine("done", None)
        self.assertFalse(state.pending_prompts)
        self.assertTrue(state.busy)

    def test_spoken_turn_keeps_the_mic_open_for_a_followup(self):
        state = self.session
        state.utterance("Hey Jarvis, review the project", confidence=0.95)
        state.on_engine("done", None)
        self.assertTrue(state.listening)
        state.utterance("What did you find?", confidence=0.95)
        self.assertTrue(state.busy)
        self.assertIn(("You", "What did you find?"), state.notes)

    def test_wake_phrase_arms_silently_then_accepts_a_separate_request(self):
        state = self.session
        standby = state.epoch
        state.on_audio({"event": "utterance", "epoch": standby, "text": "Hey Jarvis", "final": True})
        self.assertTrue(state.listening)
        self.assertFalse(self.spoken())
        state.on_audio({"event": "speech_activity", "epoch": state.epoch})
        self.assertTrue(state.transcribing)
        state.listen_key()
        self.assertEqual(self.messages[-1], {"action": "finish-dictation", "epoch": state.epoch})
        state.on_audio({"event": "utterance", "epoch": state.epoch, "text": "List the files.", "confidence": 0.94})
        self.assertTrue(state.busy)
        self.assertIn(("You", "List the files."), state.notes)

    def test_audio_without_text_is_visible_and_keeps_listening_open(self):
        state = self.session
        state.listen_key()
        state.on_audio({"event": "speech_activity", "epoch": state.epoch})
        state.on_audio({"event": "no_transcript", "epoch": state.epoch, "message": "No words were recognized."})
        self.assertFalse(state.transcribing)
        self.assertEqual(state.speech_feedback, "No words were recognized.")
        self.assertTrue(state.listening)
        self.assertFalse(state.busy)

    def test_speech_rendering_does_not_drop_a_request_when_no_audio_is_playing(self):
        state = self.session
        state.listen_key()
        state.speak("A system announcement is being rendered.")
        self.assertTrue(state.speaking)
        state.on_audio({"event": "utterance", "epoch": state.epoch, "text": "List the files.",
                        "confidence": 0.93, "final": True, "overlap": False})
        self.assertIn(("You", "List the files."), state.notes)
        self.assertTrue(state.busy)


class EngineText(unittest.TestCase):
    def test_a_codex_failure_or_interruption_needs_no_error_details(self):
        for status in ("failed", "interrupted"):
            events = []
            engine = Codex(Path.cwd(), lambda tag, data: events.append(tag))
            engine.receive({"method": "turn/completed", "params": {"turn": {"status": status}}})
            self.assertEqual(events, ["error", "done"])

    def test_claude_result_is_spoken_when_there_is_no_assistant_event(self):
        events = []
        engine = Claude(Path.cwd(), lambda tag, data: events.append((tag, data)))
        engine.receive({"type": "result", "result": "Here is the answer."})
        self.assertEqual(events, [("delta", "Here is the answer."), ("done", None)])

    def test_claude_text_after_thinking_is_not_repeated(self):
        events = []
        engine = Claude(Path.cwd(), lambda tag, data: events.append((tag, data)))
        engine.receive({"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "…"}]}})
        engine.receive({"type": "stream_event", "event": {
            "type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Done."}}})
        engine.receive({"type": "assistant", "message": {"content": [{"type": "text", "text": "Done."}]}})
        self.assertEqual([data for tag, data in events if tag == "delta"], ["Done."])

    def test_codex_completion_supplies_a_missing_tail(self):
        events = []
        engine = Codex(Path.cwd(), lambda tag, data: events.append((tag, data)))
        engine.receive({"method": "item/agentMessage/delta", "params": {"itemId": "a", "delta": "I found"}})
        engine.receive({"method": "item/completed", "params": {"item": {
            "id": "a", "type": "agentMessage", "text": "I found a missing test.",
        }}})
        self.assertEqual(events, [("delta", "I found"), ("delta", " a missing test."), ("segment", None)])

    def test_claude_uses_the_shell_tool_description_as_a_question(self):
        events = []
        engine = Claude(Path.cwd(), lambda tag, data: events.append((tag, data)))
        engine.permission("1", {"subtype": "can_use_tool", "tool_name": "Bash", "input": {
            "command": "python3 -m unittest -v", "description": "Run the unit tests",
        }})
        self.assertEqual(events[0][1].question, "Can I run the unit tests?")
        self.assertIn("python3 -m unittest -v", events[0][1].details)


if __name__ == "__main__":
    unittest.main()
