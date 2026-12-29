import json
import subprocess
import unittest
from unittest import mock

from jarvis import engines
from jarvis.pair import PATIENCE, agrees

from support import FakeSession, arguments, folder


def git(where, *command):
    subprocess.run(["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@example.com", *command],
                   check=True, capture_output=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.project = folder(self)
        git(self.project, "init", "-q")
        (self.project / "app.py").write_text("value = 1\n")
        git(self.project, "add", ".")
        git(self.project, "commit", "-qm", "start")
        self.session = FakeSession(arguments(cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)

    def start(self, **options):
        lead = self.session.conductor.spawn(self.project, "raise the value", pair=True, **options)
        pair = self.session.pairs.of(lead)
        return lead, pair and pair.partner

    def asked(self, agent):
        """Every prompt an agent has been sent."""
        found = []
        for message in self.session.sent[agent.id]:
            if message.get("type") == "user":
                found.append(message["message"]["content"][0]["text"])
            elif message.get("method") == "turn/start":
                found.append(message["params"]["input"][0]["text"])
        return found

    def reply(self, agent, text):
        self.session.on_engine("delta", text, agent)
        self.session.on_engine("done", None, agent)

    def plan(self, lead, partner, verdict="VERDICT: AGREE"):
        self.reply(lead, "My plan.")
        self.reply(partner, "My view.")
        self.reply(partner, f"Compared.\n{verdict}")


class Pairing(Base):
    def test_both_think_first_then_plan_build_and_review(self):
        lead, partner = self.start()
        self.assertEqual((lead.engine_key, partner.engine_key), ("claude", "codex"))
        self.assertIn("Do not edit or create any file yet", self.asked(lead)[0])
        self.assertIn("raise the value", self.asked(partner)[0])
        self.reply(lead, "Change app.py.")
        self.assertEqual(len(self.asked(partner)), 1)  # Its own view comes first.
        self.reply(partner, "Change app.py, and watch the tests.")
        self.assertIn("Change app.py.", self.asked(partner)[1])
        self.reply(partner, "Fine.\nVERDICT: AGREE")
        self.assertIn("Now do the task", self.asked(lead)[1])
        (self.project / "app.py").write_text("value = 2\n")
        self.reply(lead, "Raised it.")
        self.assertIn("+value = 2", self.asked(partner)[2])
        self.session.finish_speaking()
        self.reply(partner, "Good.\nVERDICT: AGREE")
        self.assertEqual(self.session.fleet.workers(), [lead])
        self.assertNotIn(partner, list(self.session.fleet))
        self.assertFalse(self.session.pairs.active)
        self.assertEqual(lead.report, "Raised it.")
        self.assertEqual("Raised it.", self.session.spoken()[-1])
        self.assertEqual(self.session.memory.read("durations.json", [])[0]["kind"], "pair")

    def test_you_are_never_told_who_does_what(self):
        lead, partner = self.start()
        self.session.finish_speaking()
        self.plan(lead, partner)
        (self.project / "app.py").write_text("value = 2\n")
        self.session.finish_speaking()
        self.reply(lead, "Raised it.")
        self.session.finish_speaking()
        self.reply(partner, "VERDICT: CHANGE")
        self.session.finish_speaking()
        said = " ".join(self.session.spoken()).lower()
        for word in ("partner", "second engineer", "codex", "colleague", "verdict"):
            self.assertNotIn(word, said)
        for stage in ("building it now", "second look", "fixing it now"):
            self.assertIn(stage, said)

    def test_objections_get_one_revision_then_the_lead_builds_and_fixes(self):
        lead, partner = self.start()
        self.plan(lead, partner, "app.py:1 is used elsewhere.\nVERDICT: CHANGE")
        self.assertIn("app.py:1 is used elsewhere.", self.asked(lead)[1])
        self.reply(lead, "Revised plan.")
        self.reply(partner, "Still.\nVERDICT: CHANGE")
        self.assertIn("still objects", self.asked(lead)[2])
        (self.project / "new.py").write_text("x = 1\n")
        self.reply(lead, "Done.")
        self.assertIn("new.py", self.asked(partner)[-1])
        self.reply(partner, "new.py:1 is wrong.\nVERDICT: CHANGE")
        self.assertIn("new.py:1 is wrong.", self.asked(lead)[-1])
        self.reply(lead, "Fixed it.")
        self.assertFalse(self.session.pairs.active)
        self.assertEqual(lead.report, "Fixed it.")

    def test_earlier_uncommitted_work_is_not_reviewed_and_no_change_needs_no_review(self):
        (self.project / "app.py").write_text("value = 5\n")
        lead, partner = self.start()
        self.plan(lead, partner)
        self.reply(lead, "Nothing needed changing.")
        self.assertFalse(self.session.pairs.active)
        self.assertEqual(len(self.asked(partner)), 2)

    def test_what_you_say_midway_reaches_the_lead_with_its_next_step(self):
        lead, partner = self.start()
        self.reply(lead, "My plan.")
        self.session.input("Atlas, also update the readme")
        self.assertEqual(len(self.asked(lead)), 1)
        self.reply(partner, "My view.")
        self.reply(partner, "VERDICT: AGREE")
        self.assertIn("also update the readme", self.asked(lead)[1])
        (self.project / "app.py").write_text("value = 2\n")
        self.reply(lead, "Raised it and updated the readme.")
        self.assertIn("also update the readme", self.asked(partner)[-1])  # The reviewer judges by it too.

    def test_the_exchange_between_them_stays_off_your_screen(self):
        lead, partner = self.start()
        self.session.conductor.focus(lead)
        self.plan(lead, partner, "VERDICT: CHANGE")
        shown = [text for role, text in lead.notes if role == "You"]
        self.assertEqual(shown, ["raise the value"])
        jarvis = " ".join(text for _, text in self.session.fleet.primary.notes).lower()
        self.assertNotIn("second engineer", jarvis)
        self.assertNotIn("do not edit", jarvis)

    def test_the_report_is_the_last_thing_the_lead_said_and_reads_as_one_persons_work(self):
        lead, partner = self.start()
        self.plan(lead, partner)
        self.assertIn("do not mention a reviewer", self.asked(lead)[-1])
        (self.project / "app.py").write_text("value = 2\n")
        self.session.on_engine("delta", "Running the tests.", lead)
        self.session.on_engine("segment", None, lead)
        self.reply(lead, "Raised the value; tests pass.")
        self.reply(partner, "VERDICT: AGREE")
        self.assertEqual(lead.report, "Raised the value; tests pass.")

    def test_a_report_is_not_relayed_into_paired_work(self):
        other = self.session.conductor.spawn(folder(self), "look around")
        self.reply(other, "Found it.")
        lead, _ = self.start()
        with self.assertRaises(Exception):
            self.session.conductor.relay(other.name, lead.name)

    def test_a_partner_that_fails_is_left_out(self):
        lead, partner = self.start()
        self.session.on_engine("error", "not logged in", partner)
        self.session.on_engine("done", None, partner)
        self.assertNotIn(partner, list(self.session.fleet))
        self.assertNotIn("not logged in", " ".join(self.session.spoken()))
        self.reply(lead, "My plan.")
        self.assertIn("Now do the task", self.asked(lead)[1])
        self.reply(lead, "Done.")
        self.assertFalse(self.session.pairs.active)

    def test_a_partner_that_takes_too_long_is_left_out(self):
        lead, partner = self.start()
        self.reply(lead, "My plan.")
        self.session.pairs.of(lead).partner_since -= PATIENCE + 1
        self.session.update()
        self.assertNotIn(partner, list(self.session.fleet))
        self.assertIn("Now do the task", self.asked(lead)[1])

    def test_without_the_other_cli_the_lead_works_alone(self):
        self.session.has_engine = lambda key: False
        lead, partner = self.start()
        self.assertIsNone(partner)
        self.assertIn("raise the value", self.asked(lead)[0])
        self.assertNotIn("second engineer", self.asked(lead)[0])

    def test_stopping_the_work_stops_both(self):
        for stop in (self.session.conductor.interrupt, self.session.conductor.stop):
            lead, partner = self.start()
            stop(lead)
            self.assertNotIn(partner, list(self.session.fleet))
            self.assertFalse(self.session.pairs.active)
            if lead in list(self.session.fleet):
                self.session.conductor.stop(lead)

    def test_the_partner_is_hidden_and_counts_as_no_extra_worker(self):
        lead, partner = self.start()
        self.assertNotIn(partner, self.session.fleet.visible())
        self.assertNotIn("partner", self.session.conductor.status())
        for _ in range(4):
            self.assertIsNot(self.session.fleet.cycle(), partner)
        self.assertEqual(self.session.conductor.state(lead), "working")

    def test_it_can_be_switched_off_or_left_to_the_task(self):
        self.assertFalse(self.session.conductor.pairing(None))
        self.session.config.write("config.json", {"collaboration": "always"})
        self.assertTrue(self.session.conductor.pairing(None))
        self.assertFalse(self.session.conductor.pairing(False))
        self.session.config.write("config.json", {"collaboration": "off"})
        self.assertFalse(self.session.conductor.pairing(True))


class Trust(Base):
    def screen(self):
        return "\n".join(text for _, text in self.session.fleet.primary.notes)

    def built(self, change, **options):
        lead, partner = self.start(**options)
        self.plan(lead, partner)
        change()
        self.reply(lead, "Done it.")
        return lead, partner

    def test_edits_and_deletions_of_untracked_files_are_reviewed(self):
        (self.project / "notes.txt").write_text("before\n")
        (self.project / "old.txt").write_text("old\n")

        def change():
            (self.project / "notes.txt").write_text("after\n")
            (self.project / "old.txt").unlink()

        lead, partner = self.built(change)
        review = self.asked(partner)[-1]
        self.assertIn("+after", review)
        self.assertIn("-old", review)

    def test_a_diff_too_long_to_show_still_names_every_file(self):
        def change():
            (self.project / "big.txt").write_text("line\n" * 20_000)
            (self.project / "zz_last.py").write_text("x = 1\n")

        lead, partner = self.built(change)
        self.assertIn("A zz_last.py", self.asked(partner)[-1])
        self.reply(partner, "Fine.\nVERDICT: AGREE")
        self.assertIn("from a diff too long to show whole", self.screen())

    def test_the_screen_says_what_was_reviewed(self):
        lead, partner = self.built(lambda: (self.project / "app.py").write_text("value = 2\n"))
        self.reply(partner, "Fine.\nVERDICT: AGREE")
        self.assertIn("Reviewed by Codex: 1 file.", self.screen())

    def test_a_reviewer_that_does_not_answer_is_said_on_screen_and_aloud(self):
        lead, partner = self.built(lambda: (self.project / "app.py").write_text("value = 2\n"))
        self.session.finish_speaking()
        self.session.pairs.of(lead).partner_since -= PATIENCE + 1
        self.session.pairs.update()
        self.assertIn("Not reviewed: Codex did not answer.", self.screen())
        self.assertIn("second check", " ".join(self.session.spoken()))

    def test_review_only_work_brings_the_second_model_in_at_the_end(self):
        lead = self.session.conductor.spawn(self.project, "raise the value", pair="review")
        self.assertEqual([item.role for item in self.session.fleet if item.role == "partner"], [])
        self.assertIn("Do the task.", self.asked(lead)[0])
        (self.project / "app.py").write_text("value = 2\n")
        self.reply(lead, "Raised it.")
        partner = self.session.pairs.of(lead).partner
        review = self.asked(partner)[0]
        self.assertIn("raise the value", review)
        self.assertIn("+value = 2", review)
        self.reply(partner, "Good.\nVERDICT: AGREE")
        self.assertIn("Reviewed by Codex: 1 file.", self.screen())
        self.assertFalse(self.session.pairs.active)

    def test_review_only_work_that_changes_nothing_starts_no_second_model(self):
        lead = self.session.conductor.spawn(self.project, "look", pair="review")
        self.reply(lead, "Nothing to change.")
        self.assertNotIn("partner", [item.role for item in self.session.launched])
        self.assertIn("Not reviewed: nothing changed.", self.screen())

    def test_a_serious_point_gets_the_fix_read_again(self):
        lead, partner = self.built(lambda: (self.project / "app.py").write_text("value = 2\n"))
        self.reply(partner, "It deletes data.\nSERIOUS: YES\nVERDICT: CHANGE")
        (self.project / "app.py").write_text("value = 3\n")
        self.reply(lead, "Fixed.")
        recheck = self.asked(partner)[-1]
        self.assertIn("+value = 3", recheck)
        self.assertNotIn("-value = 1", recheck)  # Only the fix, not the whole change again.
        self.reply(partner, "Still wrong.\nVERDICT: CHANGE")
        self.assertIn("still has concerns", self.screen())
        self.assertFalse(self.session.pairs.active)

    def test_an_ordinary_point_is_fixed_without_another_round(self):
        lead, partner = self.built(lambda: (self.project / "app.py").write_text("value = 2\n"))
        self.reply(partner, "A name is unclear.\nVERDICT: CHANGE")
        self.reply(lead, "Renamed.")
        self.assertFalse(self.session.pairs.active)


class ReadOnly(Base):
    def test_a_codex_partner_cannot_write_or_ask_to(self):
        _, partner = self.start()
        params = partner.engine.thread_request()[1]
        self.assertEqual((params["sandbox"], params["approvalPolicy"]), ("read-only", "never"))
        partner.engine.receive({"id": 7, "method": "item/commandExecution/requestApproval",
                                "params": {"command": "rm -rf build"}})
        self.assertFalse(self.session.requests)
        self.assertEqual(self.session.sent[partner.id][-1], {"id": 7, "result": {"decision": "decline"}})

    def test_a_claude_partner_has_only_reading_tools(self):
        lead, partner = self.start(engine="codex")
        self.assertEqual((lead.engine_key, partner.engine_key), ("codex", "claude"))
        argv = partner.engine.arguments()
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Grep,Glob")
        self.assertEqual(argv[argv.index("--permission-prompts") + 1], "none")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
        self.assertIn("--strict-mcp-config", argv)

    def test_every_connected_tool_of_codex_is_switched_off(self):
        listed = [{"name": "aws-mcp", "enabled": True}, {"name": "old", "enabled": False}]
        with mock.patch.object(engines.subprocess, "run", return_value=mock.Mock(stdout=json.dumps(listed))):
            flags = engines.without_tools(".", None)
        self.assertIn("mcp_servers.aws-mcp.enabled=false", flags)
        self.assertNotIn("mcp_servers.old.enabled=false", flags)
        self.assertIn("features.plugins=false", flags)
        with mock.patch.object(engines.subprocess, "run", side_effect=subprocess.TimeoutExpired("codex", 1)):
            self.assertRaises(OSError, engines.without_tools, ".", None)


class Verdicts(unittest.TestCase):
    def test_only_a_clear_agreement_agrees(self):
        self.assertTrue(agrees("Looks right.\n**VERDICT: AGREE**"))
        self.assertFalse(agrees("I agree with most of it."))
        self.assertFalse(agrees("VERDICT: AGREE was my first thought.\nVERDICT: CHANGE"))


if __name__ == "__main__":
    unittest.main()
