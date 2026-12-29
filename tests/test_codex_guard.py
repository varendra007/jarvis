"""Codex asks in writing before it deletes or overwrites."""

import json
import os
import queue
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis import codex_guard
from jarvis.engines import ENGINES, Codex, Options
from tests.support import FakeSession, folder

HOOK = str(Path(codex_guard.__file__).resolve())


def patch(*lines):
    return "\n".join(("*** Begin Patch", *lines, "*** End Patch"))


def bash(command, cwd):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}


class WhatDestroys(unittest.TestCase):
    def setUp(self):
        self.cwd = str(folder(self))
        Path(self.cwd, "kept.txt").write_text("mine")

    def asked(self, tool, text):
        return codex_guard.question({"tool_name": tool, "tool_input": {"command": text}, "cwd": self.cwd})

    def test_commands(self):
        self.assertIn("rm kept.txt", self.asked("Bash", "rm kept.txt")["details"])
        self.assertIsNotNone(self.asked("Bash", "echo > kept.txt"))  # Emptied.
        self.assertIsNone(self.asked("Bash", "echo x > kept.txt"))  # Ordinary writing.
        self.assertIsNone(self.asked("Bash", "echo x > new.txt"))
        self.assertIsNone(self.asked("Bash", "ls -la"))

    def test_patches(self):
        for lines in (["*** Delete File: kept.txt"], ["*** Add File: kept.txt", "+"],
                      ["*** Update File: kept.txt", "@@", "-mine"],
                      ["*** Update File: kept.txt", "*** Move to: /etc/hosts"]):
            self.assertIsNotNone(self.asked("apply_patch", patch(*lines)), lines)
        self.assertIsNone(self.asked("apply_patch", patch("*** Add File: new.txt", "+x")))
        self.assertIsNone(self.asked("apply_patch", patch("*** Add File: kept.txt", "+yours")))
        self.assertIsNone(self.asked("apply_patch", patch("*** Update File: kept.txt", "@@", "-mine", "+yours")))
        self.assertIsNotNone(self.asked("apply_patch", "something else"))


class TheHook(unittest.TestCase):
    def setUp(self):
        self.cwd = str(folder(self))
        self.asked, self.left = queue.Queue(), queue.Queue()
        self.desk = codex_guard.Desk(self.asked.put, self.left.put)
        self.addCleanup(self.desk.close)

    def start(self, call, socket=True):
        env = {name: value for name, value in os.environ.items() if name != codex_guard.SOCKET}
        if socket:
            env[codex_guard.SOCKET] = self.desk.path
        process = subprocess.Popen([sys.executable, "-I", HOOK], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   text=True, env=env)
        process.stdin.write(call if isinstance(call, str) else json.dumps(call))
        process.stdin.close()
        self.addCleanup(process.stdout.close)
        return process

    def result(self, process):
        process.wait(timeout=20)
        text = process.stdout.read()
        return json.loads(text)["hookSpecificOutput"] if text else None

    def test_waits_for_your_answer(self):
        for allow in (False, True):
            process = self.start(bash("rm a.txt", self.cwd))
            request = self.asked.get(timeout=20)
            self.assertIsNone(process.poll())
            self.desk.answer(request["key"], allow, "Keep that one.")
            result = self.result(process)
            if allow:
                self.assertIsNone(result)
            else:
                self.assertEqual(result["permissionDecision"], "deny")
                self.assertIn("Keep that one.", result["permissionDecisionReason"])

    def test_what_destroys_nothing_is_not_asked_about(self):
        self.assertIsNone(self.result(self.start(bash("ls", self.cwd))))
        self.assertTrue(self.asked.empty())

    def test_anything_going_wrong_refuses(self):
        for process in (self.start(bash("rm a.txt", self.cwd), socket=False), self.start("not json")):
            self.assertEqual(self.result(process)["permissionDecision"], "deny")

    def test_closing_the_desk_refuses(self):
        process = self.start(bash("rm a.txt", self.cwd))
        self.asked.get(timeout=20)
        self.desk.close()
        self.assertEqual(self.result(process)["permissionDecision"], "deny")

    def test_a_hook_that_stops_waiting_takes_its_question_back(self):
        process = self.start(bash("rm a.txt", self.cwd))
        request = self.asked.get(timeout=20)
        process.kill()
        process.wait()
        self.assertEqual(self.left.get(timeout=10), request["key"])


