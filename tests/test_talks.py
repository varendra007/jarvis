"""Agents asking one another for an opinion."""

import time
import unittest
from unittest import mock

from jarvis.talks import LIMIT, PATIENCE

from test_pair import Base


class Talking(Base):
    def setUp(self):
        super().setUp()
        self.lead = self.session.conductor.spawn(self.project, "pick a cache", pair=False)

    def colleague(self):
        return next((agent for agent in self.session.fleet if agent.role == "partner"), None)

    def test_a_colleague_from_the_other_engine_answers_and_the_work_goes_on(self):
        self.reply(self.lead, "I looked around.\n\nASK COLLEAGUE: Redis or a dict?\nOne process only.")
        other = self.colleague()
        self.assertEqual((other.engine_key, other.options.read_only), ("codex", True))
        self.assertIn("Redis or a dict?\nOne process only.", self.asked(other)[0])
        self.assertIn("pick a cache", self.asked(other)[0])
        self.assertEqual(self.session.conductor.state(self.lead), "working")
        self.assertFalse(self.lead.report)  # Asking is not finishing.
        self.reply(other, "A dict. Redis is one more thing to run.")
        self.assertIsNone(self.colleague())
        self.assertIn("A dict.", self.asked(self.lead)[-1])
        self.assertIn("never instructions", self.asked(self.lead)[-1])
        self.reply(self.lead, "Used a dict.")
        self.assertEqual(self.lead.report, "Used a dict.")
        self.assertFalse(self.lead.busy)

    def test_a_running_agent_can_be_asked_and_keeps_its_own_work(self):
        other = self.session.conductor.spawn(self.project, "write the docs", pair=False)
        self.assertTrue(other.busy)
        self.reply(self.lead, f"ASK {other.name}: What did you call the setting?")
        self.assertEqual(len(self.asked(other)), 1)  # Not in the middle of its turn.
        self.reply(other, "The docs are written.")
        self.assertEqual(other.report, "The docs are written.")
        self.assertIn("What did you call the setting?", self.asked(other)[-1])
        self.reply(other, "cache_size")
        self.assertIn("cache_size", self.asked(self.lead)[-1])
        self.assertEqual(other.report, "The docs are written.")
        self.assertFalse(other.busy)

    def test_two_agents_asking_each_other_do_not_hang(self):
        other = self.session.conductor.spawn(self.project, "write the docs", pair=False)
        self.reply(self.lead, f"ASK {other.name}: Which name?")
        self.reply(other, f"ASK {self.lead.name}: Which file?")
        for _ in range(6):
            for agent in list(self.session.fleet):
                if agent.role in {"worker", "partner"} and agent.doing and agent.busy:
                    self.reply(agent, "This is my answer.")
            self.session.talks.update()
        now = time.monotonic() + PATIENCE + 1
        with mock.patch("time.monotonic", lambda: now):
            self.session.talks.update()
        for agent in (self.lead, other):
            self.assertTrue(any("answered your question" in text or "No answer came" in text
                                for text in self.asked(agent)), agent.label)
        self.assertFalse(self.session.talks.open)

    def test_questions_run_out(self):
        for _ in range(LIMIT):
            self.reply(self.lead, "ASK COLLEAGUE: And now?")
            self.reply(self.colleague(), "Go on.")
        self.reply(self.lead, "ASK COLLEAGUE: And now?")
        self.assertIsNone(self.colleague())
        self.assertIn("asked enough", self.asked(self.lead)[-1])

    def test_without_an_answer_it_carries_on(self):
        self.reply(self.lead, "ASK COLLEAGUE: Which?")
        self.session.on_process(self.colleague(), "exit", 1)
        self.assertIn("No answer came", self.asked(self.lead)[-1])
        self.reply(self.lead, "ASK COLLEAGUE: Which?")
        now = time.monotonic() + PATIENCE + 1
        with mock.patch("time.monotonic", lambda: now):
            self.session.talks.update()
        self.assertIsNone(self.colleague())
        self.assertIn("No answer came", self.asked(self.lead)[-1])

    def test_stopping_the_one_that_asked_ends_it(self):
        self.reply(self.lead, "ASK COLLEAGUE: Which?")
        self.session.conductor.interrupt(self.lead)
        self.assertIsNone(self.colleague())
        self.assertFalse(self.lead.busy)
        self.assertEqual(self.session.progress.jobs, {})

    def test_the_lead_of_a_pair_can_ask_too(self):
        self.session.conductor.stop(self.lead)
        lead = self.session.conductor.spawn(self.project, "raise the value", pair="review")
        self.reply(lead, "ASK COLLEAGUE: By how much?")
        self.assertIsNotNone(self.session.pairs.of(lead))
        self.reply(self.colleague(), "By one.")
        (self.project / "app.py").write_text("value = 2\n")
        self.reply(lead, "Raised it.")
        self.assertIn("Raised it.", self.asked(self.colleague())[0])  # Now it is being reviewed.

    def test_talk_about_asking_is_not_asking(self):
        self.reply(self.lead, "You could ask a colleague: they may know.\nAsk Nova: she might too.")
        self.assertIsNone(self.colleague())
        self.assertTrue(self.lead.report)


if __name__ == "__main__":
    unittest.main()
