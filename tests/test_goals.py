import time
import unittest

from jarvis.bridge import Call
from jarvis.conductor import Refusal

from support import FakeSession, arguments, folder


class Goals(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=self.home))
        self.addCleanup(self.session.close)
        self.brain = self.session.fleet.primary
        self.goals = self.session.goals
        self.session.finish_speaking()
        self.root = str(folder(self))
        self.session.workspaces.add("shop", self.root)

    def use(self, tool, **values):
        answers = []
        call = Call(tool, values)
        call.reply = lambda content, error=False: answers.append((content, error))
        self.session.brain.handle(call)
        return answers[0]

    def start(self, **extra):
        self.use("set_goal", goal="Make checkout fast", done_when="p95 is under 200 ms", workspace="shop", **extra)
        self.use("spawn_agent", workspace="shop", task="measure checkout", goal=1)
        return self.session.fleet.workers()[0]

    def report(self, agent, text):
        self.session.on_engine("delta", text, agent)
        self.session.on_engine("done", None, agent)
        self.session.finish_speaking()
        self.session.listening = False  # The moment for a follow-up question has passed.

    def prompts(self):
        return [message["message"]["content"][0]["text"] for message in self.session.sent[self.brain.id]
                if message["type"] == "user"]

    def goal(self):
        return self.goals.find(1)

    def test_a_round_done_by_a_pair_counts_as_well(self):
        self.use("set_goal", goal="Make checkout fast", done_when="p95 is under 200 ms", workspace="shop")
        self.use("spawn_agent", workspace="shop", task="measure checkout", goal=1, pair="review")
        for _ in range(8):
            for agent in list(self.session.fleet):
                if agent.busy and agent.role != "brain":
                    self.report(agent, "It takes 900 ms.\nVERDICT: AGREE")
        self.assertEqual(self.goal()["rounds"], 1)
        self.assertEqual(self.goals.links, {})

    def test_a_finished_round_brings_the_next_decision_by_itself(self):
        agent = self.start()
        self.report(agent, "It takes 900 ms, mostly in tax lookup.")
        self.session.update()
        asked = self.prompts()[-1]
        self.assertIn("Done when: p95 is under 200 ms", asked)
        self.assertIn("mostly in tax lookup", asked)
        self.assertIn("Round 1 of 8", asked)
        self.assertEqual(self.use("send_agent", agent=agent.name, message="cache the tax lookup", goal=1)[1], False)
        self.report(self.brain, "I'm having the lookup cached.")
        self.session.update()
        self.assertEqual(self.goal()["state"], "active")
        self.report(agent, "Now 150 ms.")
        self.session.update()
        self.assertIn("Round 2 of 8", self.prompts()[-1])
        self.use("update_goal", goal=1, state="done", note="p95 measured at 150 ms")
        self.report(self.brain, "Checkout is fast now.")
        self.session.update()
        self.assertEqual(self.goals.listing(), "No open goals.")

    def test_it_stops_at_its_limit_and_only_you_give_it_more(self):
        agent = self.start(rounds=1)
        self.report(agent, "Not there yet.")
        self.session.update()
        self.assertEqual(self.goal()["state"], "paused")
        self.assertEqual(self.prompts(), [])
        self.assertIn("because it has had 1 rounds", " ".join(text for _, text in self.brain.notes))
        self.use("update_goal", goal=1, state="active")
        self.assertEqual(self.goal()["limit"], 9)

    def test_jarvis_cannot_give_itself_more_rounds(self):
        agent = self.start()
        self.report(agent, "Not there yet.")
        self.session.update()
        said, refused = self.use("update_goal", goal=1, state="active")
        self.assertTrue(refused)
        self.assertIn("Only the user", said)

    def test_a_failed_or_stopped_agent_pauses_it(self):
        agent = self.start()
        self.session.conductor.interrupt(agent)
        self.session.on_engine("done", None, agent)
        self.session.update()
        self.assertEqual(self.goal()["state"], "paused")
        self.assertEqual(self.prompts(), [])

    def test_closing_its_agent_pauses_it(self):
        self.session.conductor.stop(self.start())
        self.session.update()
        self.assertEqual(self.goal()["state"], "paused")

    def test_a_nearly_used_plan_pauses_it(self):
        agent = self.start()
        self.session.ledger.limit("claude", [{"window": "week", "used": 95, "resets": time.time() + 999}])
        self.report(agent, "Halfway.")
        self.session.update()
        self.assertEqual(self.goal()["state"], "paused")
        self.assertEqual(self.prompts(), [])

    def test_a_decision_with_no_next_step_does_not_look_active_for_ever(self):
        self.report(self.start(), "Halfway.")
        self.session.update()
        self.report(self.brain, "Hmm.")
        self.session.update()
        self.assertEqual(self.goal()["state"], "paused")

    def test_a_dropped_goal_is_left_alone(self):
        agent = self.start()
        self.session.input("/goals drop 1")
        self.report(agent, "Halfway.")
        self.session.update()
        self.assertEqual(self.prompts(), [])
        self.assertEqual(self.goal()["state"], "dropped")

    def test_after_a_restart_it_waits_for_your_word(self):
        self.start()
        again = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=self.home))
        self.addCleanup(again.close)
        self.assertIn("waiting for a word from the user", again.goals.listing())
        self.assertIn("Make checkout fast", again.brain.context())
        self.assertIn("The goal to make checkout fast is waiting for you to say go on.", again.mind.briefing())

    def test_an_unknown_goal_starts_nothing(self):
        self.assertTrue(self.use("spawn_agent", workspace="shop", task="x", goal=7)[1])
        self.assertEqual(self.session.fleet.workers(), [])
        self.assertRaises(Refusal, self.goals.add, "x", " ")


if __name__ == "__main__":
    unittest.main()
