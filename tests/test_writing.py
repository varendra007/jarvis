import os
import unittest
from unittest import mock

from jarvis import brain, progress, writing
from jarvis.engines import Claude, Options
from jarvis.session import Session
from support import FakeSession, arguments, folder


class Ordinary(unittest.TestCase):
    def setUp(self):
        self.base = str(folder(self))
        self.home = os.path.join(self.base, "home")
        self.work = os.path.join(self.home, "work")
        os.makedirs(self.work)
        for patch in (mock.patch.dict(os.environ, {"HOME": self.home}),
                      mock.patch.object(writing, "temporary", lambda: {os.path.join(self.base, "tmp")})):
            patch.start()
            self.addCleanup(patch.stop)

    def test_project_scratch_and_plain_home_files_are_ordinary(self):
        for path in ("work/a.py", "work/.github/ci.yml", "work/.env.example", "work/.claude/worktrees/x/a.py",
                     "notes/todo.md", "tmp/scratch"):
            path = os.path.join(self.base if path.startswith("tmp") else self.home, path)
            self.assertTrue(writing.ordinary(path, self.work), path)

    def test_secrets_settings_and_places_outside_are_not(self):
        for path in ("work/.env", "work/.git/config", "work/.claude/settings.json", "work/data.db", "work/key.pem",
                     ".zshrc", ".config/app/x", "Library/Preferences/x.plist", ".ssh/id_rsa"):
            self.assertFalse(writing.ordinary(os.path.join(self.home, path), self.work), path)
        for path in ("/etc/hosts", os.path.join(writing.JARVIS, "jarvis", "guard.py")):
            self.assertFalse(writing.ordinary(path, self.work), path)

    def test_a_home_folder_is_not_a_project(self):
        self.assertFalse(writing.ordinary(os.path.join(self.home, ".hidden"), self.home))


class CarryOn(unittest.TestCase):
    def instructions(self, role):
        session = FakeSession(arguments())
        self.addCleanup(session.close)
        agent = session.fleet.focused
        agent.role, agent.options = role, Options(instructions="Notes.")
        with mock.patch.object(Claude, "start"):
            Session.launch(session, agent)
            Session.launch(session, agent)
        return agent.options.instructions

    def test_agents_that_do_the_work_are_told_to_carry_on_once(self):
        for role in ("solo", "worker"):
            self.assertEqual(self.instructions(role), f"{brain.AGENT_RULES}\n\nNotes.")

    def test_jarvis_and_the_locked_down_ones_keep_their_own(self):
        for role in ("brain", "secretary", "research", "partner"):
            self.assertEqual(self.instructions(role), "Notes.")

    def test_an_unasked_write_is_told_as_making_changes(self):
        self.assertEqual(progress.activity("Writing without asking: Edit"), "making changes")


if __name__ == "__main__":
    unittest.main()
