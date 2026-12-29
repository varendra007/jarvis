"""Answering an agent in your own words, without that ever loosening an approval."""

import unittest
from unittest.mock import MagicMock, patch

from jarvis.engines import Approval, Questions
from jarvis.interface import Terminal
from jarvis.session import approval_reply
from jarvis import consent
from tests.support import FakeSession, arguments, folder


class Base(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.in_background = lambda run: run()
        self.answers, self.decisions = [], []

    def agent(self):
        return self.session.fleet.primary

    def ask(self, *prompts):
        self.session.on_engine("question", Questions(
            len(self.answers), list(prompts), lambda values: self.answers.append(values)), self.agent())
        self.settle()

    def approval(self, destructive=False):
        self.session.on_engine("approval", Approval(
            "a", "Use Bash", "rm -rf build" if destructive else "npm test", self.decisions.append,
            destructive=destructive), self.agent())
        self.settle()

    def settle(self):
        self.session.finish_speaking()
        self.session.front_changed_at = float("-inf")


class SaidWhileSomethingWaits(unittest.TestCase):
    """Nothing you say is dropped because an approval or a question is waiting."""

    NOTE = "take one more note, the agents are still confused when they ask for permission"

    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.in_background = lambda run: run()
        self.brain = self.session.fleet.primary
        self.worker = self.session.conductor.spawn(folder(self), "task")
        self.session.finish_speaking()
        self.decisions = []

    def ask(self, settle=True):
        self.session.on_engine("approval", Approval(
            "a", "Use Bash", "npm test", self.decisions.append), self.worker)
        if settle:
            self.session.finish_speaking()
        self.session.front_changed_at = float("-inf")

    def say(self, text):
        self.session.approval_voice_at = 0.0
        self.session.utterance(text, confidence=0.9, final=True)

    def taken(self):
        return str(self.session.sent[self.brain.id]) + str(list(self.brain.pending_prompts))

    def untouched(self):
        self.assertEqual(self.decisions, [])
        self.assertEqual(len(self.session.requests), 1)

    def test_a_note_said_by_name_reaches_jarvis_and_the_question_stays(self):
        self.ask()
        self.say("Jarvis, " + self.NOTE)
        self.assertIn(self.NOTE, self.taken())
        self.assertIn("Got it", " ".join(self.session.spoken()))
        self.untouched()

    def test_jarvis_replies_while_the_question_still_waits(self):
        self.ask()
        self.say("Jarvis, " + self.NOTE)
        self.session.finish_speaking()
        self.session.on_engine("delta", "I have noted it as task nine.", self.brain)
        self.session.on_engine("done", None, self.brain)
        self.session.finish_speaking()
        heard = " ".join(self.session.spoken())
        self.assertIn("I have noted it as task nine. Your approval is still waiting.", heard)
        self.untouched()

    def test_what_was_heard_and_what_became_of_it_is_on_record(self):
        self.say("some talk across the room")  # Nothing waits and Jarvis is not named: not written down.
        self.ask()
        self.say("Jarvis, " + self.NOTE)
        self.session.finish_speaking()  # "Got it", and the question again.
        self.say("some more talk across the room")
        self.say("Jarvis, yes")
        entries = self.session.heardlog.entries()
        self.assertEqual([entry["heard"] for entry in entries],
                         ["Jarvis, " + self.NOTE, "some more talk across the room", "Jarvis, yes"])
        self.assertIn("sent to Jarvis", entries[0]["did"])
        self.assertIn("nothing was sent or answered", " ".join(self.session.heardlog.lines(3)[1:2]))
        self.assertIn("approved: Use Bash", entries[2]["did"])

    def test_the_record_can_be_switched_off(self):
        self.session.config.write("config.json", {"record_heard": False})
        self.ask()
        self.say("Jarvis, " + self.NOTE)
        self.assertEqual(self.session.heardlog.entries(), [])

    def test_a_note_typed_reaches_jarvis(self):
        self.ask()
        self.session.input(self.NOTE)
        self.assertIn(self.NOTE, self.taken())
        self.untouched()

    def test_a_new_job_begun_before_the_question_was_read_out_is_not_lost(self):
        self.session.hear_you()
        self.ask(settle=False)
        self.assertTrue(self.session.holding_back())
        self.say("Jarvis, fix the readme")
        self.assertIn("fix the readme", self.taken())
        self.untouched()

    def test_a_question_arriving_during_decode_does_not_reset_the_microphone(self):
        for event in ("approval", "question"):
            with self.subTest(event=event):
                epoch = self.session.epoch
                self.session.on_audio({"event": "speech_activity", "epoch": epoch, "wait": 15})
                if event == "approval":
                    self.ask(settle=False)
                else:
                    self.session.on_engine(event, Questions("q", [{"question": "Which file?"}],
                                                            self.decisions.append), self.worker)
                self.assertEqual(self.session.epoch, epoch)
                note = self.NOTE + " during " + event
                self.session.on_audio({"event": "utterance", "epoch": epoch, "text": "Jarvis, " + note,
                                       "confidence": 0.92})
                self.assertIn(note, self.taken())
                self.untouched()
                self.assertGreater(self.session.epoch, epoch)
                self.session.remove_requests(self.worker)
                self.session.on_engine("done", None, self.brain)
                self.session.finish_speaking()

    def test_nothing_can_be_allowed_while_it_is_held_back(self):
        self.session.hear_you()
        self.ask(settle=False)
        self.session.decide(True, written=True)
        self.untouched()
        self.session.you_finished()
        self.assertFalse(self.session.holding_back())

    def test_an_answer_is_still_an_answer(self):
        self.ask()
        self.say("Jarvis, yes")
        self.assertEqual(self.decisions, [True])
        self.assertNotIn("npm", self.taken())


class RepeatedName(Base):
    """Calling Jarvis more than once changes nothing about what the words after it may do."""

    TYPED = ("Jarvis, Jarvis, =yes", "Jarvis Jarvis answer yes", "hey Jarvis, Jarvis, =yes", "Jarvis — =yes",
             "Jarvis, Jarvis, Jarvis, answer yes")

    def undecided(self):
        self.assertEqual(self.decisions, [])
        self.assertEqual(len(self.session.requests), 1)
        self.assertIn("without “=” or “answer”", self.session.approval_feedback)

    def test_typed_words_for_a_question_still_decide_nothing(self):
        for destructive in (False, True):
            self.approval(destructive)
            for text in self.TYPED:
                self.session.approval_feedback = ""
                self.session.answer_approval(text)
                self.undecided()
            self.session.decide(False)
            self.decisions.clear()

    def test_spoken_words_for_a_question_still_decide_nothing(self):
        self.approval()
        for text in self.TYPED:
            self.session.approval_feedback = ""
            self.session.hear_approval(text)
            self.undecided()

    def test_a_plain_yes_after_a_repeated_name_still_counts(self):
        self.approval()
        self.session.hear_approval("Jarvis, Jarvis, yes")
        self.assertEqual(self.decisions, [True])


class StaleDrafts(Base):
    """Words typed for one thing on the Mac never answer what replaced it."""

    def setUp(self):
        super().setUp()
        with patch.object(Terminal, "palette"):  # Colours need a real screen.
            self.terminal = Terminal(MagicMock(), self.session)

    def type(self, text):
        self.terminal.follow()
        for character in text:
            self.terminal.key(character)

    def enter(self):
        self.terminal.follow()
        self.terminal.key("\n")

    def test_a_yes_typed_for_a_question_never_approves_what_replaces_it(self):
        self.ask({"question": "Carry on?"})
        self.type("yes")
        self.session.decide(False)  # Answered elsewhere: the phone, say.
        self.approval(destructive=True)
        self.enter()
        self.enter()
        self.assertEqual(self.decisions, [])
        self.assertEqual(self.terminal.buffer, "")
        self.assertIn("Not sent", self.terminal.notice[1])
        self.type("yes")  # Written for this one, it counts.
        self.enter()
        self.assertEqual(self.decisions, [True])

    def test_a_yes_typed_for_one_approval_never_approves_the_next(self):
        self.approval()
        self.type("yes")
        self.session.decide(False)
        self.approval(destructive=True)
        self.enter()
        self.assertEqual(self.decisions, [False])

    def test_words_set_aside_for_an_approval_come_back_after_it(self):
        self.type("write the docs")
        self.approval()
        self.enter()
        self.assertEqual((self.decisions, self.terminal.buffer), ([], ""))
        self.session.decide(False)
        self.terminal.follow()
        self.assertEqual(self.terminal.buffer, "write the docs")

    def test_a_held_spoken_draft_never_approves(self):
        self.session.review = "yes"
        self.terminal.follow()
        self.approval(destructive=True)
        self.enter()
        self.enter()
        self.assertEqual(self.decisions, [])

    def test_an_answer_begun_before_the_question_changed_takes_a_second_enter(self):
        self.type("use yarn")
        self.ask({"question": "Which tool?"})
        self.enter()
        self.assertEqual((self.answers, self.terminal.buffer), ([], "use yarn"))
        self.enter()
        self.assertEqual(self.answers, [["use yarn"]])


class Remarks(Base):
    """What you say about an approval that cannot settle it goes with your decision, and decides nothing."""

    def sent(self):
        return [line for line in self.session.sent if "About “Use Bash”" in line]

    def setUp(self):
        super().setUp()
        self.session.sent = []
        self.session.dispatch = lambda agent, text, **more: self.session.sent.append(text)

    def test_typed_words_wait_for_the_decision_and_never_make_it(self):
        self.approval(destructive=True)
        for text in ("keep the lockfile", "please keep the lockfile though", "keep the lockfile", "hold on"):
            self.session.input(text)
        self.assertEqual((self.decisions, self.sent()), ([], []))
        self.session.input("yes")
        self.assertEqual(self.decisions, [True])
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("“keep the lockfile; please keep the lockfile though”", self.sent()[0])

    def test_a_spoken_approval_that_needs_writing_keeps_its_remark(self):
        self.approval(destructive=True)
        request = self.session.requests[0]
        self.session.judged(request, "yes and then run the tests", False, ("approve", True))
        self.assertEqual(self.decisions, [])
        self.session.decide(True, written=True)
        self.assertIn("yes and then run the tests", self.sent()[0])

    def test_a_remark_goes_with_a_decline_too_and_never_to_the_next_request(self):
        self.approval(destructive=True)
        self.session.input("use yarn instead")
        self.session.decide(False)
        self.assertIn("use yarn instead", self.sent()[0])
        self.approval(destructive=True)
        self.session.decide(False)
        self.assertEqual(len(self.sent()), 1)


TOOLS = {"question": "Which package manager?", "options": [{"label": "npm"}, {"label": "Status"}]}
FILES = {"question": "Which files?", "multiSelect": True,
         "options": [{"label": "a.txt"}, {"label": "b.txt"}]}


class OwnWords(Base):
    """Whatever you type or dictate reaches the agent that asked, as you put it."""

    def given(self, prompt, text, **how):
        self.answers.clear()
        self.ask(dict(prompt))
        self.session.input(text, **how)
        self.assertEqual(len(self.answers), 1, text)
        return self.answers[0][0]

    def test_an_instruction_of_your_own_goes_as_typed(self):
        for text in ("Don't pick either, use Yarn 4 instead.", "नहीं, yarn इस्तेमाल करो", "C++"):
            self.assertEqual(self.given(TOOLS, text), text)

    def test_a_choice_is_taken_by_label_or_number(self):
        for text in ("npm", "NPM.", "1"):
            self.assertEqual(self.given(TOOLS, text), "npm")

    def test_labels_in_other_scripts_are_told_apart(self):
        prompt = {"question": "?", "options": [{"label": "हाँ"}, {"label": "नहीं"}]}
        self.assertEqual(self.given(prompt, "नहीं।"), "नहीं")
        self.assertEqual(self.given(prompt, "शायद"), "शायद")

    def test_several_choices_and_a_note_kept_in_one_piece(self):
        self.assertEqual(self.given(FILES, "1, b.txt, but skip the tests, please"),
                         ["a.txt", "b.txt", "but skip the tests, please"])
        self.assertEqual(self.given(FILES, "Add logging, then tests"), ["Add logging, then tests"])

    def test_an_equals_sign_sends_the_rest_exactly(self):
        for text, sent in (("=status", "status"), ("=1", "1"), ("==x", "=x"), ("=/help", "/help")):
            self.assertEqual(self.given(TOOLS, text), sent)
        self.assertEqual(self.given(FILES, "=1, 2"), ["1, 2"])

    def test_an_equals_sign_approves_nothing(self):
        self.approval(destructive=True)
        self.session.input("=use yarn instead")
        self.assertEqual(self.decisions, [])


class AmongAgents(Base):
    def setUp(self):
        super().setUp()
        for _ in range(2):
            self.session.conductor.spawn(folder(self), "task")
        self.atlas, self.nova = list(self.session.fleet)[1:3]

    def agent(self):
        return self.atlas

    def test_naming_the_one_who_asks_answers_the_question(self):
        self.ask({"question": "Carry on?"})
        self.session.input("Atlas, write the docs instead")
        self.assertEqual(self.answers, [["Atlas, write the docs instead"]])

    def test_naming_another_agent_still_gives_it_work(self):
        self.ask({"question": "Carry on?"})
        self.session.input("Nova, write the docs")
        self.assertEqual(self.answers, [])
        self.assertIn("write the docs", " ".join(self.nova.pending_prompts) + str(self.session.sent[self.nova.id]))

    def test_an_option_outranks_a_command_of_the_same_name(self):
        self.ask(dict(TOOLS))
        self.session.input("status")
        self.assertEqual(self.answers, [["Status"]])

    def say(self, text):
        self.session.approval_voice_at = 0.0
        self.session.utterance(text, confidence=0.9, final=True)

    def test_saying_answer_sends_what_follows_exactly(self):
        for text, sent in (("Jarvis, answer status", "status"), ("Hey Jarvis, answer: Nova, do the docs",
                                                                "Nova, do the docs"),
                           ("Jarvis, answer 1", "1")):
            self.answers.clear()
            self.ask({"question": "?", "options": [{"label": "npm"}]})
            self.say(text)
            self.assertEqual(self.answers, [[sent]], text)

    def test_saying_answer_keeps_every_speech_check(self):
        self.ask({"question": "Carry on?"})
        self.session.utterance("Jarvis, answer stop here", confidence=0.4, final=True)
        self.session.utterance("Jarvis, answer stop here", confidence=0.9, final=False)
        self.say("answer stop here")
        self.assertEqual(self.answers, [])

    def test_saying_answer_approves_nothing(self):
        self.approval(destructive=True)
        self.say("Jarvis, answer yes")
        self.assertEqual(self.decisions, [])


FOR_A_QUESTION = ("=yes", "=approve", "==yes", "Jarvis, =yes", "answer yes", "Jarvis, answer yes",
                  "Hey Jarvis, answer: go ahead")


class Read(Base):
    """An approval, with a reader of longer replies that says whatever the test tells it to."""

    def setUp(self):
        super().setUp()
        self.read, self.jobs, self.passed = [], [], []
        self.verdict = ("approve", False)
        self.session.judge = self.judge
        self.session.dispatch = lambda agent, text, **more: self.passed.append(text)

    def judge(self, question, details, reply):
        self.read.append(reply)
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return self.verdict

    def held(self):
        """Readings wait until the test lets them finish."""
        self.session.in_background = self.jobs.append

    def finish(self):
        for job in self.jobs:
            job()
        self.jobs.clear()
        self.session.update()

    def typed(self, text):
        self.session.input(text)
        self.session.update()

    def spoken(self, text):
        self.session.finish_speaking()
        self.session.approval_voice_at = 0.0
        self.session.utterance(text, confidence=0.95, final=True)
        self.session.update()


class AnswerPhrasesAtApprovals(Read):
    """“=” and “answer” send words to a question, so at an approval they decide nothing."""

    def test_they_approve_nothing_typed_or_spoken(self):
        for destructive in (False, True):
            for send in ("typed", "spoken"):
                for text in FOR_A_QUESTION:
                    self.setUp()
                    self.approval(destructive)
                    getattr(self, send)(text)
                    self.assertEqual((self.decisions, self.read, self.session.requests[0].remarks),
                                     ([], [], []), (destructive, send, text))

    def test_a_plain_yes_still_approves(self):
        for send, text in (("typed", "yes"), ("spoken", "Jarvis, yes")):
            self.setUp()
            self.approval()
            getattr(self, send)(text)
            self.assertEqual(self.decisions, [True], send)

    def test_the_words_after_it_go_with_your_decision(self):
        for send in ("typed", "spoken"):
            self.setUp()
            self.approval()
            getattr(self, send)("Jarvis, answer yes but keep the lockfile")
            self.assertEqual(self.decisions, [])
            getattr(self, send)("Jarvis, no")
            self.assertEqual(self.decisions, [False])
            self.assertIn("“yes but keep the lockfile”", self.passed[0])

    def test_a_reading_still_under_way_cannot_approve_after_one(self):
        self.approval()
        self.held()
        self.typed("that one looks fine to me")
        self.typed("=yes")
        self.finish()
        self.assertEqual(self.decisions, [])
        self.assertEqual(self.session.requests[0].remarks, ["that one looks fine to me"])


class CommentaryIsKept(Read):
    """Words that did not settle an approval still go with the decision that does."""

    WORDS = "fine by me but mind the lockfile"

    def settled(self, decision, *earlier):
        self.typed(decision)
        self.assertEqual(self.decisions, [decision == "yes"])
        for words in earlier or (self.WORDS,):
            self.assertIn(words, self.passed[0])

    def test_after_a_reading_that_is_unclear_fails_or_has_no_reader(self):
        for case in ("unclear", "failed", "no reader"):
            for decision in ("yes", "no"):
                self.setUp()
                self.verdict = OSError() if case == "failed" else ("unclear", True)
                if case == "no reader":
                    self.session.judge = None
                self.approval()
                self.typed(self.WORDS)
                self.assertEqual(self.decisions, [], case)
                self.settled(decision)

    def test_when_another_reply_or_your_decision_overtakes_the_reading(self):
        for decision in ("yes", "no"):
            self.setUp()
            self.approval()
            self.held()
            self.typed(self.WORDS)
            self.settled(decision)
            self.finish()
            self.assertEqual(len(self.passed), 1)

            self.setUp()
            self.verdict = ("unclear", True)
            self.approval()
            self.held()
            self.typed(self.WORDS)
            self.typed("and leave the config alone")
            self.finish()
            self.settled(decision, self.WORDS, "and leave the config alone")


class OtherScripts(Read):
    def test_a_condition_in_another_script_is_not_a_plain_yes(self):
        for text in ("Yes, लेकिन अभी नहीं", "yes, но не сейчас", "ok 但是不要"):
            self.assertIsNone(approval_reply(text), text)
            self.assertIsNone(consent.plain_reply(text), text)
            self.setUp()
            self.approval(destructive=True)
            self.typed(text)
            self.assertEqual(self.decisions, [], text)

    def test_a_plain_yes_in_other_words_still_counts(self):
        for text in ("ठीक है", "sí, adelante", "yes 👍️", "Yes."):
            self.setUp()
            self.approval()
            self.typed(text)
            self.assertEqual((self.decisions, self.read), ([True], []), text)


class Engines(unittest.TestCase):
    def test_each_engine_is_sent_the_shape_it_reads(self):
        from jarvis.engines import Claude, Codex
        for kind, message, expected in (
            (Claude, {"type": "control_request", "request_id": "r", "request": {
                "subtype": "can_use_tool", "tool_name": "AskUserQuestion",
                "input": {"questions": [{"question": "Which?", "multiSelect": True}]}}},
             lambda sent: sent["response"]["response"]["updatedInput"]["answers"] == {"Which?": "a, and b"}),
            (Codex, {"id": "r", "method": "item/tool/requestUserInput",
                     "params": {"questions": [{"id": "q", "question": "Which?"}]}},
             lambda sent: sent["result"]["answers"] == {"q": {"answers": ["a", "and b"]}}),
        ):
            events, sent = [], []
            engine = kind(".", lambda event, data: events.append(data))
            engine.send = sent.append
            engine.receive(message)
            events[-1].respond([["a", "and b"]])
            self.assertTrue(expected(sent[-1]), sent[-1])


if __name__ == "__main__":
    unittest.main()
