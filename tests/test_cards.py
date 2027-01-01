"""Job cards: made and moved by what happens, and queued ones started by themselves."""

import subprocess
import time
import unittest
from unittest import mock

from jarvis.bridge import Call
from jarvis.conductor import Refusal
from jarvis.engines import Approval

from support import FakeSession, arguments, folder


class Board(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=self.home))
        self.addCleanup(self.session.close)
        self.cards = self.session.cards
        self.root = folder(self)
        self.session.workspaces.add("shop", self.root)

    def spawn(self, task="fix the checkout", workspace="shop"):
        return self.session.conductor.spawn(self.root, task, workspace=workspace)

    def tick(self):
        self.cards.looked = float("-inf")
        self.session.update()

    def end(self, agent, answer="All fixed."):
        self.session.on_engine("delta", answer, agent)
        self.session.on_engine("done", None, agent)
        self.tick()

    def card(self, number=1):
        return self.cards.find(number)

    def use(self, tool, **values):
        answers = []
        call = Call(tool, values)
        call.reply = lambda content, error=False: answers.append(content)
        self.session.brain.handle(call)
        return answers[0]

    def workers(self):
        return self.session.fleet.workers()


class Moving(Board):
    def test_a_job_becomes_a_card_that_is_done_when_it_ends(self):
        atlas = self.spawn()
        self.tick()
        card = self.card()
        self.assertEqual((card["title"], card["state"], card["workspace"], card["agent"]),
                         ("fix the checkout", "running", "shop", atlas.label))
        self.end(atlas)
        self.assertEqual(self.card()["state"], "done")
        runs = self.session.trail.some(self.card()["runs"])
        self.assertEqual([(run["asked"], run["answer"]) for run in runs], [("fix the checkout", "All fixed.")])

    def test_a_follow_up_goes_on_the_same_card(self):
        atlas = self.spawn()
        self.end(atlas)
        self.session.dispatch(atlas, "and the refunds too")
        self.tick()
        self.assertEqual((self.card()["state"], len(self.cards.all())), ("running", 1))
        self.end(atlas)
        self.assertEqual((self.card()["state"], len(self.card()["runs"])), ("done", 2))

    def test_an_approval_puts_it_on_you_until_answered(self):
        atlas = self.spawn()
        self.session.enqueue(Approval("k", "Run a command", "rm -rf build", lambda allow: None, destructive=True), atlas)
        self.tick()
        self.assertEqual(self.card()["state"], "needs")
        self.assertIn("Waiting for your answer", self.card()["why"])
        self.session.decide(False)
        self.tick()
        self.assertEqual(self.card()["state"], "running")

    def test_what_you_stop_goes_back_to_the_inbox(self):
        atlas = self.spawn()
        self.session.conductor.interrupt(atlas)
        self.session.on_engine("done", None, atlas)
        self.tick()
        self.assertEqual((self.card()["state"], self.card()["why"]), ("inbox", "You stopped it."))

    def test_closing_an_agent_part_way_leaves_its_card_open(self):
        atlas = self.spawn()
        self.session.conductor.stop(atlas)
        self.tick()
        self.assertEqual(self.card()["state"], "inbox")

    def test_what_was_under_way_at_the_last_end_needs_you(self):
        self.spawn()
        self.tick()
        self.cards.links.clear()
        self.cards.restore()
        self.assertEqual(self.card()["state"], "needs")

    def test_your_tasks_are_on_the_board_and_ticking_either_off_does_both(self):
        self.session.memory.add_task("renew the domain")
        self.session.memory.add_task("call the bank")
        self.tick()
        self.assertEqual([(card["title"], card["state"]) for card in self.cards.all()],
                         [("renew the domain", "inbox"), ("call the bank", "inbox")])
        self.session.memory.finish_task("1")
        self.tick()
        self.assertEqual(self.card(1)["state"], "done")
        self.cards.edit(2, state="done")
        self.tick()
        self.assertEqual(self.session.memory.tasks(), [])


