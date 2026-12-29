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

    def test_a_streamed_error_cannot_become_a_success_report(self):
        self.finish(1)
        self.session.dispatch(self.agent, "Try another build")
        self.agent.engine.receive({"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Rate limit exceeded."}]}})
        self.agent.engine.receive({"type": "result", "is_error": True, "result": "Rate limit exceeded."})
        self.assertTrue(self.agent.reply_failed)
        self.assertFalse(self.agent.report)
        self.assertEqual(len(self.measures()), 1)
        self.assertIn("last turn failed", self.session.brain.context())
        self.assertEqual(self.session.briefings.latest()["said"], "Done.")

    def test_a_blocked_task_is_not_introduced_as_done(self):
        self.session.finish_speaking()
        self.agent.engine.receive({"type": "result", "result": "I couldn't open the project."})
        self.session.finish_speaking()
        self.assertEqual(self.session.spoken()[-1], "I couldn't open the project.")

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
