import time
import unittest
from unittest import mock

from support import FakeSession, arguments, folder

from jarvis.engines import Codex, Options, claude_limits
from jarvis.usage import Ledger

NOW = 1_800_000_000.0


class Plan(unittest.TestCase):
    def test_nothing_reported_is_unknown(self):
        self.assertEqual(Ledger().plan("claude", NOW), "Claude plan usage: unknown.")
        self.assertEqual(Ledger().warning("claude", NOW), "")

    def test_claude_fractions_become_percentages(self):
        ledger = Ledger()
        ledger.limit("claude", claude_limits({"unifiedWindows": {
            "five_hour": {"utilization": 0.48, "resetsAt": NOW + 600, "status": "allowed"},
            "seven_day": {"utilization": 0.82, "resetsAt": NOW + 90000, "status": "allowed_warning"}}}), NOW)
        said = ledger.plan("claude", NOW)
        self.assertIn("48% of the five-hour window used, resets at", said)
        self.assertIn("82% of the week used", said)
        warning = ledger.warning("claude", NOW)
        self.assertIn("82%", warning)
        self.assertNotIn("48%", warning)

    def test_a_window_that_has_reset_is_unknown_again(self):
        ledger = Ledger()
        ledger.limit("claude", claude_limits({"rateLimitType": "five_hour", "utilization": 0.9,
                                              "resetsAt": NOW + 60}), NOW)
        self.assertIn("90%", ledger.plan("claude", NOW))
        self.assertEqual(ledger.plan("claude", NOW + 61), "Claude plan usage: unknown.")
        self.assertEqual(ledger.warning("claude", NOW + 61), "")

    def test_no_figure_is_not_guessed(self):
        ledger = Ledger()
        ledger.limit("claude", claude_limits({"rateLimitType": "seven_day", "resetsAt": NOW + 60}), NOW)
        self.assertEqual(ledger.plan("claude", NOW), "Claude plan usage: unknown.")
        ledger.limit("claude", claude_limits({"rateLimitType": "seven_day", "status": "rejected",
                                              "resetsAt": NOW + 60}), NOW)
        self.assertIn("the week is used up", ledger.plan("claude", NOW))


class Engines(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self)))

    def test_claude_events_and_effort(self):
        agent = self.session.conductor.spawn(folder(self), effort="low")
        argv = agent.engine.arguments()
        self.assertEqual(argv[argv.index("--effort") + 1], "low")
        agent.engine.receive({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {
            "five_hour": {"utilization": 0.5, "resetsAt": time.time() + 600}}}})
        self.assertIn("50% of the five-hour window", self.session.ledger.report())

    def test_without_effort_the_flag_is_left_out(self):
        agent = self.session.conductor.spawn(folder(self))
        self.assertNotIn("--effort", agent.engine.arguments())

    def test_codex_reads_limits_merges_updates_and_sends_effort(self):
        agent = self.session.conductor.spawn(folder(self), engine="codex", effort="high")
        engine, sent = agent.engine, self.session.sent[agent.id]
        engine.initialized({})
        read = next(message for message in sent if message["method"] == "account/rateLimits/read")
        later = int(time.time()) + 600
        engine.receive({"id": read["id"], "result": {"rateLimits": {"limitId": "codex", "primary": {
            "usedPercent": 30, "windowDurationMins": 300, "resetsAt": later}}}})
        engine.receive({"method": "account/rateLimits/updated", "params": {"rateLimits": {
            "primary": {"usedPercent": 41, "windowDurationMins": 300, "resetsAt": None}}}})
        self.assertIn("41% of the five-hour window used, resets", self.session.ledger.plan("codex"))
        engine.thread = "thread"
        engine.prompt("hello")
        self.assertEqual(sent[-1]["params"]["effort"], "high")

    def test_a_codex_without_the_method_stays_quiet(self):
        events = []
        engine = Codex(folder(self), lambda event, data: events.append(event), Options())
        sent = []
        engine.send = sent.append
        engine.desk = mock.Mock()  # Its delete check is set up.
        engine.initialized({})
        read = next(message for message in sent if message["method"] == "account/rateLimits/read")
        engine.receive({"id": read["id"], "error": {"code": -32601, "message": "unknown method"}})
        self.assertEqual(events, [])

    def test_work_near_a_limit_comes_with_a_warning(self):
        self.session.ledger.limit("claude", [{"window": "week", "used": 85, "resets": time.time() + 600}])
        agent = self.session.conductor.spawn(folder(self), "Look into it", pair=False)
        notes = [text for one in self.session.fleet for _, text in one.notes]
        self.assertTrue(any("Heads up" in text for text in notes), notes)


if __name__ == "__main__":
    unittest.main()
