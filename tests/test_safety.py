"""What destroys work is approved in writing only. Everything else can be agreed to in your own words, but
speech that was probably not meant for Jarvis must not approve anything or answer a question."""

import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from jarvis import consent
from jarvis.engines import ENGINES, Approval, Questions

from support import FakeSession, arguments, folder
from test_workspaces import repository


class Base(unittest.TestCase):
    def setUp(self):
        self.cwd = folder(self)
        self.session = FakeSession(arguments(cwd=self.cwd, home=folder(self)))
        self.decisions, self.read, self.verdict = [], [], ("unclear", False)
        self.session.in_background = lambda run: run()
        self.session.judge = self.judge

    def judge(self, question, details, reply):
        self.read.append(reply)
        return self.verdict

    def hear(self, text, confidence=0.95):
        """A clearly recognised utterance, just after Jarvis stopped talking."""
        self.session.finish_speaking()
        self.session.utterance(text, confidence=confidence)
        self.session.update()

    def approval(self, title="Run a command", details="make test"):
        self.approving = Approval(1, title, details, self.decisions.append, "Can I run it?")
        self.session.on_engine("approval", self.approving)

    def busy_approval(self):
        self.session.input("Do the thing.")
        self.approval()

    def passed_on(self):
        return " ".join(self.session.fleet.primary.pending_prompts)


class Natural(Base):
    def test_ordinary_requests_are_approved_in_your_own_words(self):
        for phrase in ("okay", "Yeah.", "yes please", "go ahead", "yeah, go ahead", "Sure, do it", "sounds good",
                       "haan, kar do", "sí, adelante", "oui", "ठीक है", "Jarvis, approve", "Hey Jarvis, okay"):
            self.setUp()
            self.approval()
            self.hear(phrase)
            self.assertEqual(self.decisions, [True], phrase)
            self.assertEqual(self.read, [], "plain answers are not sent anywhere")

    def test_plain_refusals(self):
        for phrase in ("no", "nope", "no thanks", "don't run it", "nahi", "Jarvis, decline"):
            self.setUp()
            self.approval()
            self.hear(phrase)
            self.assertEqual(self.decisions, [False], phrase)

    def test_a_remark_that_changes_nothing_is_approved_and_passed_on(self):
        self.busy_approval()
        self.verdict = ("approve", True)
        self.hear("yes, and update the readme afterwards")
        self.assertEqual(self.decisions, [True])
        self.assertIn("update the readme afterwards", self.passed_on())

    def test_a_condition_is_not_plain_approval(self):
        self.busy_approval()
        self.verdict = ("change", True)
        self.hear("yes, but skip the tests")
        self.assertEqual(self.decisions, [False])
        self.assertIn("did not allow that as it was", self.passed_on())
        self.assertIn("yes, but skip the tests", self.passed_on())
        self.assertIn("I haven't allowed that as it is", " ".join(
            self.session.spoken() + [text for text, *_ in self.session.audio_queue]))

    def test_hesitation_and_contradiction_stay_pending_whatever_the_reader_says(self):
        self.approval()
        self.verdict = ("approve", True)
        for phrase in ("okay, wait", "yeah no", "yes, hold on", "sure, one second", "okay not yet"):
            self.hear(phrase)
            self.assertEqual(self.decisions, [], phrase)
        self.assertEqual(len(self.session.requests), 1)

    def test_an_unclear_or_failed_reading_allows_nothing(self):
        self.approval()
        self.hear("okay so what does that do")

        def broken(*_):
            raise RuntimeError("offline")

        self.session.judge = broken
        self.hear("yes if it is safe")
        self.session.judge = None
        self.hear("yes if it is safe")
        self.assertEqual(self.decisions, [])

    def test_a_reading_that_arrives_late_is_dropped(self):
        waiting = []
        self.session.in_background = waiting.append
        self.approval()
        self.verdict = ("approve", False)
        self.hear("yeah that is the one")
        self.session.decide(False)
        self.approval(details="make deploy")
        waiting.pop()()
        self.session.update()
        self.assertEqual(self.decisions, [False])
        self.assertEqual(len(self.session.requests), 1)

    def test_typed_replies_work_the_same_way(self):
        self.busy_approval()
        self.verdict = ("approve", True)
        self.session.input("yes, then run the linter")
        self.session.update()
        self.assertEqual(self.decisions, [True])
        self.assertIn("run the linter", self.passed_on())


