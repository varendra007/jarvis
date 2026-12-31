"""Jarvis knows what its agents run. The messages are those the CLIs send."""

import unittest

from jarvis.bridge import Call
from jarvis.commands import RUNNING
from jarvis.deeds import plain, unwrap

from support import FakeSession, arguments, folder


class Running(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.brain = self.session.fleet.primary
        self.root = folder(self)
        self.session.workspaces.add("shop", self.root)
        self.atlas = self.session.conductor.spawn(self.root, "fix the checkout", workspace="shop")
        self.session.finish_speaking()

    def claude(self, command, key="t1", agent=None, **more):
        (agent or self.atlas).engine.receive({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": key, "name": "Bash", "input": {"command": command, **more}}]}})

    def result(self, content, key="t1", error=False, details=None):
        self.atlas.engine.receive({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": key, "content": content, "is_error": error}]}, "tool_use_result": details})

    def use(self, tool, **values):
        answers = []
        call = Call(tool, values)
        call.reply = lambda content, error=False: answers.append((content, error))
        self.session.brain.handle(call)
        return answers[0][0]

    def state(self):
        return self.session.brain.context()

    def test_the_brain_is_told_the_command_that_runs_now(self):
        self.claude("npm test -- --watch=false", description="Run the unit tests")
        self.assertIn("running now: `npm test -- --watch=false` for", self.state())
        self.assertIn("npm test -- --watch=false · running", self.use("agent_commands"))
        self.assertIn("npm test -- --watch=false · running", self.use("check_agent", agent=self.atlas.name))
        self.result("ok")
        self.assertNotIn("running now: `", self.state())

    def test_how_it_ended_and_what_it_printed(self):
        self.claude("pytest -q")
        self.result("Exit code 1\nE   assert 3 == 4", error=True)
        self.claude("ls", key="t2")
        self.result("app.py", key="t2")
        said = self.use("agent_commands")
        self.assertIn("pytest -q · failed with exit code 1", said)
        self.assertIn("assert 3 == 4", said)
        self.assertIn("ls · succeeded", said)
        self.assertNotIn("pytest", self.use("agent_commands", words="ls"))

    def test_a_background_command_outlives_the_turn_and_then_ends(self):
        self.claude("npm run dev", run_in_background=True)
        self.result("Command running in background with ID: b1.", details={"backgroundTaskId": "b1"})
        self.session.on_engine("done", None, self.atlas)
        self.assertIn("`npm run dev` for 1 second in the background", self.state())
        self.atlas.engine.receive({"type": "system", "subtype": "task_notification", "tool_use_id": "t1", "status": "failed",
                                   "summary": 'Background command "npm run dev" failed (exit code 127)'})
        self.assertIn("failed with exit code 127", self.use("agent_commands"))

    def test_what_ran_in_front_ends_with_the_turn_and_everything_with_the_agent(self):
        self.claude("sleep 100")
        self.session.on_engine("done", None, self.atlas)
        self.assertIn("sleep 100 · stopped", self.use("agent_commands"))
        self.claude("npm run dev", key="t2", run_in_background=True)
        self.session.conductor.stop(self.atlas)
        self.assertIn("Running now:\nnothing", self.use("agent_commands"))

    def test_codex_commands_are_known_as_well(self):
        nova = self.session.conductor.spawn(folder(self), "check it", engine="codex")
        item = {"id": "c1", "type": "commandExecution", "command": "/bin/zsh -lc 'git status --short'"}
        nova.engine.receive({"method": "item/started", "params": {"item": item}})
        self.assertIn("running now: `git status --short`", self.state())
        nova.engine.receive({"method": "item/completed", "params": {"item": {
            **item, "status": "failed", "exitCode": 128, "aggregatedOutput": "fatal: not a git repository"}}})
        said = self.use("agent_commands", agent=nova.name)
        self.assertIn("git status --short · failed with exit code 128", said)
        self.assertIn("not a git repository", said)

    def test_the_same_id_on_two_agents_is_two_commands(self):
        nova = self.session.conductor.spawn(folder(self), "check it")
        self.claude("make one")
        self.claude("make two", agent=nova)
        self.result("done")
        self.assertIn("make one · succeeded", self.use("agent_commands"))
        self.assertIn("make two · running", self.use("agent_commands"))

    def test_asking_aloud_is_answered_at_once_in_plain_words(self):
        self.claude("python3 -m pytest /very/long/path", description="Run the unit tests")
        self.session.input("what commands are running right now?", voice=True)
        self.assertIn("in shop, is running “Run the unit tests”, 1 second so far.", self.session.spoken()[-1])
        self.assertIn("/very/long/path", self.brain.notes[-1][1])
        self.assertEqual([m for m in self.session.sent[self.brain.id] if m["type"] == "user"], [])
        self.result("Exit code 2\nno", error=True)
        self.session.on_engine("done", None, self.atlas)
        self.session.finish_speaking()
        self.session.input("what's running", voice=True)
        self.assertIn("Nothing is running right now.", " ".join(self.session.spoken()))
        self.assertIn("which failed with exit code 2", " ".join(self.session.spoken()))

    def test_hows_it_going_names_the_command(self):
        self.session.progress.start(self.atlas)
        self.claude("npm test")
        self.session.input("how's it going")
        self.assertIn("Right now that's npm test, 1 second so far.", self.brain.notes[-1][1])

    def test_only_questions_about_what_runs_are_taken(self):
        for words in ("what s running", "what is running", "what commands are running", "which tasks are you running",
                      "what is atlas running right now", "show me what the agents are running", "what command is running"):
            self.assertTrue(RUNNING.match(words), words)
        for words in ("what is running shoes", "what s running on port 80", "what are we running out of", "running"):
            self.assertFalse(RUNNING.match(words), words)

    def test_keys_are_hidden_and_mail_stays_out(self):
        self.claude("curl -H 'Authorization: Bearer abc123def456ghi' https://example.com")
        self.assertNotIn("abc123def456ghi", self.use("agent_commands") + self.state())
        self.session.conductor.ask_secretary("any mail?")
        secretary = next(agent for agent in self.session.fleet if agent.role == "secretary")
        secretary.engine.receive({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "m", "name": "mcp__claude_ai_Gmail__get_thread", "input": {}}]}})
        self.assertNotIn("Gmail", self.use("agent_commands"))

    def test_long_term_memory_has_what_ran_once(self):
        self.claude("make deploy-preview")
        self.result("fine")
        for _ in range(2):
            self.session.on_engine("done", None, self.atlas)
        self.assertEqual(self.use("recall", query="deploy-preview").count("make deploy-preview (succeeded)"), 1)

    def test_memory_can_be_searched_by_asking_and_by_typing(self):
        self.session.vault.know("The bank is on Church Street")
        self.assertIn("Church Street", self.use("recall", query="which bank"))
        self.session.input("/memory bank")
        self.assertIn("Church Street", self.brain.notes[-1][1])

    def test_shells_and_paths_are_left_out(self):
        self.assertEqual(unwrap(["bash", "-lc", "npm test"]), "npm test")
        self.assertEqual(unwrap("git log -5"), "git log -5")
        self.assertEqual(plain("cd /a/b && CI=1 /usr/bin/npm test --silent"), "npm test")


if __name__ == "__main__":
    unittest.main()
