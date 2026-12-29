import json
import os
import unittest
from unittest import mock

from jarvis import brain, consent, guard, progress, writing
from jarvis.engines import Claude, Options, plain_changes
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


class Emptying(unittest.TestCase):
    """Editing is ordinary work, but leaving nothing of a file is not."""

    def setUp(self):
        self.work = str(folder(self))
        self.path = os.path.join(self.work, "a.py")
        with open(self.path, "w") as file:
            file.write("x = 1\n\ny = 2\n")

    def judged(self, tool, **call):
        call = {"file_path": self.path, **call}
        return guard.destroys(tool, call, self.work), consent.destructive(f"Use {tool}", json.dumps(call), self.work)

    def test_a_claude_edit_that_empties_a_file_needs_writing(self):
        self.assertEqual(self.judged("Edit", old_string="x = 1\n\ny = 2\n", new_string=""), (True, True))
        self.assertEqual(self.judged("Edit", old_string="x = 1\n\ny = 2", new_string=""), (True, True))
        self.assertEqual(self.judged("MultiEdit", edits=[{"old_string": "x = 1", "new_string": ""},
                                                        {"old_string": "y = 2", "new_string": " "}]), (True, True))

    def test_an_ordinary_claude_edit_does_not(self):
        for old, new in (("x = 1", ""), ("x = 1", "z = 3"), ("x = 1\n\ny = 2\n", "pass\n")):
            self.assertEqual(self.judged("Edit", old_string=old, new_string=new), (False, False), (old, new))

    def test_codex_is_asked_about_a_change_that_leaves_only_blank_lines(self):
        def plain(diff):
            return plain_changes([{"path": "a.py", "kind": {"type": "update"}, "diff": diff}], self.work)

        self.assertFalse(plain("@@ -1,3 +1 @@\n-x = 1\n-\n-y = 2\n+\n"))
        self.assertFalse(plain("@@ -1 +1 @@\n-x = 1\n+\n@@ -3 +3 @@\n-y = 2\n+\n"))
        self.assertTrue(plain("@@ -1 +1 @@\n-x = 1\n+\n"))
        self.assertTrue(plain("@@ -1,3 +1 @@\n-x = 1\n-\n-y = 2\n+pass\n"))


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