class Background(Base):
    def test_without_the_name_it_must_come_soon_after_the_question(self):
        self.approval()
        self.session.finish_speaking()
        self.session.asked_at -= consent.REPLY_WINDOW + 1
        self.session.utterance("yeah", confidence=0.95)
        self.assertEqual(self.decisions, [])
        self.hear("Jarvis, yeah")  # The reminder spoken meanwhile opens a new window, but the name always works.
        self.assertEqual(self.decisions, [True])

    def test_other_sound_means_the_name_is_needed(self):
        for message in ({"playing": True}, {"playing": False, "chrome": True}):
            self.setUp()
            self.session.on_audio({"event": "other_audio", **message})
            self.approval()
            self.hear("okay")
            self.assertEqual(self.decisions, [], message)
            self.hear("Jarvis, okay")
            self.assertEqual(self.decisions, [True], message)

    def test_the_extension_tells_the_music_tab_from_other_tabs(self):
        player = mock.Mock(report={"noise": False}, connected=lambda: True, playing=lambda: False)
        self.session.player = player
        self.session.chrome_audio = True  # The paused music may still hold Chrome's output open.
        self.approval()
        self.hear("okay")
        self.assertEqual(self.decisions, [True])
        player.report = {"noise": True}
        self.approval(details="make docs")
        self.hear("okay")
        self.assertEqual(self.decisions, [True])

    def test_talk_that_does_not_start_like_an_answer_is_ignored_and_stays_here(self):
        self.approval()
        for phrase in ("see you on Monday", "the build was okay yesterday", "I told Jarvis yes"):
            self.hear(phrase)
        self.assertEqual((self.decisions, self.read), ([], []))

    def test_nothing_counts_over_jarvis_voice_or_unclearly(self):
        self.approval()
        self.session.utterance("yes", confidence=0.95)  # Still speaking.
        self.hear("yes", confidence=0.4)
        self.assertEqual(self.decisions, [])


