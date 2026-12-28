import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis.engines import Approval, Claude, Codex, Questions
from jarvis.session import Session


class EnginePermissions(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.sent = []

    def engine(self, engine_type):
        engine = engine_type(Path.cwd(), lambda event, data: self.events.append((event, data)))
        engine.send = self.sent.append
        return engine

    def test_codex_only_grants_an_offered_one_time_decision(self):
        engine = self.engine(Codex)
        engine.receive({
            "id": 9, "method": "item/commandExecution/requestApproval",
            "params": {"command": "make", "availableDecisions": ["accept", "acceptForSession", "decline"]},
        })
        event, request = self.events.pop()
        self.assertEqual(event, "approval")
        self.assertEqual(self.sent, [])
        request.respond(True)
        self.assertEqual(self.sent.pop(), {"id": 9, "result": {"decision": "accept"}})

        engine.receive({
            "id": 10, "method": "item/commandExecution/requestApproval",
            "params": {"command": "make", "availableDecisions": ["acceptForSession", "cancel"]},
        })
        _, request = self.events.pop()
        self.assertFalse(request.can_allow)
        request.respond(True)
        self.assertEqual(self.sent.pop(), {"id": 10, "result": {"decision": "cancel"}})

    def test_codex_structured_question_uses_the_original_id(self):
        engine = self.engine(Codex)
        engine.receive({
            "id": "q", "method": "item/tool/requestUserInput",
            "params": {"questions": [{"id": "format", "question": "What format?"}]},
        })
        event, request = self.events.pop()
        self.assertEqual(event, "question")
        request.respond(["Plain text"])
        self.assertEqual(self.sent.pop(), {
            "id": "q", "result": {"answers": {"format": {"answers": ["Plain text"]}}},
        })

    def test_claude_passes_original_tool_input_only_after_allow(self):
        engine = self.engine(Claude)
        payload = {"command": "make"}
        engine.receive({"type": "control_request", "request_id": "req", "request": {
            "subtype": "can_use_tool", "tool_name": "Bash", "input": payload,
        }})
        _, request = self.events.pop()
        self.assertEqual(self.sent, [])
        request.respond(True)
        self.assertEqual(self.sent.pop()["response"], {
            "subtype": "success", "request_id": "req",
            "response": {"behavior": "allow", "updatedInput": payload},
        })
        request.respond(False)
        self.assertEqual(self.sent.pop()["response"]["response"]["behavior"], "deny")

    def test_claude_clarification_includes_original_questions(self):
        engine = self.engine(Claude)
        prompts = [{"question": "Which files?", "multiSelect": True}]
        engine.receive({"type": "control_request", "request_id": "req", "request": {
            "subtype": "can_use_tool", "tool_name": "AskUserQuestion", "input": {"questions": prompts},
        }})
        event, request = self.events.pop()
        self.assertEqual(event, "question")
        request.respond([["a.txt", "b.txt"]])
        self.assertEqual(self.sent.pop()["response"]["response"]["updatedInput"], {
            "questions": prompts, "answers": {"Which files?": ["a.txt", "b.txt"]},
        })


class VoiceApprovals(unittest.TestCase):
    def setUp(self):
        args = SimpleNamespace(engine="codex", demo=True, no_mic=False, mute=True,
                               mic_test=False, speech_locale="", confirm_voice=False, cwd=Path.cwd())
        self.session = Session(args, None)
        self.session.speech_pause = lambda: 0
        self.session.mic = True
        self.decisions = []

    def utterance(self, text, epoch):
        self.session.on_audio({"event": "utterance", "text": text, "epoch": epoch})

    def test_approval_requires_fresh_exact_utterance_and_resets_for_next_request(self):
        state = self.session
        state.on_engine("approval", Approval(1, "First", "One", self.decisions.append))
        original = state.epoch
        state.on_engine("approval", Approval(2, "Second", "Two", self.decisions.append))
        self.utterance("Yes, but I need to review it first", original)
        self.utterance("approve", original - 1)
        state.speaking = True
        self.utterance("approve", original)
        self.assertEqual(self.decisions, [])
        state.speaking = False
        self.utterance("Approve.", original)
        self.utterance("approve", original)
        self.utterance("decline", state.epoch)
        self.assertEqual(self.decisions, [True, False])

    def test_voice_question_uses_label_and_keyboard_uses_option_number(self):
        prompts = [
            {"question": "Which format?", "options": [{"label": "Plain text"}]},
            {"question": "Which mode?", "options": [{"label": "Fast"}, {"label": "Slow"}]},
        ]
        state = self.session
        state.on_engine("question", Questions(1, prompts, self.decisions.append))
        self.utterance("Jarvis, plain text.", state.epoch)
        state.input("2")
        self.assertEqual(self.decisions, [["Plain text", "Slow"]])

    def test_microphone_samples_and_recognition_have_separate_status(self):
        state = self.session
        state.on_audio({"event": "microphone", "active": True})
        state.on_audio({"event": "level", "source": "mic", "value": 0.4, "db": -26})
        state.on_audio({"event": "speech_status", "state": "blocked", "message": "Permission denied"})
        self.assertTrue(state.capturing)
        self.assertEqual(state.mic_db, -26)
        self.assertFalse(state.can_recognize)
        self.assertEqual(state.speech_message, "Permission denied")

    def test_mic_check_displays_the_transcript_without_opening_an_engine_turn(self):
        state = self.session
        state.toggle_mic_test()
        text = "Hey Jarvis, run a command"
        state.on_audio({"event": "partial", "text": text, "epoch": state.epoch})
        self.assertEqual(state.heard, text)
        self.utterance(text, state.epoch)
        self.assertEqual(state.last_heard, text)
        self.assertFalse(state.busy)
        self.assertEqual(state.demo_at, 0)


if __name__ == "__main__":
    unittest.main()
