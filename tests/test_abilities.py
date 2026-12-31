"""Skills, looking back, watching for events, small things done at once, shortcuts and the clipboard."""

import time
import unittest
from unittest import mock

from jarvis import mac, quick, reflect, skills
from jarvis.bridge import Call
from jarvis.commands import normalize
from jarvis.conductor import Refusal

from support import FakeSession, arguments, folder


class Case(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=self.home))
        self.addCleanup(self.session.close)
        self.session.in_background = lambda run: run()
        self.brain = self.session.fleet.primary
        self.session.finish_speaking()

    def use(self, tool, **values):
        self.answers = []
        call = Call(tool, values)
        call.reply = lambda content, error=False: self.answers.append((content, error))
        self.session.brain.handle(call)
        self.session.update()
        return self.answers[0]

    def prompts(self):
        return [message["message"]["content"][0]["text"] for message in self.session.sent[self.brain.id]
                if message["type"] == "user"]

    def said(self):
        return self.brain.notes[-1][1]


class Skills(Case):
    def test_only_a_line_is_known_until_it_is_used(self):
        self.use("save_skill", name="Ship it", when="the user says ship it", steps="1. Run the tests\n2. Tag it")
        context = self.session.brain.context()
        self.assertIn("Skills: Ship it: the user says ship it", context)
        self.assertNotIn("Run the tests", context)
        self.assertIn("2. Tag it", self.use("use_skill", name="ship it")[0])
        self.assertTrue(self.use("use_skill", name="nothing")[1])

    def test_a_changed_skill_keeps_the_earlier_one(self):
        self.use("save_skill", name="Ship it", when="now", steps="old steps")
        self.assertIn("earlier version is kept", self.use("save_skill", name="ship it", when="now", steps="new steps")[0])
        kept = list((skills.folder(self.session) / ".earlier").glob("*.md"))
        self.assertIn("old steps", kept[0].read_text())
        self.assertIn("new steps", skills.read(self.session, "Ship it"))

    def test_a_name_cannot_leave_the_folder_and_keys_are_hidden(self):
        self.use("save_skill", name="../../evil", when="x", steps="token=abcdef123456")
        path = skills.folder(self.session) / "evil.md"
        self.assertNotIn("abcdef123456", path.read_text())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.use("save_skill", name="///", when="x", steps="y")[1])