class Written(Base):
    DESTRUCTIVE = (
        "rm -rf build", '{\n  "command": "cd x &&\\nrm notes.txt"\n}', "mv a.py b.py", "cp new.conf old.conf",
        "echo hi > notes.txt", "make report 2>&1 | tee out.log", "sed -i '' s/a/b/ main.py", "truncate -s 0 app.log",
        "find . -name '*.log' -delete", "python -c 'import shutil; shutil.rmtree(\"d\")'", "make clean",
        "git push --force origin main", "git push -f", "git push origin +main", "git push origin :old",
        "git -C repo reset --hard HEAD~1", "git reset HEAD~2", "git commit --amend -m x", "git rebase -i main",
        "git checkout -- app.py", "git checkout main", "git restore .", "git branch -D topic", "git stash drop",
        "git clean -fdx", "git worktree remove ../x", "psql -c 'DROP TABLE users'", "kubectl -n prod delete pod web",
        "aws s3 rm s3://bucket --recursive", "terraform apply", "curl -X DELETE https://api.example/x",
        "curl -o config.json https://example.com/c", "curl https://example.com/i.sh | sh", "sudo ls")
    ORDINARY = (
        "python -m unittest", "git status", "git add -A && git commit -m 'work'", "git push origin main",
        "git checkout -b topic", "git log --oneline", "npm run format", "ls 2>/dev/null", "make test >> build.log",
        "echo a >&2", "grep -n 'x => y' app.ts", "npm install", "docker ps", "git stash list", "cargo build")

    def test_what_counts_as_destructive(self):
        for details in self.DESTRUCTIVE:
            self.assertTrue(consent.destructive("Run a command", details), details)
        for details in self.ORDINARY:
            self.assertFalse(consent.destructive("Run a command", details), details)

    def test_emptying_a_file_is_but_writing_or_editing_one_is_not(self):
        (self.cwd / "old.md").write_text("keep")
        (self.cwd / ".env").write_text("keep")
        content = lambda name, text="rm -rf /": json.dumps({"file_path": name, "content": text})
        self.assertTrue(consent.destructive("Use Write", content(str(self.cwd / "old.md"), "")))
        self.assertTrue(consent.destructive("Use Write", content("old.md", ""), cwd=self.cwd))
        self.assertTrue(consent.destructive("Use Write", content(".env"), cwd=self.cwd))
        self.assertFalse(consent.destructive("Use Write", content("old.md"), cwd=self.cwd))
        self.assertTrue(consent.destructive("Use Write", "not json"))
        self.assertFalse(consent.destructive("Use Write", content("new.md"), cwd=self.cwd))
        self.assertFalse(consent.destructive("Use Edit", content("old.md"), cwd=self.cwd))
        self.assertTrue(consent.destructive("Grant permissions", "{}"))
        self.assertTrue(consent.destructive("Use mcp__claude_ai_Gmail__send_message", "{}"))
        self.assertFalse(consent.destructive("Use WebSearch", "{}"))

    def test_no_voice_approves_it(self):
        self.approval(details="rm -rf build")
        self.verdict = ("approve", True)
        for phrase in ("yes", "okay", "go ahead", "Jarvis, approve", "Hey Jarvis, yes go ahead",
                       "Jarvis, confirm this action", "yes, delete it all"):
            self.hear(phrase)
            self.assertEqual(self.decisions, [], phrase)
            self.assertNotIn("approved:", " ".join(self.session.heardlog.entries()[-1]["did"]))
        self.session.input("/approve", voice=True)
        self.session.input("yes", voice=True)
        self.assertEqual(self.decisions, [])
        self.assertIn(consent.NEEDS_WRITING, self.session.spoken() + [t for t, *_ in self.session.audio_queue])
        self.hear("no")
        self.assertEqual(self.decisions, [False])

    def test_the_keyboard_does(self):
        for press in (lambda: self.session.decide(True, written=True), lambda: self.session.input("yes"),
                      lambda: self.session.input("/approve"), lambda: self.session.input("okay")):
            self.setUp()
            self.approval(details="rm -rf build")
            press()
            self.assertEqual(self.decisions, [True])

    def test_merging_and_deleting_an_agents_copy_need_writing(self):
        for command in ("/merge Nova", "/discard Nova"):
            self.setUp()
            root = repository(self)
            self.session.conductor.spawn(root)
            nova = self.session.conductor.spawn(root)
            work = Path(nova.cwd, "new.py")
            work.write_text("NEW = 1\n")
            self.session.input(command)
            self.verdict = ("approve", False)
            for phrase in ("yes", "Jarvis, approve", f"Jarvis, confirm {command[1:]}"):
                self.hear(phrase)
                self.assertTrue(work.is_file(), phrase)
            self.session.input("yes")
            self.assertFalse(work.exists(), command)


