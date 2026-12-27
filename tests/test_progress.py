import unittest

from support import FakeSession, arguments, folder


class Progress(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self)))
        self.agent = self.session.conductor.spawn(folder(self), "fix the tests")
        self.session.finish_speaking()

    def job(self):
        return self.session.progress.jobs[self.agent.id]

    def later(self, seconds):
        job = self.job()
        job.started -= seconds
        job.said_at -= seconds
        self.session.finish_speaking()
        self.session.update()

    def test_a_long_quiet_stretch_is_filled_in_plain_words(self):
        self.agent.engine.receive({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit"}]}})
        self.later(30)
        self.assertNotIn("Still", " ".join(self.session.spoken()))
        self.later(40)
        self.assertEqual(self.session.spoken()[-1], "Still making changes, about a minute in.")
        self.assertEqual(self.job().wait, 120)

    def test_updates_keep_quiet_when_asked_to_and_during_music(self):
        for silence in ((self.session.mind, "quiet"), (self.session.screensaver, "playing")):
            setattr(*silence, True)
            said = len(self.session.spoken())
            self.job().said_at -= 300
            self.session.progress.update()  # Alone: the whole update would work out the music state afresh.
            self.assertEqual(len(self.session.spoken()), said)
            setattr(*silence, False)

    def test_a_time_is_mentioned_only_after_enough_finished_work(self):
        self.assertEqual(self.session.progress.forecast(self.agent), "")
        self.session.memory.write("durations.json", [{"workspace": "x", "kind": "solo", "seconds": 240}] * 3)
        self.assertEqual(self.session.progress.forecast(self.agent), "Work like this has usually taken about 4 minutes.")

    def test_asking_how_it_is_going_is_answered_at_once(self):
        sent = len(self.session.sent[self.agent.id])
        self.later(1)
        self.session.input("how's it going?")
        self.assertIn("I'm working through it", self.session.notes[-1][1])
        self.assertEqual(len(self.session.sent[self.agent.id]), sent)

    def test_finishing_records_the_time_and_one_job_needs_no_name(self):
        self.session.on_engine("delta", "All tests pass now.", self.agent)
        self.session.on_engine("done", None, self.agent)
        self.assertEqual(self.session.progress.jobs, {})
        self.assertEqual(self.session.memory.read("durations.json", [])[0]["kind"], "solo")
        self.session.finish_speaking()
        self.assertNotIn("Atlas is done", " ".join(self.session.spoken()))

    def test_stopped_work_is_not_measured(self):
        self.session.conductor.interrupt(self.agent)
        self.session.on_engine("done", None, self.agent)
        self.assertEqual(self.session.memory.read("durations.json", []), [])


if __name__ == "__main__":
    unittest.main()