class LookingBack(Case):
    def setUp(self):
        super().setUp()
        self.asked = []
        self.found = {"about_user": ["Runs a brick shop"], "facts": ["The launch is in March"],
                      "loose_ends": ["Call the bank"], "routine": "Every Friday you export the sales sheet"}
        self.reflection = self.session.reflection = reflect.Reflection(self.session, self.think)
        self.reflection.started = float("-inf")

    def think(self, request, model, environment):
        self.asked.append(request)
        if isinstance(self.found, Exception):
            raise self.found
        return self.found

    def talk(self, days=1, count=3):
        for number in range(count):
            self.session.vault.add("exchange", f"User: thing {number}\nJarvis: fine", at=time.time() - days * 86400)

    def look(self):
        self.reflection.checked = float("-inf")
        self.session.update()
        self.session.update()

    def test_yesterday_is_read_once_and_what_it_taught_is_kept(self):
        self.talk()
        self.look()
        self.look()
        self.assertEqual(len(self.asked), 1)
        self.assertIn("thing 2", self.asked[0]["conversation"])
        self.assertIn("Runs a brick shop", self.session.vault.profile())
        self.assertIn("The launch is in March", self.session.recollect("when is the launch", 900)[0])

    def test_loose_ends_and_a_routine_are_mentioned_once(self):
        self.talk()
        self.look()
        first = self.session.mind.briefing()
        self.assertIn("Left open last time: Call the bank.", first)
        self.assertIn("I noticed a routine: Every Friday", first)
        self.assertNotIn("Call the bank", self.session.mind.briefing())
        self.assertEqual(self.session.memory.tasks(), [])  # Nothing is put on your list without you.

    def test_loose_ends_you_have_not_heard_are_not_lost(self):
        self.talk(days=2)
        self.look()
        self.talk(days=1)
        self.found = {**self.found, "loose_ends": ["Book the van"]}
        self.look()
        self.assertIn("Call the bank; Book the van.", self.session.mind.briefing())

    def test_today_a_quiet_day_and_switched_off_cost_nothing(self):
        self.talk(days=0)
        self.look()
        self.talk(days=1, count=2)
        self.look()
        self.session.config.write("config.json", {"reflection": False})
        self.talk(days=1)
        self.look()
        self.assertEqual(self.asked, [])

    def test_it_gives_up_after_failing_twice(self):
        self.talk()
        self.found = ValueError("no answer")
        for _ in range(4):
            self.look()
        self.assertEqual(len(self.asked), 2)

    def test_the_reader_has_no_tools(self):
        command = reflect.command("sonnet")
        self.assertEqual(command[command.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", command)


class Watching(Case):
    def setUp(self):
        super().setUp()
        self.folder = folder(self)
        self.triggers = self.session.triggers

    def look(self, times=1):
        for _ in range(times):
            self.triggers.looked = float("-inf")
            self.session.update()
            self.session.update()

    def finish(self):
        self.session.on_engine("done", None, self.brain)
        self.session.finish_speaking()

    def test_a_new_file_is_taken_once_it_has_stopped_growing(self):
        (self.folder / "old.pdf").write_text("x")
        self.use("watch_for", event="file", folder=str(self.folder), pattern="*.pdf", what="file it under invoices")
        self.look(2)
        self.assertEqual(self.prompts(), [])
        new = self.folder / "March.PDF"
        new.write_text("half")
        self.look()
        new.write_text("the whole of it")
        self.look()
        self.assertEqual(self.prompts(), [])
        self.look()
        self.assertIn("“March.PDF” arrived in", self.prompts()[-1])
        self.assertIn("file it under invoices", self.prompts()[-1])
        self.finish()
        (self.folder / "notes.txt").write_text("x")
        (self.folder / "big.pdf.crdownload").write_text("x")
        self.look(3)
        self.assertEqual(len(self.prompts()), 1)

    def test_what_arrived_while_jarvis_was_closed_is_not_news(self):
        self.triggers.add("file", "x", folder=str(self.folder))
        (self.folder / "a.pdf").write_text("x")
        self.triggers.seen.clear()  # As after a restart.
        self.look(3)
        self.assertEqual(self.prompts(), [])

    def test_a_project_breaking_and_coming_back(self):
        self.session.workspaces.add("shop", folder(self), test="pytest")
        self.session.mind.watcher = mock.Mock(current=lambda: [])
        self.use("watch_for", event="tests_fail", workspace="shop", what="find out why")
        self.use("watch_for", event="recovers", workspace="shop", what="the shop is green", action="remind")
        self.session.events.put(("watch", None, "news", ["tests are failing in shop: 1 failed"]))
        self.session.update()
        self.session.update()
        self.assertIn("find out why", self.prompts()[-1])
        self.session.events.put(("watch", None, "news", ["shop tests pass again"]))
        with mock.patch.object(self.session.schedule, "remind") as remind:
            self.session.update()
        self.assertIn("the shop is green", remind.call_args[0][0])

    def test_one_that_never_stops_is_switched_off(self):
        item = self.triggers.add("file", "x", folder=str(self.folder), action="remind")
        for _ in range(11):
            self.triggers.fire(item, "a file")
        self.assertEqual(self.triggers.items(), [])

    def test_private_folders_and_unknown_projects_are_refused(self):
        self.assertRaises(Refusal, self.triggers.add, "file", "x", folder="~/.ssh")
        self.assertRaises(Refusal, self.triggers.add, "file", "x", folder="/etc")
        self.assertRaises(Refusal, self.triggers.add, "ci_fails", "x", workspace="nowhere")

    def test_it_is_listed_and_cancelled_with_the_schedule(self):
        self.triggers.add("file", "sort it", folder=str(self.folder), once=True)
        self.session.schedule.add("stand up", in_minutes=5)
        self.session.input("/schedule")
        self.assertIn("1. remind: stand up", self.said())
        self.assertIn("W1. do: sort it", self.said())
        self.session.input("/schedule cancel W1")
        self.assertEqual(self.triggers.items(), [])
        self.assertEqual(len(self.session.schedule.items()), 1)


class AtOnce(Case):
    def take(self, words):
        said = []
        return said[0] if quick.take(self.session, words, normalize(words), said.append) and said else None

    def test_numbers_as_they_are_said(self):
        for words, number in (("25", 25), ("twenty five", 25), ("twenty-five", 25), ("ninety", 90), ("a", 1),
                              ("half an", 0.5), ("twelve", 12), ("a few", None), ("twenty zero", None), ("zero", None)):
            self.assertEqual(quick.number(words), number, words)

    def test_timers_and_reminders(self):
        before = time.time()
        self.assertEqual(self.take("Jarvis, set a timer for five minutes please"), "5 minutes, starting now.")
        self.assertEqual(self.take("start a 90 second timer"), "90 seconds, starting now.")
        self.assertEqual(self.take("Remind me in half an hour to call Sam."), "I'll remind you in half an hour.")
        self.assertEqual(self.take("could you remind me to stretch in an hour?"), "I'll remind you in 1 hour.")
        items = self.session.schedule.items()
        self.assertEqual([round((item["due"] - before) / 60, 1) for item in items], [5, 1.5, 30, 60])
        self.assertEqual([item["what"] for item in items][2:], ["call Sam", "stretch"])

    def test_the_list_and_the_time(self):
        self.assertEqual(self.take("add milk to my list"), "It's on your list.")
        self.assertEqual(self.take("What's on my to-do list?"), "Your list: milk.")
        self.assertRegex(self.take("what time is it?"), r"^It's \d\d:\d\d\.$")

    def test_anything_more_goes_to_jarvis(self):
        for words in ("set a timer for five minutes and play some jazz", "remind me about it in an hour",
                      "remind me in an hour if it rains", "remind me every hour to stretch", "what time is it in Tokyo",
                      "add sorting to the list", "set a timer for a few minutes", "volume 300", "time to go",
                      "remind me tomorrow to call Sam"):
            self.assertIsNone(self.take(words), words)
        self.assertEqual(self.session.schedule.items(), [])

    def test_no_model_is_asked(self):
        self.session.input("what time is it")
        self.assertEqual(self.prompts(), [])
        self.assertIn("It's ", self.said())

    def test_the_volume_and_the_battery(self):
        done = []

        def run(command, timeout=15):
            done.append(command[-1])
            return {"output volume of (get volume settings)": "40", "batt": "Now drawing from 'Battery Power'\n -Internal"
                    "Battery-0\t81%; discharging; 4:05 remaining present: true"}.get(command[-1], "")

        with mock.patch.object(mac, "run", run):
            self.session.input("volume up")
            self.session.update()
            self.assertIn("Volume 52.", self.said())
            self.assertIn("set volume output volume 52", done)
            self.session.input("how much battery is left")
            self.session.update()
            self.assertEqual(self.said(), "81 percent, about 4 hours and 5 minutes left.")


class OnTheMac(Case):
    def shortcuts(self, output="", names=("Lights off", "Focus")):
        self.ran = []

        def run(command, timeout=15):
            if command[1] == "list":
                return "\n".join(names)
            self.ran.append(command)
            if output:
                with open(command[command.index("-o") + 1], "w") as handle:
                    handle.write(output)
            return ""

        patch = mock.patch.object(mac, "run", run)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_first_run_of_a_shortcut_is_approved_and_the_next_is_not(self):
        self.shortcuts("21 degrees")
        self.assertIn("The user is asked", self.use("run_shortcut", name="lights off")[0])
        self.assertEqual(self.ran, [])
        self.session.front_changed_at = float("-inf")
        self.session.decide(True)
        self.session.update()
        self.assertEqual(self.ran[0][:3], ["shortcuts", "run", "Lights off"])
        self.assertIn("21 degrees", self.said())
        self.assertIn("21 degrees", self.use("run_shortcut", name="Lights off", input="now")[0])
        self.assertIn("-i", self.ran[1])

    def test_one_that_was_declined_or_does_not_exist_does_not_run(self):
        self.shortcuts()
        self.use("run_shortcut", name="Focus")
        self.session.decide(False)
        self.assertIn("no single shortcut", self.use("run_shortcut", name="--help")[0])
        self.assertIn("Close: Lights off", self.use("run_shortcut", name="lights")[0])
        self.assertEqual(self.ran, [])

    def test_the_clipboard_keeps_its_passwords(self):
        with mock.patch.object(mac, "run", lambda command, timeout=15: self.held):
            self.held = "hunter2-Correct9"
            self.assertTrue(self.use("read_clipboard")[1])
            self.held = "https://example.com/a1b2c3d4"
            self.assertIn("example.com", self.use("read_clipboard")[0])
            self.held = "TypeError on line 12, token=abc123456"
            said = self.use("read_clipboard")[0]
        self.assertIn("line 12", said)
        self.assertNotIn("abc123456", said)

    def test_slash_hands_answers(self):
        self.session.input("/hands")
        self.assertIn("yours", self.said())


if __name__ == "__main__":
    unittest.main()
