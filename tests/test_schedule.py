import time
import unittest
from datetime import datetime
from unittest import mock

from jarvis import handsfree, reminders
from jarvis.bridge import Call
from jarvis.conductor import Refusal
from jarvis.engines import Approval
from jarvis.memory import Store
from jarvis.schedule import following, when

from support import FakeSession, arguments, folder


class Times(unittest.TestCase):
    now = datetime(2026, 3, 6, 10, 0)  # A Friday.

    def at(self, moment):
        return datetime.fromtimestamp(moment).strftime("%a %d %H:%M")

    def test_a_time_of_day_is_its_next_occurrence(self):
        self.assertEqual(self.at(when("11:30", now=self.now)), "Fri 06 11:30")
        self.assertEqual(self.at(when("09:00", now=self.now)), "Sat 07 09:00")
        self.assertEqual(self.at(when(in_minutes=90, now=self.now)), "Fri 06 11:30")

    def test_the_past_and_nonsense_are_refused(self):
        for wrong in ("2026-03-05 09:00", "next week", ""):
            self.assertRaises(Refusal, when, wrong, now=self.now)
        self.assertRaises(Refusal, when, in_minutes=0, now=self.now)

    def test_repeats(self):
        due = self.now.timestamp()
        self.assertEqual(self.at(following(due, "daily", due)), "Sat 07 10:00")
        self.assertEqual(self.at(following(due, "weekdays", due)), "Mon 09 10:00")
        self.assertEqual(self.at(following(due, "weekly", due)), "Fri 13 10:00")
        self.assertEqual(self.at(following(due, "every 30", due + 3700)), "Fri 06 11:30")


class Later(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=self.home))
        self.addCleanup(self.session.close)
        self.brain = self.session.fleet.primary
        self.session.finish_speaking()

    def tick(self):
        self.session.schedule.checked = 0
        self.session.update()

    def overdue(self, seconds=5):
        items = self.session.schedule.items()
        for item in items:
            item["due"] -= items[0]["due"] - datetime.now().timestamp() + seconds
        self.session.schedule.save(items)

    def asked(self):
        return " ".join(str(message) for message in self.session.sent[self.brain.id])

    def use(self, tool, **values):
        call = Call(tool, values)
        self.session.brain.handle(call)
        return call.content[0]["text"], call.is_error

    def test_a_reminder_is_said_once_when_due(self):
        self.use("schedule", what="stretch", in_minutes=10)
        self.tick()
        self.assertNotIn("Reminder: stretch", self.session.spoken())
        self.overdue()
        self.tick()
        self.tick()
        self.assertEqual(self.session.spoken().count("Reminder: stretch"), 1)
        self.assertEqual(self.session.schedule.items(), [])
        self.assertTrue((self.home / "schedule.json").is_file())

    def due(self, what):
        self.alerts = []
        self.session.alerter = self.alerts.append
        self.use("schedule", what=what, in_minutes=10)
        self.overdue()

    def test_a_reminder_is_notified_with_its_words_and_said_past_a_pending_approval(self):
        self.due("stretch")
        worker = self.session.conductor.spawn(folder(self), "task")
        self.session.finish_speaking()
        self.session.enqueue(Approval("a", "Use Bash", "npm test", lambda allow: None), worker)
        self.session.finish_speaking()
        self.session.asked_at = float("-inf")  # The question was a while ago.
        self.tick()
        self.assertEqual(self.alerts, ["Reminder: stretch"])
        self.assertIn("Reminder: stretch", self.session.spoken())
        self.assertEqual(len(self.session.requests), 1)

    def test_with_the_phone_connected_the_reminder_goes_there(self):
        sent = []
        self.session.phone.connected = True
        self.session.phone.send = sent.append
        self.due("stretch")
        self.tick()
        self.assertIn({"type": "notice", "text": "Reminder: stretch", "alert": True}, sent)
        self.assertEqual(self.alerts, [])
        self.assertNotIn("Reminder: stretch", self.session.spoken())  # Said on the phone only.

    def test_something_to_do_is_given_to_jarvis_when_it_is_free(self):
        self.use("schedule", what="check the build", action="do", in_minutes=10, repeat="daily")
        self.overdue()
        self.brain.busy = True
        self.tick()
        self.assertNotIn("check the build", self.asked())
        self.brain.busy = False
        self.tick()
        self.assertIn("Now do what the user scheduled earlier: check the build", self.asked())
        item, = self.session.schedule.items()
        self.assertGreater(item["due"], datetime.now().timestamp() + 80_000)

    def test_something_to_do_that_is_long_overdue_is_only_reported(self):
        self.use("schedule", what="deploy it", action="do", in_minutes=10)
        self.overdue(10_000)
        self.tick()
        self.assertNotIn("deploy it", self.asked())
        self.assertTrue(any("I did not do this" in text for text in self.session.spoken()))

    def test_waiting_for_an_agent(self):
        self.use("spawn_agent", workspace=str(self.session.args.cwd), task="Build it")
        worker = self.session.fleet.workers()[0]
        text, failed = self.use("schedule", what="run the tests", action="do", after_agent=worker.name)
        self.assertFalse(failed, text)
        self.tick()
        self.assertNotIn("run the tests", self.asked())
        self.session.on_engine("delta", "Built.", worker)
        self.session.on_engine("done", None, worker)
        self.session.finish_speaking()
        self.tick()
        self.assertIn(f"{worker.name} has finished. Now do what the user scheduled earlier: run the tests", self.asked())
        self.assertNotIn("Built.", self.asked().split("has finished")[1])

    def test_an_agent_that_is_stopped_releases_nothing(self):
        self.use("spawn_agent", workspace=str(self.session.args.cwd), task="Build it")
        worker = self.session.fleet.workers()[0]
        self.use("schedule", what="run the tests", action="do", after_agent=worker.name)
        self.session.conductor.stop(worker)
        self.tick()
        self.assertEqual(self.session.schedule.items(), [])
        self.assertNotIn("run the tests", self.asked())

    def test_listing_and_cancelling(self):
        self.use("schedule", what="call the bank", in_minutes=10)
        self.assertIn("call the bank", self.use("list_schedule")[0])
        self.assertIn("Cancelled", self.use("cancel_schedule", which="bank")[0])
        self.assertIn("Nothing", self.use("list_schedule")[0])

    def test_jarvis_is_told_the_time(self):
        self.assertIn("Now: ", self.session.brain.context())


