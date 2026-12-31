"""Work of several steps, kept under a name and run one step after another."""

import unittest

from jarvis.conductor import Refusal

from support import FakeSession, arguments, folder


class Workflows(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=self.home))
        self.addCleanup(self.session.close)
        self.flows = self.session.workflows
        self.root = folder(self)
        self.session.workspaces.add("shop", self.root)
        self.flows.save("Release", ["Run the tests", "Tag {version} and push the tag", "Write notes for {version}"], "shop")

    def finish(self, agent, answer):
        self.session.on_engine("delta", answer, agent)
        self.session.on_engine("done", None, agent)
        self.session.update()

    def last(self):
        return self.flows.find("release")["runs"][-1]

    def asked(self, agent):
        return [message["message"]["content"] for message in self.session.sent[agent.id] if message["type"] == "user"]

    def test_steps_run_in_order_with_what_you_gave(self):
        agent, _ = self.flows.start("the release workflow".removeprefix("the "), {"Version": "2.1"})
        self.assertIn("Run the tests", str(self.asked(agent)[-1]))
        self.finish(agent, "All pass.")
        self.assertIn("Tag 2.1 and push", str(self.asked(agent)[-1]))
        self.assertEqual(self.last()["step"], 2)
        self.finish(agent, "Tagged.")
        self.finish(agent, "Notes written.")
        self.assertEqual((self.last()["state"], self.last()["note"]), ("done", "Notes written."))
        self.assertEqual(self.flows.runs, {})
        self.assertIn("The Release workflow is done, all 3 steps.", str(self.session.fleet.primary.notes))
        self.session.trail.update()
        self.assertEqual([event["state"] for event in self.session.trail.events(kind="workflow")], ["done", "running"])
        self.assertEqual([work["asked"] for work in reversed(self.session.trail.works())], [
            "Workflow Release, step 1 of 3: Run the tests", "Workflow Release, step 2 of 3: Tag 2.1 and push the tag",
            "Workflow Release, step 3 of 3: Write notes for 2.1"])

    def test_a_step_that_fails_ends_it(self):
        agent, _ = self.flows.start("release", {"version": "2.1"})
        self.finish(agent, "Two tests fail.\nSTEP FAILED: two tests fail")
        self.assertEqual((self.last()["state"], self.last()["note"]), ("failed", "step 1: two tests fail"))
        self.assertEqual(len(self.asked(agent)), 1)

    def test_what_it_needs_must_be_given(self):
        with self.assertRaisesRegex(Refusal, "needs version"):
            self.flows.start("release")

    def test_it_runs_once_at_a_time_and_ends_with_its_agent(self):
        agent, _ = self.flows.start("release", {"version": "1"})
        with self.assertRaisesRegex(Refusal, "running already"):
            self.flows.start("release", {"version": "2"})
        with self.assertRaisesRegex(Refusal, "Stop it first"):
            self.flows.drop("release")
        self.session.conductor.stop(agent)
        self.session.update()
        self.assertEqual(self.last()["state"], "stopped")
        self.assertEqual(self.flows.drop("release"), "Release")

    def test_changing_one_keeps_its_runs_and_place(self):
        agent, _ = self.flows.start("release", {"version": "1"})
        self.finish(agent, "no\nSTEP FAILED: no")
        flow = self.flows.save("release", ["Only this"])
        self.assertEqual((flow["workspace"], len(flow["runs"]), len(self.flows.all())), ("shop", 1, 1))

    def test_a_restart_ends_what_was_running(self):
        self.flows.start("release", {"version": "1"})
        self.flows.restore()
        self.assertEqual(self.last()["state"], "stopped")

    def test_nonsense_is_refused(self):
        for name, steps in (("", ["x"]), ("x", []), ("x", ["y"] * 30)):
            with self.assertRaises(Refusal):
                self.flows.save(name, steps)


if __name__ == "__main__":
    unittest.main()