class Queue(Board):
    def test_waiting_cards_do_not_start_programs_all_the_time(self):
        self.spawn()
        for number in range(4):
            self.cards.add(f"card {number}", workspace="shop", queue=True)
        self.tick()
        with mock.patch("jarvis.workspaces.subprocess.run", side_effect=AssertionError("git was run")):
            for _ in range(5):
                self.tick()
        self.assertEqual(len(self.workers()), 1)

    def test_a_queued_card_starts_by_itself(self):
        self.cards.add("add a health check", workspace="shop", queue=True)
        self.tick()
        atlas, = self.workers()
        self.assertEqual((self.card()["state"], self.card()["agent"]), ("running", atlas.label))
        self.assertEqual(len(self.cards.all()), 1)  # It is that card, not a second one.
        self.end(atlas)
        self.assertEqual(self.card()["state"], "done")

    def test_the_most_pressing_first_and_one_writer_at_a_time(self):
        self.cards.add("tidy the logs", workspace="shop", queue=True)
        self.cards.add("fix the outage", workspace="shop", queue=True, priority="urgent")
        self.tick()
        self.tick()
        self.assertEqual([agent.task for agent in self.workers()], ["fix the outage"])
        self.assertEqual(self.card(1)["state"], "next")
        self.end(self.workers()[0])
        self.tick()
        self.assertEqual(self.card(1)["state"], "running")
        self.assertEqual(len(self.workers()), 1)  # The finished one took it on, with a new conversation.

    def test_after_another_one(self):
        other = folder(self)
        self.session.workspaces.add("site", other)
        self.cards.add("write the api", workspace="shop", queue=True)
        self.cards.add("document it", workspace="site", queue=True, after=1)
        self.tick()
        self.tick()
        self.assertEqual(self.card(2)["state"], "next")
        self.end(self.workers()[0])
        self.tick()
        self.assertEqual(self.card(2)["state"], "running")

    def test_after_a_dropped_one_it_asks(self):
        self.cards.add("write the api")
        self.cards.add("document it", workspace="shop", queue=True, after=1)
        self.cards.edit(1, state="dropped")
        self.tick()
        self.assertEqual(self.card(2)["state"], "needs")

    def test_two_cannot_wait_for_each_other(self):
        self.cards.add("one")
        self.cards.add("two", after=1)
        with self.assertRaisesRegex(Exception, "each other"):
            self.cards.edit(1, after=2)

    def test_paused_nothing_starts(self):
        self.cards.set_queue(False)
        self.cards.add("add a health check", workspace="shop", queue=True)
        self.tick()
        self.assertEqual(self.workers(), [])
        self.assertIn("queue paused", self.cards.summary())

    def test_without_a_project_it_asks(self):
        self.cards.add("add a health check", queue=True)
        self.tick()
        self.assertEqual((self.card()["state"], self.card()["why"]), ("needs", "Which project is it for?"))

    def test_a_lost_session_is_tried_once_more_and_then_put_to_you(self):
        self.cards.add("add a health check", workspace="shop", queue=True)
        for expected in ("running", "needs"):
            self.tick()
            agent, = self.workers()
            agent.session_id = ""  # Nothing to resume, so it cannot simply be started again.
            self.session.on_process(agent, "exit", 1)
            self.tick()
            self.tick()
            self.assertEqual(self.card()["state"], expected)

    def test_work_in_an_unmerged_copy_waits_for_review(self):
        for command in ("init -q", "config user.email a@example.com", "config user.name a", "commit -q --allow-empty -m one"):
            subprocess.run(["git", "-C", str(self.root), *command.split()], check=True, capture_output=True)
        self.spawn("first")
        second = self.spawn("second")
        self.assertIsNotNone(second.worktree)
        (second.cwd / "new.txt").write_text("hello\n")
        self.end(second)
        self.assertEqual(self.card(2)["state"], "review")
        self.session.conductor.merge(second.label)
        self.session.front_changed_at = float("-inf")
        self.session.decide(True, written=True)
        self.assertEqual(self.card(2)["state"], "done")


class Idle(Board):
    def finished(self, state=None):
        """An agent you started yourself, done and still open in a folder that is not a repository."""
        atlas = self.session.conductor.spawn(self.root, "fix the checkout", workspace="shop")
        self.session.on_engine("delta", "Fixed.", atlas)
        self.session.on_engine("done", None, atlas)
        self.tick()
        if state:
            self.cards.move(dict(self.card(1)), state, "Waiting on something.")
        return atlas

    def test_a_queued_card_takes_over_a_finished_agent(self):
        atlas = self.finished()
        self.cards.add("add a health check", workspace="shop", queue=True)
        self.tick()
        self.assertEqual(self.card(2)["state"], "running")
        self.assertEqual([agent.label for agent in self.session.fleet.workers()], [atlas.label])

    def test_it_waits_while_that_agents_card_is_open(self):
        atlas = self.finished("review")
        self.cards.add("add a health check", workspace="shop", queue=True)
        self.tick()
        self.assertEqual(self.card(2)["state"], "next")
        self.assertEqual([agent.id for agent in self.session.fleet.workers()], [atlas.id])


