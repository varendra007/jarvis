import unittest
from pathlib import Path

from jarvis.briefing import LONGEST, PIECE, from_report, headline, pieces
from jarvis.engines import Claude
from jarvis.pair import Step

from support import FakeSession, arguments, folder

FINDINGS = " ".join(f"Point {number} is that the thing numbered {number} needs doing, because it saves you time."
                    for number in range(1, 16))


class Text(unittest.TestCase):
    def test_a_long_briefing_is_cut_between_sentences_and_nothing_is_lost(self):
        found = pieces(FINDINGS)
        self.assertGreater(len(found), 3)
        self.assertTrue(all(len(piece) <= PIECE for piece in found))
        self.assertEqual(" ".join(found), FINDINGS)
        self.assertTrue(all(piece.endswith(".") for piece in found))

    def test_a_sentence_too_long_for_one_piece_is_cut_between_words(self):
        sentence = "word " * 200
        found = pieces(sentence)
        self.assertTrue(all(len(piece) <= PIECE for piece in found))
        self.assertEqual(" ".join(found).split(), sentence.split())

    def test_every_item_of_a_written_report_is_read_out_without_its_code(self):
        report = ("I looked at it.\n\n## Findings\n1. **Undo** is missing. It matters.\n2. Phone alerts are missing\n\n"
                  "```sh\nrm -rf build\n```\n| a | b |\n|---|---|\n\nNext, build undo.")
        said = from_report(report)
        for part in ("I looked at it.", "Findings.", "Undo is missing.", "Phone alerts are missing.",
                     "Next, build undo."):
            self.assertIn(part, said)
        for part in ("rm -rf", "**", "|", "It matters"):
            self.assertNotIn(part, said)

    def test_a_report_too_long_to_read_says_how_much_was_left(self):
        said = from_report("\n".join(f"- Item {number} " + "word " * 20 for number in range(100)))
        self.assertLess(len(said), LONGEST + 80)
        self.assertIn("more points I haven't read out.", said)

    def test_headline_is_the_opening(self):
        self.assertTrue(FINDINGS.startswith(headline(FINDINGS)))
        self.assertLessEqual(len(headline(FINDINGS)), 300)


class Telling(unittest.TestCase):
    def setUp(self):
        directory = folder(self)
        self.session = FakeSession(arguments(cwd=directory))
        self.session.start_brain()
        self.said()  # Get the greeting out of the way.

    def said(self):
        for _ in range(60):
            self.session.finish_speaking()
            self.session.pump_announcements()
        return " ".join(self.session.spoken())

    def worker(self):
        agent = self.session.conductor.spawn(Path(self.session.args.cwd), "Research the ideas")
        return agent

    def finish(self, agent, summary, body="Here is the written report."):
        voice = agent.spoken_reply
        agent.engine.receive({"type": "result", "result": f"{body}\n{voice.opening}{summary}{voice.closing}"})

    def test_finished_work_is_told_to_you_in_full(self):
        agent = self.worker()
        self.finish(agent, FINDINGS)
        heard = self.said()
        self.assertIn("Point 1 is that", heard)
        self.assertIn("Point 15 is that", heard)
        self.assertNotIn("terminal", heard)
        self.assertTrue(self.session.briefings.latest()["heard"])

    def test_you_can_ask_to_hear_it_again(self):
        agent = self.worker()
        self.finish(agent, "I found two ideas. Build undo first.")
        self.said()
        before = len(self.session.spoken())
        self.session.input("what was done", voice=True)
        self.assertIn("Build undo first.", " ".join(self.said().split()))
        self.assertGreater(len(self.session.spoken()), before)

    def test_quiet_holds_it_until_you_ask(self):
        self.session.mind.quiet = True
        agent = self.worker()
        self.finish(agent, "I fixed the sign in page.")
        self.assertNotIn("sign in page", self.said())
        self.assertFalse(self.session.briefings.latest()["heard"])
        self.session.input("brief me", voice=True)
        self.assertIn("sign in page", self.said())
        self.assertTrue(self.session.briefings.latest()["heard"])

    def test_nothing_is_said_during_a_call(self):
        self.session.mic_in_use = True
        agent = self.worker()
        self.finish(agent, "I fixed the sign in page.")
        self.assertNotIn("sign in page", self.said())
        self.session.mic_in_use = False
        self.assertIn("sign in page", self.said())

    def test_stop_ends_a_long_briefing(self):
        agent = self.worker()
        self.finish(agent, FINDINGS)
        self.session.pump_announcements()
        self.assertIn("Point 1 is", " ".join(self.session.spoken()))
        self.session.silence_reply()
        self.assertNotIn("Point 15", self.said())
        self.assertFalse(self.session.briefings.latest()["heard"])

    def test_a_step_that_is_not_the_end_of_the_work_asks_for_no_briefing(self):
        agent = self.worker()
        self.finish(agent, "Done.")
        self.session.send_prompt(agent, Step("Plan it.", voiced=False))
        self.assertIsNone(agent.spoken_reply)


if __name__ == "__main__":
    unittest.main()
