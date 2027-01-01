import unittest

from jarvis.effort import DEEP, NORMAL, QUICK, level, tier

from support import FakeSession, arguments, folder


class Tiers(unittest.TestCase):
    def test_small_things_are_quick(self):
        for said in ("what branch am I on", "commit and push", "fix the typo in the README", "hey, how are you?",
                     "remind me to call Sam at five", "can you list the open tasks", "rename it to main.py", "thanks"):
            self.assertEqual(tier(said), QUICK, said)

    def test_ordinary_work_is_in_between(self):
        for said in ("add a dark mode switch to the settings page and remember the choice",
                     "write a short announcement for the team about the new office hours"):
            self.assertEqual(tier(said), NORMAL, said)

    def test_hard_work_is_deep_however_short(self):
        for said in ("debug the login", "why does the build keep failing", "refactor the payment module",
                     "check the api for security holes", "think hard about this one", "word " * 80):
            self.assertEqual(tier(said), DEEP, said)

    def test_a_go_ahead_keeps_the_level_and_a_setting_wins(self):
        self.assertEqual(level("yes, go ahead", "worker", last="high"), "high")
        self.assertEqual(level("yes", "brain"), "low")
        self.assertEqual(level("debug it", "worker", "low"), "low")
        self.assertEqual(level("debug it", "worker", ""), "")

    def test_jarvis_hands_work_out_quickly_and_thinks_when_asked_to(self):
        self.assertEqual(level("add a dark mode switch to the settings page and remember the choice", "brain"), "low")
        self.assertEqual(level("debug the login", "brain"), "medium")
        self.assertEqual(level("think hard about whether to raise the price", "brain"), "high")
        self.assertEqual(level("think it over, then take your time and go through it carefully", "brain"), "high")


class Routing(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.brain = self.session.fleet.primary

    def levels(self, agent):
        return [message["request"]["settings"]["effortLevel"] for message in self.session.sent[agent.id]
                if message.get("type") == "control_request" and message["request"]["subtype"] == "apply_flag_settings"]

    def ask(self, text):
        self.session.input(text)
        self.session.on_engine("done", None, self.brain)

    def test_the_running_brain_is_told_only_when_the_level_changes(self):
        for text in ("how are you", "is it raining", "design a cache for the shop", "go ahead", "thanks"):
            self.ask(text)
        self.assertEqual(self.levels(self.brain), ["low", "medium", "low"])
        last = self.session.sent[self.brain.id][-1]
        self.assertEqual(last["type"], "user")  # The level goes ahead of the request it is for.

    def test_an_agent_gets_the_level_of_its_task_unless_one_was_named(self):
        spawn = self.session.conductor.spawn
        self.assertEqual(spawn(folder(self), "fix the typo").options.effort, "low")
        self.assertEqual(spawn(folder(self), "debug the login").options.effort, "high")
        named = spawn(folder(self), "fix the typo", effort="high")
        self.assertEqual(named.options.effort, "high")
        self.session.on_engine("done", None, named)
        self.session.dispatch(named, "what changed?")
        self.assertEqual(self.levels(named), ["low"])

    def test_the_latest_sonnet_unless_told_otherwise(self):
        self.assertEqual(self.brain.options.model, "sonnet")
        self.assertEqual(self.session.model(), "sonnet")
        self.session.config.write("config.json", {"model": ""})
        self.assertEqual(self.session.model(), "")


if __name__ == "__main__":
    unittest.main()
