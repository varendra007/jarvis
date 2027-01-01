import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

from jarvis import brain
from jarvis.bridge import SERVER
from jarvis.engines import Claude

from support import FakeSession, arguments, folder


class BrainSession(unittest.TestCase):
    def setUp(self):
        self.project = folder(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.brain = self.session.fleet.primary

    def serve(self, work):
        """Run a blocking client while the main thread handles its tool calls."""
        result = []
        thread = threading.Thread(target=lambda: result.append(work()), daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while thread.is_alive() and time.monotonic() < deadline:
            self.session.update()
            time.sleep(0.005)
        self.assertFalse(thread.is_alive(), "the tool call did not return")
        return result[0]

    def request(self, **message):
        def work():
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.connect(self.session.brain.bridge.path)
                with connection.makefile("rw") as stream:
                    stream.write(json.dumps(message) + "\n")
                    stream.flush()
                    return json.loads(stream.readline())
        return self.serve(work)

    def call(self, tool, **tool_arguments):
        reply = self.request(token=self.session.brain.bridge.token, method="call", name=tool,
                             arguments=tool_arguments)
        return reply["content"][0]["text"], reply["isError"]

    def test_the_brain_is_limited_to_jarvis_tools(self):
        argv = self.brain.engine.arguments()
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,AskUserQuestion")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
        self.assertIn("--strict-mcp-config", argv)
        self.assertIn("--allowedTools=mcp__jarvis", argv)
        self.assertNotIn(self.session.brain.bridge.token, " ".join(argv))

    def test_every_tool_is_described_once_with_all_its_arguments(self):
        offered = [item["name"] for item in self.request(token=self.session.brain.bridge.token, method="list")["tools"]]
        argv = self.brain.engine.arguments()
        told = argv[argv.index("--system-prompt") + 1]
        self.assertNotIn("--append-system-prompt", argv)
        for item in brain.TOOLS:
            line = next((line for line in told.splitlines() if line.startswith(f"- {item['name']}(")), "")
            self.assertEqual(bool(line), item["name"] not in offered, item["name"])
            for name in item["inputSchema"]["properties"] if line else ():
                self.assertIn(name, line)
        self.assertEqual(set(brain.SELDOM) - {item["name"] for item in brain.TOOLS}, set())

    def test_the_other_things_are_done_by_name(self):
        text, error = self.call("do", name="add_workspace", arguments={"name": "shop", "path": str(self.project)})
        self.assertFalse(error, text)
        self.assertEqual(self.session.workspaces.find("shop")[1], self.project)
        self.assertFalse(self.call("do", name="list_workspaces")[1])
        self.assertFalse(self.call("do", name="save_skill", arguments={
            "name": "notes", "when": "Release notes are to be written.", "steps": "Keep them short."})[1])

    def test_a_wrong_call_says_how_it_goes(self):
        for given, said in (({"name": "fly"}, "nothing called 'fly'"),
                            ({"name": "board_chart", "arguments": {"measure": "smiles"}}, "measure: cards|finished"),
                            ({"name": "board_chart", "arguments": {}}, "board_chart(measure"),
                            ({"name": "merge_agent", "arguments": {"agent": "Atlas", "force": True}}, "check force")):
            text, error = self.call("do", **given)
            self.assertTrue(error, given)
            self.assertIn(said, text)

    def test_the_screen_shows_what_was_done_not_the_way(self):
        self.brain.engine.receive({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "1", "name": "mcp__jarvis__do", "input": {"name": "merge_agent"}}]}})
        self.assertEqual(self.brain.activity[-1], "merge_agent")

    def test_a_check_reads_at_once_and_does_nothing_else(self):
        (self.project / "notes.txt").write_text("the answer is 42\n")
        text, error = self.call("run_check", workspace=str(self.project), command="grep answer notes.txt")
        self.assertEqual((text, error), ("the answer is 42", False))
        for command in ("rm notes.txt", "echo x > notes.txt", "python3 notes.txt", "curl https://example.com",
                        "cat .env", "cat ~/.ssh/id_rsa", "gh pr list"):
            text, error = self.call("run_check", workspace=str(self.project), command=command)
            self.assertTrue(error, command)
        self.assertEqual((self.project / "notes.txt").read_text(), "the answer is 42\n")
        self.assertFalse(self.session.fleet.workers())

    def test_a_wrong_token_does_nothing(self):
        reply = self.request(token="guess", method="call", name="spawn_agent",
                             arguments={"workspace": str(self.project), "task": "x"})
        self.assertTrue(reply["isError"])
        self.assertFalse(self.session.fleet.workers())

    def test_spawning_through_a_tool_call_keeps_the_brain_on_screen(self):
        text, error = self.call("spawn_agent", workspace=str(self.project), task="write docs")
        self.assertFalse(error, text)
        worker = self.session.fleet.workers()[0]
        self.assertIs(self.session.fleet.focused, self.brain)
        sent = self.session.sent[worker.id][0]["message"]["content"][0]["text"]
        self.assertTrue(sent.startswith("write docs"))
        self.assertNotIn("<jarvis-state>", sent)

    def test_refusals_come_back_as_tool_errors(self):
        text, error = self.call("send_agent", agent="Nobody", message="hi")
        self.assertTrue(error)
        self.assertIn("no agent", text)
        text, error = self.call("no_such_tool")
        self.assertTrue(error)

    def test_the_brain_learns_what_an_interrupt_dropped(self):
        self.call("spawn_agent", workspace=str(self.project), task="write docs")
        text, error = self.call("send_agent", agent="Atlas", message="then push them")
        self.assertFalse(error, text)
        self.assertIn("not delivered yet", text)
        text, error = self.call("interrupt_agent", agent="Atlas")
        self.assertFalse(error, text)
        self.assertIn("then push them", text)
        self.assertIn("not delivered", text)

    def test_requests_to_the_brain_carry_the_current_state(self):
        self.call("spawn_agent", workspace=str(self.project), task="write docs")
        self.session.input("how is it going with the work")
        sent = self.session.sent[self.brain.id][-1]["message"]["content"][0]["text"]
        self.assertIn("<jarvis-state>", sent)
        self.assertIn("Agent Atlas: working", sent)
        self.assertIn(("You", "how is it going with the work"), self.brain.notes)

    def test_brain_questions_reach_the_user(self):
        self.brain.engine.receive({"type": "control_request", "request_id": "q", "request": {
            "subtype": "can_use_tool", "tool_name": "AskUserQuestion",
            "input": {"questions": [{"question": "Which project?"}]}}})
        self.assertEqual(self.session.requests[0].owner, self.brain.id)
        self.assertEqual(self.session.spoken()[-1], "Which project?")

    def test_the_brain_session_is_remembered(self):
        self.brain.engine.receive({"type": "system", "subtype": "init", "session_id": "brain-1"})
        self.assertEqual(self.session.memory.read("brain.json", {})["session"], "brain-1")
        self.session.start_brain()
        self.assertEqual(self.session.fleet.primary.options.resume, "brain-1")

    def test_a_session_that_cannot_reopen_starts_fresh_and_keeps_the_request(self):
        self.session.memory.write("brain.json", {"session": "gone"})
        self.session.start_brain()
        stale = self.session.fleet.primary
        stale.pending_prompts.append("hello")
        stale.ready = False
        self.session.events.put(("engine", stale.id, "exit", 1))
        self.session.update()
        fresh = self.session.fleet.primary
        self.assertIsNot(fresh, stale)
        self.assertEqual(fresh.options.resume, "")

    def test_the_mcp_server_lists_and_calls_tools(self):
        bridge = self.session.brain.bridge
        config = json.loads(Path(bridge.config()).read_text())["mcpServers"]["jarvis"]
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_workspaces"}},
        ]

        def work():
            return subprocess.run(
                [sys.executable, str(SERVER)], input="".join(json.dumps(item) + "\n" for item in messages),
                capture_output=True, text=True, timeout=10, env={**os.environ, **config["env"]}, check=True)

        replies = [json.loads(line) for line in self.serve(work).stdout.splitlines()]
        self.assertEqual([reply["id"] for reply in replies], [1, 2, 3])
        self.assertIn("spawn_agent", [item["name"] for item in replies[1]["result"]["tools"]])
        self.assertFalse(replies[2]["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
