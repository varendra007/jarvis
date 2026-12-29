import unittest

from support import FakeSession, arguments, folder


def codex_command(agent, command, key=1):
    agent.engine.receive({"id": key, "method": "item/commandExecution/requestApproval",
                          "params": {"command": command}})


class Unsent(unittest.TestCase):
    """A follow-up that is queued behind a busy agent must not vanish without anyone being told."""

    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self)))
        self.agent = self.session.conductor.spawn(folder(self), "Look into it", engine="codex")
        self.session.finish_speaking()
        self.assertTrue(self.agent.busy)
        self.session.dispatch(self.agent, "Then push the list", voice=True)

    def shown(self):
        return [text for _, text in self.agent.notes]

    def test_interrupting_says_which_queued_message_was_not_sent(self):
        dropped = self.session.conductor.interrupt(self.agent)
        self.assertEqual(dropped, ["Then push the list"])
        self.assertFalse(self.agent.pending_prompts, "stopping still stops it from running")
        self.assertTrue(any("Not sent" in text and "push the list" in text for text in self.shown()))

    def test_an_agent_that_dies_says_what_it_never_got(self):
        self.session.events.put(("engine", self.agent.id, "exit", 1))
        self.session.update()
        self.assertTrue(any("stopped unexpectedly: Then push the list" in text for text in self.shown()))

    def test_nothing_queued_means_nothing_said(self):
        self.agent.pending_prompts.clear()
        self.assertEqual(self.session.conductor.interrupt(self.agent), [])
        self.assertFalse(any("Not sent" in text for text in self.shown()))