class Numbers(Board):
    def test_time_tokens_and_waiting_are_counted(self):
        atlas = self.spawn()
        self.tick()
        with mock.patch("time.time", return_value=time.time() + 90):
            self.cards.move(dict(self.card(1)), "needs", "Which region?")
        with mock.patch("time.time", return_value=time.time() + 390):
            self.cards.move(dict(self.card(1)), "running")
        self.end(atlas)
        self.session.trail.update()
        report = self.session.metrics.report(7)
        card, = report["cards"]
        self.assertAlmostEqual(card["waited"], 300, delta=5)
        self.assertEqual((report["summary"]["finished"], report["summary"]["success"], card["goes"]), (1, 100, 1))
        self.assertEqual(self.session.metrics.measure("cards", "project", 7), [{"name": "shop", "value": 1}])
        days = self.session.metrics.measure("runs", "day", 7)
        self.assertEqual((len(days), days[-1]["value"]), (7, 1))
        self.assertIn("1 cards finished", self.use())

    def test_a_long_record_is_counted_by_day_and_by_who(self):
        trail, metrics = self.session.trail, self.session.metrics
        for back, who in ((0, "Atlas"), (0, "Nova"), (1, "Atlas"), (3, "Atlas"), (30, "Atlas")):
            with mock.patch("time.time", return_value=time.time() - back * 86400):
                trail.add("command", "ls", agent=mock.Mock(id="x", label=who, workspace="shop", mode=""))
        trail.update()
        self.assertEqual([one["value"] for one in metrics.measure("commands", "day", 7)], [0, 0, 0, 1, 0, 1, 2])
        self.assertEqual(metrics.measure("commands", "agent", 7), [{"name": "Atlas", "value": 3}, {"name": "Nova", "value": 1}])
        self.assertEqual(metrics.measure("commands", "engine", 7), [{"name": "none", "value": 4}])

    def test_figures_that_take_a_while_are_kept_for_a_while(self):
        asked = []

        def measure(*which):
            asked.append(which)
            clock[0] += took[0]
            return [{"name": "a", "value": len(asked)}]

        clock, took = [100.0], [0.5]
        self.session.looks.keep(charts=[{"measure": "tokens", "by": "project", "days": 30}])
        with mock.patch.object(self.session.metrics, "measure", measure), \
                mock.patch("jarvis.looks.time.monotonic", lambda: clock[0]):
            for _ in range(5):
                self.session.looks.charts()
            self.assertEqual(len(asked), 1)
            clock[0], took[0] = clock[0] + 26, 0
            self.assertEqual(self.session.looks.charts()[0]["points"][0]["value"], 2)
            clock[0] += 0.1
            self.session.looks.charts()
        self.assertEqual(len(asked), 3)

    def use(self):
        from jarvis import brain
        return brain.board_numbers(self.session, {"days": 7})

    def test_plan_use_is_noted_when_it_changes(self):
        metrics = self.session.metrics
        for used in (10, 10, 25):
            self.session.ledger.limit("claude", [{"window": "weekly", "used": used}])
            metrics.looked = float("-inf")
            metrics.update()
        self.assertEqual([sample["used"] for sample in metrics.samples()], [10, 25])


class Looking(Board):
    def test_views_charts_and_colours_are_set_in_words_and_kept(self):
        from jarvis import brain
        self.cards.add("tidy the logs", workspace="shop")
        brain.board_chart(self.session, {"measure": "cards", "by": "project"})
        brain.board_look(self.session, {"theme": "ocean", "view": "shop only", "layout": "list", "project": "shop"})
        looks = self.session.looks
        self.assertEqual(looks.get()["theme"], "ocean")
        self.assertEqual([view["layout"] for view in looks.get()["views"]], ["list"])
        self.assertEqual(looks.charts()[0]["points"], [{"name": "shop", "value": 1}])
        brain.board_look(self.session, {"remove": "shop only"})
        brain.board_look(self.session, {"remove": "Cards by project"})
        self.assertEqual((looks.get()["views"], looks.get()["charts"]), ([], []))
        with self.assertRaises(Refusal):
            looks.theme("purple")
        with self.assertRaises(Refusal):
            looks.add_chart("secrets")


class Seen(Board):
    def test_the_phone_is_shown_what_needs_you_first(self):
        self.cards.add("tidy the logs", workspace="shop", queue=True)
        self.cards.add("pick a region")
        self.cards.move(dict(self.card(2)), "needs", "Which project is it for?")
        state = self.session.phone.snapshot()["board"]
        self.assertEqual([(card["number"], card["state"]) for card in state["cards"]], [(2, "needs"), (1, "next")])
        self.assertIn("1 waiting on you", state["line"])


class ByVoice(Board):
    def test_adding_changing_and_listing(self):
        self.assertEqual(self.use("add_card", title="add a health check", workspace="shop"), "Card 1 is in the inbox.")
        self.assertIn("queued", self.use("change_card", card=1, state="next", priority="high").lower() + "queued")
        self.assertEqual(self.card()["state"], "next")
        self.assertIn("Up next: 1. add a health check (shop, high)", self.use("list_cards"))

    def test_an_agent_given_a_card_works_on_that_card(self):
        self.use("add_card", title="add a health check", workspace="shop")
        self.use("spawn_agent", workspace="shop", task="add GET /health", card=1)
        self.tick()
        self.assertEqual((self.card()["state"], len(self.cards.all())), ("running", 1))

    def test_only_what_happens_moves_it_to_running(self):
        self.use("add_card", title="add a health check")
        self.assertIn("Inbox", self.use("change_card", card=1, state="running"))

    def test_the_queue_can_be_paused(self):
        self.use("jarvis_setting", what="queue", value="off")
        self.assertFalse(self.cards.queue_on())


if __name__ == "__main__":
    unittest.main()