def starting(session, agent):
    """Like FakeSession.launch, but the engine has not answered yet, as when it is really starting."""
    sent = session.sent[agent.id] = []
    agent.engine = ENGINES[agent.engine_key][1](
        agent.cwd, lambda event, data: session.on_engine(event, data, agent), agent.options)
    agent.engine.send = sent.append
    return True


class InJarvis(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession()
        self.events = []
        self.engine = Codex(folder(self), lambda event, data: self.events.append((event, data)), Options())
        self.sent = []
        self.engine.send = self.sent.append
        self.engine.desk = mock.Mock()
        self.addCleanup(self.engine.desk.reset_mock)

    def ask(self):
        self.engine.receive({"method": "jarvis/destructive",
                             "params": {"key": "guard-1", "title": "Run a command", "details": "rm a.txt"}})
        return self.events.pop()[1]

    def test_the_request_needs_writing_and_carries_your_words(self):
        approval = self.ask()
        self.assertTrue(approval.destructive)
        approval.note = "Archive it instead."
        approval.respond(False)
        key, allow, reason = self.engine.desk.answer.call_args[0]
        self.assertEqual((key, allow), ("guard-1", False))
        self.assertIn("Archive it instead.", reason)
        self.assertTrue(approval.delivered)

    def methods(self):
        return [message.get("method") for message in self.sent]

    def check(self, reply):
        """Start, and answer the question about hooks with ``reply``."""
        self.sent.clear()
        self.events.clear()
        self.engine.initialized({})
        self.assertNotIn("thread/start", self.methods())  # Not before the hook is known to run.
        asked = next(message for message in self.sent if message["method"] == "hooks/list")
        self.engine.receive({"id": asked["id"], **reply})

    def listed(self, **changes):
        hook = {"source": "sessionFlags", "command": f"python -I {HOOK}", "trustStatus": "trusted", "enabled": True}
        return {"result": {"data": [{"hooks": [dict(hook, **changes)]}]}}

    def refused(self):
        self.assertNotIn("thread/start", self.methods())
        self.assertEqual([event for event, _ in self.events], ["error", "done"])
        self.assertIn("didn't start Codex", self.events[0][1])

    def test_a_thread_is_opened_only_once_the_hook_is_known_to_run(self):
        self.check(self.listed())
        self.assertIn("thread/start", self.methods())
        for reply in (self.listed(trustStatus="untrusted"), self.listed(enabled=False),
                      {"result": {"data": []}}, {"error": {"message": "unknown method"}}):
            self.check(reply)
            self.refused()

    def test_a_hook_that_could_not_be_set_up_opens_no_thread(self):
        self.engine.desk, self.engine.unguarded = None, "Codex did not answer in time."
        self.sent.clear()
        self.engine.initialized({})
        self.assertNotIn("hooks/list", self.methods())
        self.refused()

    def test_an_unguarded_agent_is_offline_and_is_sent_nothing(self):
        with mock.patch.object(FakeSession, "launch", starting):
            agent = self.session.conductor.spawn(folder(self), "tidy up", engine="codex", pair=False)
        self.assertEqual(list(agent.pending_prompts), ["tidy up"])
        agent.engine.initialized({})
        sent = [message.get("method") for message in self.session.sent[agent.id]]
        self.assertNotIn("thread/start", sent)
        self.assertNotIn("turn/start", sent)
        self.assertEqual(self.session.conductor.state(agent), "offline")
        self.assertEqual(list(agent.pending_prompts), [])
        self.assertIn("didn't start Codex", " ".join(self.session.spoken()))

    def test_only_its_own_hook_is_trusted(self):
        listed = {"data": [{"hooks": [
            {"source": "user", "command": "theirs", "key": "a", "currentHash": "sha256:1"},
            {"source": "sessionFlags", "command": f"python -I {HOOK}", "key": "b", "currentHash": "sha256:2"}]}]}
        with mock.patch.dict(codex_guard.TRUSTED, clear=True), \
                mock.patch.object(codex_guard, "listed_hooks", return_value=listed):
            flags = codex_guard.flags(folder(self))
        self.assertEqual(flags[3], 'hooks.state={"b"={trusted_hash="sha256:2"}}')

    def test_a_read_only_session_needs_no_hook(self):
        engine = Codex(folder(self), lambda event, data: None, Options(read_only=True))
        with mock.patch("jarvis.engines.without_tools", return_value=[]), \
                mock.patch("jarvis.engines.JsonProcess"), mock.patch.object(codex_guard, "flags") as flags:
            engine.start(lambda event, data: None)
        flags.assert_not_called()
        self.assertIsNone(engine.desk)


if __name__ == "__main__":
    unittest.main()