class WhileClosed(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        store = Store(self.home)
        now = time.time()
        store.write("schedule.json", [
            {"id": 1, "what": "stretch", "action": "remind", "repeat": "", "after": "", "due": now - 5},
            {"id": 2, "what": "water", "action": "remind", "repeat": "daily", "after": "", "due": now - 600},
            {"id": 3, "what": "run tests", "action": "do", "repeat": "", "after": "", "due": now - 5},
            {"id": 4, "what": "later", "action": "remind", "repeat": "", "after": "", "due": now + 600}])
        self.mac = mock.patch.object(reminders.mac, "notify").start()
        self.say = mock.patch.object(reminders, "speak").start()
        self.addCleanup(mock.patch.stopall)

    def left(self):
        return [item["id"] for item in Store(self.home).read("schedule.json", [])]

    def test_due_reminders_are_given_once_and_the_rest_waits(self):
        given = reminders.deliver(self.home)
        self.assertEqual(given, ["Reminder: stretch", "From earlier, a reminder: water"])
        self.assertEqual(self.left(), [2, 3, 4])  # The daily one comes back; work to do waits for Jarvis.
        self.assertEqual(self.mac.call_count, 2)
        self.say.assert_called_once_with(" ".join(given))
        self.assertEqual(reminders.deliver(self.home), [])

    def test_silent_still_notifies(self):
        reminders.deliver(self.home, silent=True)
        self.say.assert_not_called()
        self.assertEqual(self.mac.call_count, 2)

    def test_a_running_jarvis_is_left_to_remind(self):
        running = handsfree.claim(self.home)
        self.addCleanup(running.close)
        self.assertEqual(reminders.deliver(self.home), [])
        self.assertEqual(self.left(), [1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
