import unittest

from jarvis.gate import Action

from support import FakeSession, arguments, folder

SAFARI = {"app": "Safari", "bundle": "com.apple.Safari", "url": "https://example.com/page"}
NOTES = {"app": "Notes", "bundle": "com.apple.Notes"}


class Gating(unittest.TestCase):
    def setUp(self):
        self.home = folder(self)
        self.session = FakeSession(arguments(cwd=folder(self), home=self.home))
        self.addCleanup(self.session.close)
        self.gate = self.session.gate
        self.gate.own = {"com.example.host", "HostTerminal"}

    def check(self, kind, **fields):
        return self.gate.check(Action(kind, **fields))

    def test_ordinary_things_go_through(self):
        for action in (dict(kind="click", label="New Note", **NOTES), dict(kind="type", text="hello", **NOTES),
                       dict(kind="key", keys="cmd+t", **SAFARI), dict(kind="click", label="Next", **SAFARI)):
            verdict = self.check(**action)
            self.assertEqual((verdict.refused, verdict.ask), ("", ""), action)

    def test_socials_and_messaging_are_read_only(self):
        for place in (dict(app="Safari", bundle="com.apple.Safari", url="https://www.linkedin.com/feed/"),
                      dict(app="Google Chrome", bundle="com.google.Chrome", url="https://x.com/home"),
                      dict(app="Slack", bundle="com.tinyspeck.slackmacgap"),
                      dict(app="Google Chrome", bundle="com.google.Chrome", url="https://mail.google.com/mail/u/0")):
            for attempt in (dict(kind="click", label="Like"), dict(kind="type", text="nice"),
                            dict(kind="key", keys="return"), dict(kind="key", keys="l")):
                self.assertIn("read-only", self.check(**attempt, **place).refused, (place, attempt))
            for reading in (dict(kind="look"), dict(kind="scroll"), dict(kind="key", keys="pagedown"),
                            dict(kind="key", keys="cmd+w")):
                self.assertEqual(self.check(**reading, **place).refused, "", (place, reading))

    def test_a_look_alike_address_is_not_the_site(self):
        verdict = self.check("type", text="hi", app="Safari", bundle="com.apple.Safari", url="https://netflix.com/")
        self.assertEqual(verdict.refused, "")

    def test_a_browser_that_will_not_say_where_it_is_is_left_alone(self):
        verdict = self.check("click", label="OK", app="Safari", bundle="com.apple.Safari")
        self.assertIn("could not be read", verdict.refused)

    def test_the_read_only_list_is_yours_to_change(self):
        self.session.config.write("config.json", {"writable": ["Slack", "reddit.com"], "read_only": ["bank.example"]})
        self.assertEqual(self.check("type", text="hi", app="Slack", bundle="com.tinyspeck.slackmacgap").refused, "")
        self.assertEqual(self.check("click", label="Reply", **dict(SAFARI, url="https://reddit.com/r/x")).refused, "")
        self.assertIn("read-only", self.check("click", label="Next",
                                              **dict(SAFARI, url="https://my.bank.example/")).refused)

    def test_terminals_and_the_app_jarvis_runs_in_are_never_touched(self):
        self.session.config.write("config.json", {"writable": ["iTerm2", "Terminal", "HostTerminal"]})
        for app, bundle in (("iTerm2", "com.googlecode.iterm2"), ("Terminal", "com.apple.Terminal"),
                            ("HostTerminal", "x"), ("Editor", "com.example.host")):
            self.assertTrue(self.check("type", text="yes\n", app=app, bundle=bundle).refused, app)

    def test_password_managers_are_not_even_read(self):
        verdict = self.check("look", app="Passwords", bundle="com.apple.Passwords")
        self.assertIn("passwords", verdict.refused)

    def test_what_sends_spends_or_destroys_is_asked_about(self):
        for attempt in (dict(kind="click", label="Delete All"), dict(kind="click", label="Send"),
                        dict(kind="click", label="Pay now"), dict(kind="click", label="Allow"),
                        dict(kind="key", keys="cmd+delete"), dict(kind="key", keys="cmd+return"),
                        dict(kind="key", keys="return", default_button="Delete"),
                        dict(kind="key", keys="space", label="Erase disk")):
            self.assertTrue(self.check(**attempt, **NOTES).ask, attempt)
        self.assertEqual(self.check("key", keys="return", default_button="OK", **NOTES).ask, "")

    def test_a_destructive_command_typed_into_an_editor_is_asked_about(self):
        editor = {"app": "Code", "bundle": "com.microsoft.VSCode"}
        self.assertTrue(self.check("type", text="rm -rf build\n", **editor).ask)
        self.assertEqual(self.check("type", text="def total(items):", **editor).ask, "")

    def test_another_rule_can_be_added_and_sees_what_was_asked(self):
        seen = []
        self.gate.rules.append(lambda action: seen.append(action.request))
        self.check("click", label="Next", request="go to the next page", **SAFARI)
        self.assertEqual(seen, ["go to the next page"])

    def test_every_action_is_recorded(self):
        self.gate.record(Action("type", text="hello", request="write hello", **NOTES), "done")
        line = self.gate.recent()
        self.assertIn("type “hello” in Notes: done (asked: write hello)", line)
        self.assertTrue((self.home / "modes" / "home" / "actions.json").is_file())


if __name__ == "__main__":
    unittest.main()
