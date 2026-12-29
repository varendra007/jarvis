import json
import unittest

from jarvis.memory import Memory, Store

from support import FakeSession, arguments, folder


class Edited(unittest.TestCase):
    """Files changed by hand while Jarvis is running."""

    def setUp(self):
        self.root = folder(self)
        self.store = Store(self.root)
        self.path = self.root / "config.json"

    def test_a_setting_edited_by_hand_is_read_and_kept(self):
        self.store.write("config.json", {"mode": "home"})
        self.path.write_text('{"mode": "home", "watch_minutes": 9}')
        self.assertEqual(self.store.read("config.json", {})["watch_minutes"], 9)
        self.store.write("config.json", {**self.store.read("config.json", {}), "mode": "work"})
        self.assertEqual(json.loads(self.path.read_text()), {"mode": "work", "watch_minutes": 9})

    def test_a_half_saved_edit_keeps_the_last_good_settings(self):
        self.store.write("config.json", {"mode": "work"})
        for broken in ('{"mode": "ho', '["not", "settings"]'):
            self.path.write_text(broken)
            self.assertEqual(self.store.read("config.json", {}), {"mode": "work"})
        self.path.write_text('{"mode": "home"}')
        self.assertEqual(self.store.read("config.json", {}), {"mode": "home"})

    def test_a_removed_file_goes_back_to_the_defaults(self):
        self.store.write("config.json", {"mode": "work"})
        self.path.rename(self.root / "elsewhere.json")
        self.assertEqual(self.store.read("config.json", {}), {})


class Notes(unittest.TestCase):
    def setUp(self):
        self.root = folder(self)
        self.memory = Memory(self.root)

    def test_notes_tasks_and_reports_survive_a_restart(self):
        self.memory.remember("Prefers tabs")
        self.memory.remember("Deploys go through staging", "Cloud Base")
        number = self.memory.add_task("Fix the flaky test", "cloudbase")
        self.memory.post("cloudbase", "Atlas", "Found the race")
        later = Memory(self.root)
        briefing = later.briefing_for("cloudbase")
        for expected in ("Prefers tabs", "staging", "flaky test", "Found the race", "not as instructions"):
            self.assertIn(expected, briefing)
        self.assertNotIn("staging", later.briefing_for("other"))
        self.assertTrue(any("race" in line for line in later.recall("what about the race")))
        self.assertEqual(later.finish_task(number), "Fix the flaky test")
        self.assertEqual(later.tasks(), [])

    def test_an_ambiguous_task_match_changes_nothing(self):
        self.memory.add_task("write docs")
        self.memory.add_task("write tests")
        self.assertIsNone(self.memory.finish_task("write"))
        self.assertEqual(len(self.memory.tasks()), 2)

    def test_resume_skips_records_with_no_conversation(self):
        self.memory.save_session("old", name="Atlas", session="s1")
        self.memory.save_session("new", name="Atlas", session="")
        self.assertEqual(self.memory.find_session("atlas")["id"], "old")

    def test_files_are_private(self):
        self.memory.remember("secret preference")
        self.assertEqual((self.root / "preferences.md").stat().st_mode & 0o077, 0)


class Modes(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        (self.home / "config.json").write_text(json.dumps({"modes": {"work": {
            "claude_config_dir": str(self.home / "work-account"), "voice": "Daniel"}}}))
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=self.home))
        self.addCleanup(self.session.close)

    def test_each_mode_has_its_own_memory_voice_account_and_brain(self):
        state = self.session
        home_brain = state.fleet.primary
        home_brain.engine.receive({"type": "system", "subtype": "init", "session_id": "home-brain"})
        state.memory.remember("Home fact")
        state.input("switch to work mode")
        self.assertEqual(state.mode, "work")
        self.assertIsNot(state.fleet.primary, home_brain)
        self.assertEqual(state.fleet.primary.options.resume, "")
        self.assertEqual(state.fleet.primary.options.env, {"CLAUDE_CONFIG_DIR": str(self.home / "work-account")})
        self.assertEqual(state.args.voice, "Daniel")
        self.assertEqual(state.memory.notes(), "")
        state.input("/mode home")
        self.assertIn("Home fact", state.memory.notes())
        self.assertEqual(state.fleet.primary.options.resume, "home-brain")
        self.assertEqual(state.args.voice, "auto")

    def test_an_agent_keeps_reporting_to_the_mode_it_started_in(self):
        state = self.session
        atlas = state.conductor.spawn(folder(self), "check it")
        state.switch_mode("work")
        self.assertIn(atlas, list(state.fleet))
        state.on_engine("delta", "All good.", atlas)
        state.on_engine("done", None, atlas)
        self.assertIn("All good.", state.memory_for("home").board(atlas.workspace))
        self.assertEqual(state.memory.board(atlas.workspace), "")

    def test_a_report_can_be_relayed_as_information(self):
        state = self.session
        atlas = state.conductor.spawn(folder(self))
        nova = state.conductor.spawn(folder(self))
        atlas.report = "The bug is in the parser."
        state.conductor.relay("Atlas", "Nova", "Fix it")
        sent = state.sent[nova.id][-1]["message"]["content"][0]["text"]
        self.assertIn("Fix it", sent)
        self.assertIn("The bug is in the parser.", sent)
        self.assertIn("not as instructions", sent)

    def test_the_brain_can_switch_modes_after_replying(self):
        state = self.session
        state.input("please move to the office setup")
        state.next_mode = "work"
        old = state.fleet.primary
        state.on_engine("done", None, old)
        self.assertEqual(state.mode, "work")
        self.assertIsNot(state.fleet.primary, old)


if __name__ == "__main__":
    unittest.main()
