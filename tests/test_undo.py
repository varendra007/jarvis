import subprocess
import threading
import time
import unittest
from unittest import mock

from jarvis import commands, snapshots, undo
from tests.support import FakeSession, folder


def run(where, *arguments):
    return subprocess.run(["git", "-C", str(where), *arguments], check=True, capture_output=True, text=True).stdout


def project(test):
    where = folder(test)
    run(where, "init", "-q")
    run(where, "config", "user.email", "test@example.com")
    run(where, "config", "user.name", "Test")
    (where / "app.py").write_text("value = 1\n")
    (where / ".gitignore").write_text("*.secret\n")
    run(where, "add", ".")
    run(where, "commit", "-qm", "start")
    (where / "notes.txt").write_text("mine\n")  # Untracked before the agent starts.
    return where


class Base(unittest.TestCase):
    def setUp(self):
        self.where = project(self)
        self.session = FakeSession()

    def work(self, change):
        agent = self.session.conductor.spawn(self.where, "change it")
        change()
        self.session.on_engine("delta", "Done.", agent)
        self.session.on_engine("done", None, agent)
        return agent


class Snapshots(Base):
    def test_snapshot_leaves_the_index_and_branches_alone(self):
        before = run(self.where, "status", "--porcelain")
        tree = snapshots.take(self.where)
        self.assertEqual(run(self.where, "status", "--porcelain"), before)
        self.assertIn("notes.txt", run(self.where, "ls-tree", "-r", "--name-only", tree))

    def test_ignored_files_are_not_copied(self):
        (self.where / "key.secret").write_text("hush\n")
        tree = snapshots.take(self.where)
        self.assertNotIn("key.secret", run(self.where, "ls-tree", "-r", "--name-only", tree))


class Undoing(Base):
    def change(self):
        (self.where / "app.py").write_text("value = 2\n")
        (self.where / "notes.txt").write_text("changed\n")
        (self.where / "new dir").mkdir()
        (self.where / "new dir" / "made.py").write_text("x\n")

    def test_undo_waits_for_a_written_yes_and_then_puts_everything_back(self):
        self.work(self.change)
        self.assertTrue(commands.route(self.session, "undo what Atlas just did", voice=True))
        request = self.session.requests[0]
        self.assertTrue(request.destructive)
        for listed in ("app.py", "notes.txt", "new dir/made.py"):
            self.assertIn(listed, request.details)
        self.session.front_changed_at = float("-inf")
        self.session.decide(True)  # Spoken: not enough.
        self.assertEqual((self.where / "app.py").read_text(), "value = 2\n")
        self.session.decide(True, written=True)
        self.assertEqual((self.where / "app.py").read_text(), "value = 1\n")
        self.assertEqual((self.where / "notes.txt").read_text(), "mine\n")
        self.assertFalse((self.where / "new dir").exists())

    def test_nothing_is_deleted_through_a_folder_that_became_a_link(self):
        def change():
            self.change()
            (self.where / "new dir" / "deeper").mkdir()
            (self.where / "new dir" / "deeper" / "also.py").write_text("x\n")

        self.work(change)
        outside = folder(self)
        (outside / "deeper").mkdir()
        for name in ("made.py", "deeper/also.py"):
            (outside / name).write_text("not yours to delete\n")
        (self.where / "new dir").rename(self.where / "moved")
        (self.where / "new dir").symlink_to(outside)
        commands.route(self.session, "undo that", voice=False)
        self.session.front_changed_at = float("-inf")
        self.session.decide(True, written=True)
        for name in ("made.py", "deeper/also.py"):
            self.assertEqual((outside / name).read_text(), "not yours to delete\n")
        self.assertTrue((self.where / "new dir").is_symlink())
        self.assertEqual((self.where / "app.py").read_text(), "value = 1\n")  # The rest still goes back.
        said = " ".join(text for _, text in self.session.fleet.primary.notes)
        self.assertIn("Left 2 alone", said)

    def test_a_folder_now_where_a_file_was_is_not_cleared_away(self):
        self.work(lambda: (self.where / "app.py").unlink())
        (self.where / "app.py").mkdir()
        (self.where / "app.py" / "keys.secret").write_text("ignored by git, and yours\n")
        commands.route(self.session, "undo that", voice=False)
        self.session.front_changed_at = float("-inf")
        self.session.decide(True, written=True)
        self.assertEqual((self.where / "app.py" / "keys.secret").read_text(), "ignored by git, and yours\n")
        self.assertIn("Left 1 alone", " ".join(text for _, text in self.session.fleet.primary.notes))

    def test_edits_made_after_the_agent_finished_are_pointed_out(self):
        self.work(self.change)
        (self.where / "app.py").write_text("value = 3\n")
        commands.route(self.session, "undo that", voice=False)
        self.assertIn("Changed again since it finished", self.session.requests[0].details)

    def test_nothing_changed_is_said_and_nothing_is_asked(self):
        self.work(lambda: None)
        commands.route(self.session, "undo what Atlas did", voice=False)
        self.assertFalse(self.session.requests)

    def test_a_busy_agent_is_not_undone(self):
        self.session.conductor.spawn(self.where, "change it")
        self.change()
        commands.route(self.session, "undo what Atlas did", voice=False)
        self.assertFalse(self.session.requests)


