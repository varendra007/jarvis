import unittest
from pathlib import Path

from support import FakeSession, arguments, folder


class Measuring(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.conductor.spawn(Path(self.session.args.cwd), "Build it", pair=False)
        self.agent, = self.session.fleet.workers()

    def finish(self, tokens):
        self.session.on_engine("usage", {"fresh": tokens, "cached": 5, "output": 1}, self.agent)
        self.session.on_engine("delta", "Done.", self.agent)
        self.session.on_engine("done", None, self.agent)

    def measures(self):
        return self.session.memory.read("measures.json", [])

    def test_a_job_is_measured_step_by_step(self):
        self.finish(100)
        measure, = self.measures()
        self.assertEqual((measure["agent"], measure["review"], measure["corrected"]), (self.agent.label, "none", False))
        step, = measure["steps"]
        self.assertEqual((step["stage"], step["fresh"], step["cached"], step["output"]), ("work", 100, 5, 1))
        self.assertIn("101 new tokens", self.session.progress.measured())

    def test_sending_it_back_counts_as_a_correction(self):
        self.finish(1)
        self.session.dispatch(self.agent, "That's not what I asked for, redo it")
        self.assertTrue(self.measures()[0]["corrected"])

    def test_the_next_piece_of_work_does_not(self):
        self.finish(1)
        self.session.dispatch(self.agent, "Now add a changelog")
        self.finish(1)
        self.assertEqual([item["corrected"] for item in self.measures()], [False, False])


if __name__ == "__main__":
    unittest.main()
