import unittest
from pathlib import Path

from support import FakeSession, arguments, folder

from jarvis.memory import board_entry, handoff

REPORT = """I fixed the login bug.

**Changed:** app.py
**Checked:**
- unit tests: 12 passed
- lint: clean

Open: nobody has tried it in a browser."""


class Handoff(unittest.TestCase):
    def test_the_closing_lines_are_picked_out(self):
        self.assertEqual(handoff(REPORT), {"changed": "app.py", "checked": "unit tests: 12 passed; lint: clean",
                                           "open": "nobody has tried it in a browser."})
        self.assertEqual(handoff("Nothing to add."), {})

    def test_a_report_without_them_is_kept_as_it_was(self):
        self.assertEqual(board_entry("Looked  into it.", "Looked into it."), "Looked into it.")

    def test_the_next_agent_is_given_them(self):
        session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(session.close)
        session.conductor.spawn(Path(session.args.cwd), "Fix it", pair=False, workspace="shop")
        agent, = session.fleet.workers()
        self.assertIn("“Changed:”", agent.options.instructions)
        session.on_engine("delta", REPORT, agent)
        session.on_engine("done", None, agent)
        board = session.memory.board("shop")
        self.assertIn("Changed: app.py | Checked: unit tests: 12 passed; lint: clean | Open: nobody", board)


if __name__ == "__main__":
    unittest.main()
