import subprocess
import unittest
from unittest.mock import MagicMock, patch

from jarvis import snapshots, worklog
from jarvis.interface import Terminal
from tests.support import FakeSession, arguments, folder
from tests.test_undo import project, run

REPORT = """Fixed the value.

Changed: app.py
Checked: unit tests: 12 passed
Open: nothing"""


class Base(unittest.TestCase):
    def setUp(self):
        self.where = project(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=self.where, home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.in_background = lambda work: work()
        self.log = self.session.worklog

    def look(self):
        self.log.due = 0
        self.session.update()  # Looks.
        self.session.update()  # Takes in what was seen.

    def begin(self, task="change it"):
        return self.session.conductor.spawn(self.where, task, pair=False)

    def end(self, agent, text=REPORT):
        self.session.on_engine("delta", text, agent)
        self.session.on_engine("done", None, agent)
        self.session.update()

    def summaries(self, agent=None):
        return [text for role, text in (agent or self.session.fleet.primary).notes if role == "Summary"]


class Looking(Base):
    def test_a_place_says_its_branch_and_what_is_uncommitted(self):
        run(self.where, "checkout", "-qb", "topic")
        self.assertEqual(worklog.place(self.where).line(), "⎇ topic · 1 uncommitted")
        self.assertIsNone(worklog.place(folder(self)))
        run(self.where, "checkout", "-q", "--detach")
        self.assertIn("no branch, at ", worklog.place(self.where).line())

    def test_a_repository_without_commits_can_be_looked_at(self):
        empty = folder(self)
        run(empty, "init", "-q", "-b", "main")
        self.assertEqual(worklog.place(empty).line(), "⎇ main · clean")
        self.assertEqual(worklog.commits(empty, "", 0), [])

    def test_live_and_final_looks_agree_and_leave_out_what_was_there_before(self):
        before = snapshots.take(self.where)
        self.assertEqual(worklog.changes(self.where, before), [])
        (self.where / "app.py").write_text("value = 2\nmore = 3\n")
        (self.where / "new file.txt").write_text("a\nb\n")
        (self.where / "picture").write_bytes(b"\0\1")
        (self.where / "key.secret").write_text("hush\n")
        key = lambda change: change.path
        live = sorted(worklog.changes(self.where, before), key=key)
        self.assertEqual([(c.status, c.path, c.counts()) for c in live],
                         [("M", "app.py", "+2 −1"), ("A", "new file.txt", "+2 −0"), ("A", "picture", "")])
        self.assertEqual(sorted(worklog.changes(self.where, before, snapshots.take(self.where)), key=key), live)
        (self.where / "notes.txt").unlink()
        self.assertIn(("D", "notes.txt"), [(c.status, c.path) for c in worklog.changes(self.where, before)])

    def test_a_long_path_keeps_its_end(self):
        self.assertEqual(worklog.short("jarvis/app.py"), "jarvis/app.py")
        self.assertEqual(worklog.short("a/very/long/way/down/to/the/last/module/retry.py"),
                         "…/way/down/to/the/last/module/retry.py")

    def test_looking_writes_nothing_to_the_repository(self):
        before = snapshots.take(self.where)
        (self.where / "app.py").write_text("value = 2\n")
        objects = run(self.where, "count-objects")
        worklog.changes(self.where, before)
        worklog.place(self.where)
        self.assertEqual(run(self.where, "count-objects"), objects)

    def test_older_commits_from_another_branch_are_not_counted(self):
        run(self.where, "checkout", "-qb", "topic")
        with patch.dict("os.environ", {"GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z"}):
            run(self.where, "commit", "-q", "--allow-empty", "-m", "old")
        run(self.where, "checkout", "-q", "-")
        agent = self.begin()
        run(self.where, "checkout", "-q", "topic")
        run(self.where, "commit", "-q", "--allow-empty", "-m", "fresh")
        self.look()
        self.assertEqual([subject for _, subject in self.log.live[agent.id].sight.commits], ["fresh"])


class Working(Base):
    def test_changes_and_commits_show_while_the_work_goes_on(self):
        agent = self.begin()
        (self.where / "app.py").write_text("value = 2\n")
        run(self.where, "commit", "-qam", "Set the value")
        self.look()
        text = "\n".join(row[0] for row in self.log.card(self.log.shown(), 12))
        for part in ("⎇ ", "change it", "Working through it", "Set the value", "1 file changed  +1 −1", "M app.py"):
            self.assertIn(part, text)
        self.assertIn("1 changed file and 1 commit", self.session.progress.report())
        self.assertEqual(self.log.brief(agent), "1 file")

    def test_the_card_keeps_to_its_height(self):
        self.begin()
        for number in range(30):
            (self.where / f"{number}.txt").write_text("x\n")
        self.look()
        rows = self.log.card(self.log.shown(), 8)
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[-1][0], "… 27 more")

    def test_only_one_look_at_a_time(self):
        waiting = []
        self.session.in_background = waiting.append
        self.begin()
        for _ in range(3):
            self.log.due = 0
            self.log.update()
        self.assertEqual(len(waiting), 1)

    def test_a_look_that_comes_back_late_does_not_undo_the_summary(self):
        waiting = []
        self.session.in_background = waiting.append
        agent = self.begin()
        self.log.update()
        self.session.in_background = lambda work: work()
        (self.where / "app.py").write_text("value = 2\n")
        self.end(agent)
        waiting[0]()
        (self.where / "app.py").write_text("value = 3\n")
        self.session.update()
        self.assertEqual(len(self.log.past[agent.id].sight.files), 1)