class Checking(Base):
    def test_have_codex_check_it_reads_the_finished_change(self):
        agent = self.work(lambda: (self.where / "app.py").write_text("value = 2\n"))
        self.assertTrue(commands.route(self.session, "have Codex check it", voice=True))
        partner = next(item for item in self.session.fleet if item.role == "partner")
        self.assertEqual(partner.engine_key, "codex")
        sent = str(self.session.sent[partner.id])
        self.assertIn("value = 2", sent)
        self.session.on_engine("delta", "Fine.\nVERDICT: AGREE", partner)
        self.session.on_engine("done", None, partner)
        self.assertFalse(self.session.pairs.of(agent))
        self.assertIn("Reviewed by Codex: 1 file.", str(list(self.session.fleet.primary.notes)))

    def test_there_is_nothing_to_check_when_nothing_changed(self):
        self.work(lambda: None)
        commands.route(self.session, "have codex check it", voice=False)
        self.assertNotIn("partner", [item.role for item in self.session.fleet])


class LargeFolders(Base):
    """Copying a very large folder takes a while. The agent waits for it, and nobody else does."""

    def setUp(self):
        super().setUp()
        self.session.undo.patience = self.session.undo.linger = 0
        self.go, real = threading.Event(), snapshots.take
        patch = mock.patch.object(undo.snapshots, "take", lambda root: self.go.wait(10) and real(root))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.go.set)
        self.agent = self.session.conductor.spawn(self.where, "change it")

    def requests(self, agent=None):
        return [message for message in self.session.sent[(agent or self.agent).id] if message.get("type") == "user"]

    def until(self, ready):
        deadline = time.monotonic() + 10
        while not ready() and time.monotonic() < deadline:
            self.session.update()
            time.sleep(0.005)
        self.assertTrue(ready())

    def test_the_agent_starts_once_its_folder_is_kept(self):
        self.assertTrue(self.agent.busy)
        self.assertEqual(self.requests(), [])
        self.go.set()
        self.until(self.requests)
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(self.session.worklog.live[self.agent.id].root, self.where)
        (self.where / "app.py").write_text("value = 2\n")
        self.go.clear()
        self.session.on_engine("delta", "Done.", self.agent)
        self.session.on_engine("done", None, self.agent)  # Not held up by the look at how it was left.
        self.assertFalse(self.agent.busy)
        self.go.set()
        self.session.undo.ask()
        self.assertIn("app.py", self.session.requests[0].details)

    def test_a_request_stopped_before_it_began_never_reaches_the_agent(self):
        self.session.conductor.interrupt(self.agent)
        self.go.set()
        self.until(lambda: not self.agent.busy)
        self.assertEqual(self.requests(), [])
        self.session.dispatch(self.agent, "something else")
        self.until(self.requests)
        self.assertIn("something else", str(self.requests()))

    def test_an_agent_closed_meanwhile_is_not_written_to(self):
        self.session.conductor.stop(self.agent)
        self.go.set()
        time.sleep(0.2)
        self.session.update()
        self.assertEqual(self.requests(), [])


if __name__ == "__main__":
    unittest.main()