class Fleet(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self)))
        self.project = folder(self)
        self.atlas = self.session.conductor.spawn(self.project, engine="codex")
        self.nova = self.session.conductor.spawn(folder(self), engine="codex")
        self.session.finish_speaking()

    def decisions(self, agent):
        return [message["result"]["decision"] for message in self.session.sent[agent.id] if "result" in message]

    def test_requests_are_asked_one_at_a_time_and_each_answer_is_acknowledged(self):
        state = self.session
        codex_command(self.atlas, "make")
        asked = len(state.spoken())
        codex_command(self.nova, "make check")
        self.assertEqual(len(state.spoken()), asked, "the second waits its turn")
        state.finish_speaking()
        state.decide(True)
        said = state.spoken()[-1]
        self.assertTrue(said.startswith("Okay, Atlas is going ahead. Now Nova, in "), said)
        self.assertIn("is waiting on you as well", said)
        state.finish_speaking()
        state.front_changed_at = float("-inf")
        state.decide(False)
        state.finish_speaking()
        self.assertEqual(state.spoken()[-1], "Okay, I told Nova no. That was the last one.")

    def test_a_lone_request_is_answered_without_a_speech(self):
        state = self.session
        codex_command(self.atlas, "make")
        state.finish_speaking()
        before = len(state.spoken())
        state.decide(True)
        self.assertEqual(len(state.spoken()), before)

    def test_colliding_approval_ids_answer_the_agent_that_asked(self):
        state = self.session
        codex_command(self.atlas, "make")
        codex_command(self.nova, "make check")
        state.decide(True)
        self.assertEqual(self.decisions(self.atlas), ["accept"])
        self.assertEqual(self.decisions(self.nova), [])
        state.decide(False)
        self.assertEqual(self.decisions(self.nova), ["decline"])

    def test_one_agent_finishing_keeps_the_other_agents_requests(self):
        state = self.session
        codex_command(self.atlas, "make")
        codex_command(self.nova, "make check")
        state.on_engine("done", None, self.atlas)
        self.assertEqual([request.owner for request in state.requests], [self.nova.id])
        codex_command(self.atlas, "make")
        state.on_engine("resolved", 1, self.atlas)
        self.assertEqual([request.owner for request in state.requests], [self.nova.id])
        state.events.put(("engine", self.nova.id, "exit", 1))
        state.update()
        self.assertFalse(state.requests)
        self.assertTrue(self.nova.failed)
        self.assertFalse(self.atlas.failed)

    def test_events_from_a_stopped_agent_are_ignored(self):
        state = self.session
        state.conductor.stop(self.atlas)
        state.events.put(("engine", self.atlas.id, "exit", 0))
        state.update()
        self.assertNotIn(self.atlas, list(state.fleet))

    def test_approve_right_after_the_request_changes_is_ignored(self):
        state = self.session
        codex_command(self.atlas, "make")
        codex_command(self.nova, "rm -r build")
        state.on_engine("done", None, self.atlas)  # Nova's request takes its place.
        state.decide(True, written=True)  # F5: deleting files is approved in writing.
        self.assertEqual(self.decisions(self.nova), [])
        self.assertEqual(len(state.requests), 1)
        state.front_changed_at -= 1
        state.decide(True, written=True)
        self.assertEqual(self.decisions(self.nova), ["accept"])

    def test_spoken_approval_names_the_agent_and_folder(self):
        state = self.session
        codex_command(self.atlas, "make")
        self.assertTrue(state.spoken()[-1].startswith(f"Atlas, in {self.project.name}: "))

    def test_names_route_requests_and_status_stays_local(self):
        state = self.session
        primary = state.fleet.primary
        state.input("Atlas, run the tests")
        state.input("tell nova to write the docs")
        self.assertIn(("You", "run the tests"), self.atlas.notes)
        self.assertIn(("You", "write the docs"), self.nova.notes)
        self.assertFalse(primary.busy)
        state.input("status")
        self.assertIn("Atlas, in", state.notes[-1][1])
        self.assertIn("working", state.notes[-1][1])
        state.input("focus Nova")
        self.assertIs(state.fleet.focused, self.nova)
        state.input("back to jarvis")
        self.assertIs(state.fleet.focused, primary)

    def test_a_voice_request_can_be_spoken_while_an_approval_waits(self):
        state = self.session
        codex_command(self.atlas, "make")
        state.finish_speaking()
        state.utterance("Hey Jarvis, Nova, write the docs", confidence=0.95)
        self.assertIn(("You", "write the docs"), self.nova.notes)
        self.assertEqual(len(state.requests), 1)
        state.utterance("Hey Jarvis, approve", confidence=0.95)
        self.assertEqual(self.decisions(self.atlas), ["accept"])

    def test_a_typed_answer_with_jarvis_in_front_still_answers(self):
        state = self.session
        codex_command(self.atlas, "make")
        state.input("Jarvis, go ahead")
        self.assertEqual(self.decisions(self.atlas), ["accept"])

    def test_jarvis_stop_drops_queued_announcements(self):
        state = self.session
        state.listen_key()
        state.announce("Atlas is done.")
        state.utterance("Jarvis stop")
        self.assertFalse(state.announcements)

    def test_stop_all_interrupts_every_working_agent(self):
        state = self.session
        state.input("Atlas, one")
        state.input("Nova, two")
        self.atlas.engine.turn = "a"
        self.nova.engine.turn = "b"
        state.utterance("Jarvis stop all")
        for agent in (self.atlas, self.nova):
            self.assertEqual(state.sent[agent.id][-1]["method"], "turn/interrupt")

    def test_background_results_wait_until_you_stop_talking(self):
        state = self.session
        state.input("Atlas, check the build")
        state.listen_key()
        spoken = len(state.spoken())
        state.on_engine("delta", "The build passed.", self.atlas)
        state.on_engine("done", None, self.atlas)
        self.assertEqual(len(state.spoken()), spoken)
        state.listening = False
        state.pump_announcements()
        self.assertEqual(state.spoken()[-1], "Atlas is done. The build passed.")

    def test_a_folder_without_commits_takes_one_writer(self):
        state = self.session
        state.input(f"/spawn {self.project} second writer")
        self.assertIn("only one agent can write there", state.notes[-1][1])
        self.assertEqual(len(state.fleet.workers()), 2)

    def test_the_worker_limit_is_enforced(self):
        state = self.session
        state.conductor.spawn(folder(self))
        state.conductor.spawn(folder(self))
        state.input(f"/spawn {folder(self)} one more")
        self.assertIn("already running", state.notes[-1][1])
        self.assertEqual(len(state.fleet.workers()), 4)


if __name__ == "__main__":
    unittest.main()