class Summing(Base):
    def test_finished_work_is_summed_up(self):
        agent = self.begin()
        (self.where / "app.py").write_text("value = 2\n")
        self.end(agent)
        summary, = self.summaries()
        branch = run(self.where, "branch", "--show-current").strip()
        self.assertTrue(summary.startswith("Fixed the value."), summary)
        for part in (f"In {self.where.name}, on {branch}: 1 file changed (+1 −1).", "It took about a minute.", "· app.py +1 −1",
                     "Checked: unit tests: 12 passed", "Nothing is committed yet."):
            self.assertIn(part, summary)
        self.assertNotIn("Still open", summary)
        self.assertEqual(summary.count("Checked:"), 1)
        self.assertNotIn("Fixed the value.", self.summaries(agent)[0])  # Its reply is just above.
        self.assertIn("✓ Done in about a minute", [row[0] for row in self.log.card(self.log.shown(), 12)])

    def test_an_answer_that_changed_nothing_has_no_summary(self):
        self.end(self.begin("what is this?"), "It is an app.")
        self.assertEqual(self.summaries(), [])

    def test_interrupted_work_says_what_is_left_behind(self):
        agent = self.begin()
        (self.where / "app.py").write_text("value = 2\n")
        self.session.conductor.interrupt(agent)
        self.session.on_engine("done", None, agent)
        self.session.update()
        self.assertIn(f"Stopped part way. So far, in {self.where.name}, on ", self.summaries()[0])
        self.assertEqual(self.log.live, {})

    def test_work_whose_engine_went_away_is_closed(self):
        agent = self.begin()
        self.session.on_process(agent, "exit", 1)
        self.session.update()
        self.assertEqual(self.log.live, {})
        self.assertEqual(self.log.past[agent.id].outcome, "stopped")

    def test_a_separate_copy_names_the_branch_it_goes_back_to(self):
        self.begin()
        nova = self.begin("other work")
        (nova.cwd / "app.py").write_text("value = 5\n")
        self.end(nova)
        branch = run(self.where, "branch", "--show-current").strip()
        summary, = self.summaries()
        self.assertIn(f"on a separate copy of {branch}: 1 file", summary)
        self.assertIn(f"Say “merge {nova.label}” to bring it into {branch}.", summary)

    def test_outside_git_only_the_report_is_told(self):
        agent = self.session.conductor.spawn(folder(self), "change it", pair=False)
        self.end(agent)
        self.assertIn("Checked: unit tests", self.summaries()[0])
        self.assertNotIn("changed (", self.summaries()[0])

    def test_two_models_on_a_job_give_one_summary(self):
        lead = self.session.conductor.spawn(self.where, "change it", pair="review")
        (self.where / "app.py").write_text("value = 2\n")
        pair = self.session.pairs.of(lead)
        pair.report, pair.summary = REPORT, "Fixed it."
        lead.busy = False
        self.session.pairs.conclude(pair)
        self.session.update()
        self.session.update()
        self.assertEqual(len(self.summaries()), 1)
        self.assertTrue(self.summaries()[0].startswith("In "))


class Screen(Base):
    def draw(self, height, width):
        grid = [[" "] * width for _ in range(height)]
        self.session.args.reduced_motion = True
        window = MagicMock()
        window.getmaxyx.return_value = (height, width)

        def addstr(y, x, text, *_):
            for offset, char in enumerate(text):
                grid[y][x + offset] = char

        window.addstr.side_effect = addstr
        with patch.object(Terminal, "palette"), patch("curses.curs_set"):
            terminal = Terminal(window, self.session)
        terminal.colors = {}
        terminal.draw()
        self.look()
        terminal.draw()
        return "\n".join("".join(row).rstrip() for row in grid)

    def test_the_branch_and_the_card_are_drawn_when_there_is_room(self):
        agent = self.begin()
        (self.where / "app.py").write_text("value = 2\n")
        branch = run(self.where, "branch", "--show-current").strip()
        wide = self.draw(40, 130)
        name = agent.workspace
        self.assertIn(f"Atlas → {name} ⎇ {branch}", wide.splitlines()[2])
        self.assertIn(f"{name} ⎇ {branch}", wide.splitlines()[3])
        self.assertIn(f"Work · Atlas on {name}", wide)
        self.assertIn("M app.py", wide)
        self.assertIn(f"on {branch}, is working", self.session.conductor.status())
        self.session.conductor.focus(agent)
        self.assertIn("2 uncommitted", self.draw(40, 130).splitlines()[2])
        for size in ((18, 48), (24, 80), (20, 100)):
            self.assertIn("⎇ ", self.draw(*size).splitlines()[2])

    def test_nothing_is_added_before_any_work(self):
        screen = self.draw(40, 130)
        self.assertNotIn("Work · ", screen)
        # Jarvis was started in a repository, but nobody is working on it.
        self.assertIn("no project open", screen.splitlines()[2])
        self.assertNotIn("⎇", screen)

    def test_each_agent_shows_its_own_project(self):
        other = folder(self)
        run(other, "init", "-q", "-b", "shipping")
        self.begin()
        self.session.conductor.spawn(other, "pack it", pair=False)
        self.session.conductor.spawn(folder(self), "plain", pair=False)
        rows = self.draw(40, 150).splitlines()[3:6]
        self.assertIn(f"{other.name} ⎇ shipping", rows[1])
        self.assertIn("(no git)", rows[2])


if __name__ == "__main__":
    unittest.main()
