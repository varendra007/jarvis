import subprocess
import unittest
from pathlib import Path

from jarvis.memory import Memory
from jarvis.workspaces import GitError, Workspaces, create_worktree, git, has_commit

from support import FakeSession, arguments, folder


def repository(test):
    root = folder(test)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "jarvis@example.invalid")
    git(root, "config", "user.name", "Jarvis Test")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "core.hooksPath", "/dev/null")
    (root / "app.py").write_text("print('one')\n")
    git(root, "add", "app.py")
    git(root, "commit", "-q", "-m", "start")
    return root


class Worktrees(unittest.TestCase):
    def setUp(self):
        self.root = repository(self)
        self.home = folder(self)
        self.copy = create_worktree(self.root, "Atlas", self.home)

    def test_merge_commits_the_copy_and_brings_it_back(self):
        Path(self.copy.path, "new.py").write_text("NEW = 1\n")
        self.assertIn("new.py", self.copy.summary())
        self.assertEqual(self.copy.merge("add new"), "main")
        self.assertTrue((self.root / "new.py").is_file())
        self.copy.remove()
        self.assertFalse(Path(self.copy.path).exists())
        self.assertNotIn("jarvis/", git(self.root, "branch"))

    def test_merge_refuses_a_dirty_target(self):
        Path(self.copy.path, "new.py").write_text("NEW = 1\n")
        (self.root / "app.py").write_text("print('mine')\n")
        with self.assertRaisesRegex(GitError, "uncommitted"):
            self.copy.merge("add new")
        self.assertEqual((self.root / "app.py").read_text(), "print('mine')\n")

    def test_a_conflict_is_undone(self):
        Path(self.copy.path, "app.py").write_text("print('theirs')\n")
        (self.root / "app.py").write_text("print('mine')\n")
        git(self.root, "commit", "-q", "-am", "mine")
        with self.assertRaisesRegex(GitError, "undone"):
            self.copy.merge("theirs")
        self.assertEqual((self.root / "app.py").read_text(), "print('mine')\n")
        self.assertEqual(git(self.root, "status", "--porcelain"), "")

    def test_removing_without_force_keeps_unmerged_work(self):
        Path(self.copy.path, "new.py").write_text("NEW = 1\n")
        with self.assertRaises(GitError):
            self.copy.remove()
        self.assertTrue(Path(self.copy.path, "new.py").is_file())


class ParallelAgents(unittest.TestCase):
    def setUp(self):
        self.root = repository(self)
        self.home = folder(self)
        self.session = FakeSession(arguments(cwd=folder(self), home=self.home))
        self.conductor = self.session.conductor
        self.atlas = self.conductor.spawn(self.root)
        self.nova = self.conductor.spawn(self.root)

    def complete(self, agent, reply="Done."):
        self.session.on_engine("delta", reply, agent)
        self.session.on_engine("done", None, agent)

    def test_the_second_writer_gets_its_own_copy(self):
        self.assertEqual(self.atlas.cwd, self.root)
        self.assertIsNone(self.atlas.worktree)
        self.assertNotEqual(self.nova.cwd, self.root)
        self.assertTrue(has_commit(self.nova.cwd))
        self.assertEqual(self.nova.engine.cwd, str(self.nova.cwd))

    def test_merge_needs_approval_then_closes_the_agent(self):
        Path(self.nova.cwd, "new.py").write_text("NEW = 1\n")
        self.session.input("/merge Nova")
        self.assertFalse((self.root / "new.py").exists())
        self.assertEqual(self.session.requests[0].owner, 0)
        self.complete(self.atlas)  # Another turn ending must not cancel Jarvis's own question.
        self.assertEqual(len(self.session.requests), 1)
        self.session.decide(True, written=True)
        self.assertTrue((self.root / "new.py").is_file())
        self.assertNotIn(self.nova, list(self.session.fleet))

    def test_declining_keeps_the_copy(self):
        Path(self.nova.cwd, "new.py").write_text("NEW = 1\n")
        self.session.input("/discard Nova")
        self.session.decide(False)
        self.assertTrue(Path(self.nova.cwd, "new.py").is_file())

    def test_stopping_an_agent_keeps_work_and_it_can_still_be_merged(self):
        Path(self.nova.cwd, "new.py").write_text("NEW = 1\n")
        self.conductor.stop(self.nova)
        later = self.conductor.spawn(folder(self))
        self.assertNotEqual(later.name, "Nova")
        self.session.input("/merge Nova")
        self.session.decide(True, written=True)
        self.assertTrue((self.root / "new.py").is_file())

    def test_stopping_an_agent_that_changed_nothing_removes_its_copy(self):
        path = self.nova.cwd
        self.conductor.stop(self.nova)
        self.assertFalse(path.exists())

    def test_fork_copies_the_conversation_and_resume_reopens_it(self):
        self.atlas.session_id = "session-1"
        self.conductor.remember(self.atlas)
        fork = self.conductor.fork("Atlas")
        self.assertEqual((fork.options.resume, fork.options.fork), ("session-1", True))
        self.assertNotIn(fork.cwd, {self.atlas.cwd, self.nova.cwd})
        self.conductor.stop(self.atlas)
        again = self.conductor.resume("Atlas")
        self.assertEqual((again.name, again.options.resume, again.options.fork), ("Atlas", "session-1", False))
        self.assertEqual(again.cwd, self.root)

    def test_records_survive_a_restart(self):
        self.atlas.session_id = "session-1"
        self.conductor.remember(self.atlas)
        saved = Memory(self.home / "modes" / "home")
        self.assertEqual(saved.find_session("atlas")["session"], "session-1")


class Names(unittest.TestCase):
    def test_spoken_names_match_and_unknown_folders_are_rejected(self):
        workspaces = Workspaces(Memory())
        root = folder(self)
        workspaces.add("cloud-base", root)
        self.assertEqual(workspaces.find("Cloud Base"), ("cloud-base", root))
        with self.assertRaises(ValueError):
            workspaces.add("nowhere", root / "missing")


if __name__ == "__main__":
    unittest.main()