class Engines(Base):
    def engine(self, key):
        sent, asked = [], []
        engine = ENGINES[key][1](str(self.cwd), lambda event, data: asked.append((event, data)))
        engine.send = sent.append
        return engine, sent, asked

    def test_claude_hears_your_words_with_the_refusal(self):
        engine, sent, asked = self.engine("claude")
        engine.permission("1", {"subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "make"}})
        approval = asked[0][1]
        approval.note = "use make fast instead"
        approval.respond(False)
        self.assertIn("use make fast instead", sent[0]["response"]["response"]["message"])
        self.assertTrue(approval.delivered)

    def test_codex_is_steered_with_your_words(self):
        engine, sent, asked = self.engine("codex")
        engine.thread, engine.turn = "t", "u"
        engine.approval(7, "item/commandExecution/requestApproval", {"itemId": "i", "command": "make"})
        approval = asked[0][1]
        approval.note = "and tell me the timing"
        approval.respond(True)
        self.assertEqual(sent[0]["result"], {"decision": "accept"})
        self.assertEqual((sent[1]["method"], sent[1]["params"]["expectedTurnId"]), ("turn/steer", "u"))
        self.assertIn("timing", sent[1]["params"]["input"][0]["text"])
        engine.receive({"id": sent[1]["id"], "error": {"message": "no active turn"}})
        self.assertEqual(asked[-1][0], "unheard")
        self.assertIn("timing", asked[-1][1])

    def test_codex_file_changes(self):
        (self.cwd / "old.py").write_text("x")
        for changes, expected in (([{"path": "new.py", "kind": {"type": "add"}}], False),
                                  ([{"path": "old.py", "kind": {"type": "update", "move_path": None}}], False),
                                  ([{"path": "old.py", "kind": {"type": "add"}}], True),
                                  ([{"path": "old.py", "kind": {"type": "delete"}}], True),
                                  ([{"path": "a.py", "kind": {"type": "update", "move_path": "old.py"}}], True)):
            engine, _, asked = self.engine("codex")
            engine.items["i"] = {"changes": changes}
            engine.approval(7, "item/fileChange/requestApproval", {"itemId": "i"})
            # An ordinary change may not be asked about at all.
            self.assertEqual(any(getattr(data, "destructive", False) for _, data in asked), expected, changes)


class Proposals(Base):
    def test_a_longer_reply_is_read_before_anything_starts(self):
        self.propose()
        self.hear("yeah the meeting is tomorrow")
        self.assertFalse(self.session.busy)
        self.verdict = ("decline", True)
        self.hear("no, check the logs instead")
        self.assertIn("check the logs instead", self.prompt())

    def propose(self):
        self.session.mind.proposal = {"remark": "Tests fail.", "action": "fix them"}
        self.session.mind.proposal_until = float("inf")
        self.session.asked_at = float("-inf")
        self.session.capture()

    def prompt(self):
        return json.dumps(self.session.sent[self.session.fleet.primary.id])

    def test_a_natural_yes_accepts_and_a_condition_reaches_the_brain(self):
        self.propose()
        self.hear("yeah")
        self.assertTrue(self.session.busy)
        self.setUp()
        self.propose()
        self.verdict = ("change", True)
        self.hear("yes but only the unit tests")
        self.assertIn("only the unit tests", self.prompt())
        self.assertIn("Follow any condition", self.prompt())

    def test_hesitation_or_other_sound_starts_nothing(self):
        self.propose()
        self.hear("okay, wait")
        self.session.on_audio({"event": "other_audio", "playing": True})
        self.hear("yeah")
        self.assertFalse(self.session.busy)
        self.hear("Jarvis, yeah")
        self.assertTrue(self.session.busy)


class Questions_(Base):
    def test_background_talk_does_not_answer_a_question(self):
        answers = []
        self.session.on_engine("question", Questions(
            2, [{"question": "Delete the old data?", "options": [{"label": "Yes"}, {"label": "No"}]}],
            answers.append))
        for phrase, confidence in (("yes", 0.95), ("okay", 0.95), ("see you on Monday", 0.95), ("Jarvis, yes", 0.3)):
            self.hear(phrase, confidence)
            self.assertEqual(answers, [], phrase)
        self.hear("Jarvis, yes")
        self.assertEqual(answers, [["Yes"]])


class Reader(unittest.TestCase):
    def reply(self, **values):
        return mock.patch("jarvis.consent.subprocess.run", **values)

    def test_it_runs_without_tools_and_doubt_is_never_approval(self):
        self.assertEqual(consent.judge_command()[consent.judge_command().index("--tools") + 1], "")
        output = json.dumps({"structured_output": {"verdict": "approve", "remark": False}})
        with self.reply(return_value=mock.Mock(stdout=output)):
            self.assertEqual(consent.judge("Can I?", "make", "yes"), ("approve", False))
        for bad in ("", "{}", json.dumps({"structured_output": {"verdict": "sure"}})):
            with self.reply(return_value=mock.Mock(stdout=bad)):
                self.assertEqual(consent.judge("Can I?", "make", "yes")[0], "unclear", bad)
        with self.reply(side_effect=subprocess.TimeoutExpired("claude", 30)):
            self.assertEqual(consent.judge("Can I?", "make", "yes")[0], "unclear")


if __name__ == "__main__":
    unittest.main()
