import unittest

from support import FakeSession, arguments, folder


def claude_reply(agent, **usage):
    agent.engine.receive({"type": "assistant", "message": {"content": [], "usage": usage}})


class Usage(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self)))
        self.claude = self.session.conductor.spawn(folder(self))
        self.codex = self.session.conductor.spawn(folder(self), engine="codex")

    def test_claude_context_is_the_last_call_and_totals_add_up(self):
        claude_reply(self.claude, input_tokens=5, cache_read_input_tokens=1000, cache_creation_input_tokens=200)
        self.assertEqual(self.claude.context, 1205)
        for _ in range(2):
            self.claude.engine.receive({"type": "result", "result": "", "usage": {
                "input_tokens": 5, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 200,
                "output_tokens": 30}})
        count = self.session.ledger.counts[self.claude.id]
        self.assertEqual((count.fresh, count.cached, count.output), (410, 2000, 60))

    def test_a_helper_of_claude_does_not_change_the_context(self):
        self.claude.engine.receive({"type": "assistant", "parent_tool_use_id": "helper",
                                    "message": {"content": [], "usage": {"input_tokens": 9}}})
        self.assertEqual(self.claude.context, 0)

    def test_codex_thread_totals_are_counted_once(self):
        def update(total, last):
            self.codex.engine.receive({"method": "thread/tokenUsage/updated", "params": {"tokenUsage": {
                "total": {"inputTokens": total, "cachedInputTokens": 0, "outputTokens": 0},
                "last": {"inputTokens": last, "cachedInputTokens": 0, "outputTokens": 0}}}})

        update(5000, 1000)  # A resumed thread already had 4000.
        update(5000, 1000)
        update(6500, 1500)
        self.assertEqual(self.session.ledger.counts[self.codex.id].fresh, 2500)
        self.assertEqual(self.codex.context, 1500)

    def test_compaction_is_counted_and_usage_is_answered_locally(self):
        self.claude.engine.receive({"type": "system", "subtype": "compact_boundary"})
        self.codex.engine.receive({"method": "thread/compacted", "params": {}})
        self.session.input("/usage")
        text = self.session.notes[-1][1]
        self.assertEqual(text.count("compacted 1×"), 2)
        self.assertIn("This run:", text)


class Compaction(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self)))

    def test_workers_are_compacted_earlier_than_the_clis_would(self):
        claude = self.session.conductor.spawn(folder(self))
        argv = claude.engine.arguments()
        self.assertEqual(argv[argv.index("--autocompact") + 1], "150000")
        codex = self.session.conductor.spawn(folder(self), engine="codex")
        self.assertEqual(codex.engine.thread_request()[1]["config"], {"model_auto_compact_token_limit": 150000})

    def test_the_limit_can_be_changed_or_switched_off(self):
        self.session.config.write("config.json", {"compact_at": {"worker": 0, "brain": 50000}})
        claude = self.session.conductor.spawn(folder(self))
        self.assertNotIn("--autocompact", claude.engine.arguments())
        self.assertEqual(self.session.compact_at("brain"), 50000)
        options = self.session.brain.options()
        self.addCleanup(self.session.brain.close)
        self.assertEqual(options.compact_at, 50000)


if __name__ == "__main__":
    unittest.main()
