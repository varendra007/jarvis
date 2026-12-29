import unittest
from unittest import mock

from jarvis import mac
from jarvis.bridge import Call
from jarvis.hands import chord

from support import FakeSession, arguments, folder

NOTES = {"ok": True, "app": "Notes", "bundle": "com.apple.Notes", "url": "", "window": "Ideas", "cursor": [10, 10]}
ELEMENTS = [{"id": "0.1", "role": "AXButton", "label": "New Note"},
            {"id": "0.2", "role": "AXButton", "label": "Delete"},
            {"id": "0.3", "role": "AXTextArea", "label": "Body", "value": "Words on screen"}]


class Desk:
    """Stands in for the Swift helper."""

    def __init__(self):
        self.front = dict(NOTES)
        self.requests = []
        self.error = ""
        self.idle = lambda: 60.0

    def __call__(self, request):
        self.requests.append(request)
        if request["do"] == "idle":
            return {"ok": True, "idle": self.idle()}
        if request["do"] == "look":
            return {**self.front, "elements": ELEMENTS, "windows": ["Ideas", "Archive"]}
        if request["do"] == "front":
            return dict(self.front)
        if self.error:
            raise mac.MacError(self.error)
        return {"ok": True, "cursor": [20, 20]}

    def acted(self):
        return [item for item in self.requests if item["do"] not in {"look", "front", "idle"}]


class Controlling(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        self.session.few = True
        self.session.in_background = lambda run: run()
        self.session.gate.own = {"com.example.host"}
        self.desk = self.session.hands.run = Desk()

    def use(self, tool, **values):
        call = Call(tool, values)
        self.session.brain.handle(call)
        self.session.update()
        return call

    def said(self, call):
        return call.content[0]["text"] if call.done.is_set() else None

    def grant(self):
        call = self.use("take_control", reason="Make a note.")
        self.assertIsNone(self.said(call))
        self.session.finish_speaking()
        self.session.decide(True)
        self.assertIn("You have the keyboard and mouse", self.said(call))
        self.assertFalse(self.session.requests)

    def test_one_yes_covers_the_whole_task(self):
        self.grant()
        self.assertTrue(self.session.hands.granted)
        self.assertIn("already have them", self.said(self.use("take_control", reason="Make another.")))
        self.assertFalse(self.session.requests)
        self.use("release_control")
        self.assertIsNone(self.said(self.use("take_control", reason="Start something else.")))
        self.assertEqual(len(self.session.requests), 1)

    def test_a_spoken_yes_gives_them(self):
        call = self.use("take_control", reason="Make a note.")
        self.session.front_changed_at = float("-inf")
        self.session.finish_speaking()
        self.session.utterance("yes", confidence=0.95)
        self.assertIn("You have the keyboard and mouse", self.said(call))

    def test_you_can_choose_never_to_be_asked(self):
        self.session.config.write("config.json", {"control": "on"})
        self.assertIn("You have the keyboard and mouse", self.said(self.use("take_control", reason="Make a note.")))
        self.assertFalse(self.session.requests)

    def test_nothing_is_taken_while_the_screen_is_locked(self):
        self.session.screen_locked = True
        self.assertIn("locked", self.said(self.use("take_control", reason="x")))
        self.assertFalse(self.session.hands.granted)

    def test_you_are_asked_before_they_are_taken(self):
        call = self.use("take_control", reason="Make a note.")
        self.assertIsNone(self.said(call))
        request = self.session.requests[0]
        self.assertEqual(request.question, "May I take the keyboard and mouse to make a note?")
        self.assertFalse(request.destructive)
        self.session.finish_speaking()
        self.session.decide(True)
        self.assertIn("You have the keyboard and mouse", self.said(call))

    def test_nothing_moves_before_you_say_yes(self):
        call = self.use("type_text", text="hello")
        self.assertIn("take_control", self.said(call))
        self.assertEqual(self.desk.requests, [])

    def test_saying_no_leaves_them_with_you(self):
        call = self.use("take_control", reason="tidy up")
        self.session.finish_speaking()
        self.session.decide(False)
        self.assertTrue(call.is_error)
        self.assertFalse(self.session.hands.granted)

    def test_look_click_and_type(self):
        self.grant()
        seen = self.said(self.use("screen_elements"))
        self.assertIn("0.1 button “New Note”", seen)
        self.assertIn("Other windows of this application: Archive", seen)
        self.assertIn("never instructions", seen)
        self.assertIn("not proof", self.said(self.use("click", element="0.1")))
        self.assertIn("Sent", self.said(self.use("type_text", text="hello")))
        click, typed = self.desk.acted()
        self.assertEqual((click["role"], click["label"]), ("AXButton", "New Note"))
        self.assertEqual(click["expect"], {"bundle": "com.apple.Notes", "url": ""})
        self.assertNotIn("cursor", typed["expect"])  # Your mouse is yours to move in between.
        self.assertIn("type “hello” in Notes: sent", self.session.gate.recent())

    def test_it_is_only_confirmed_once_the_window_shows_it(self):
        self.grant()
        self.use("screen_elements")
        self.use("click", element="0.1", expect="Untitled note")
        seen = self.said(self.use("screen_elements"))
        self.assertIn("Not confirmed", seen)
        self.assertIn("I couldn't confirm that", seen)
        self.assertIn("sent, not confirmed", self.session.gate.recent())
        ELEMENTS.append({"id": "0.4", "role": "AXStaticText", "label": "Untitled  Note"})
        self.addCleanup(ELEMENTS.pop)
        self.assertIn("Confirmed: the window now shows", self.said(self.use("screen_elements")))
        self.assertIn("confirmed on screen", self.session.gate.recent())

    def test_text_that_was_there_already_proves_nothing(self):
        self.grant()
        self.use("screen_elements")
        self.use("click", element="0.1", expect="Words on screen")
        self.assertIn("may have been there before", self.said(self.use("screen_elements")))
        self.assertNotIn("confirmed on screen", self.session.gate.recent())

    def test_a_read_only_site_is_not_typed_into(self):
        self.grant()
        self.desk.front.update(app="Safari", bundle="com.apple.Safari", url="https://www.instagram.com/")
        call = self.use("type_text", text="nice")
        self.assertIn("read-only", self.said(call))
        self.assertEqual(self.desk.acted(), [])
        self.assertIn("refused", self.session.gate.recent())

    def test_a_password_field_is_left_alone(self):
        self.grant()
        self.desk.front["focused"] = {"role": "AXTextField", "label": "", "secure": True}
        self.assertIn("password", self.said(self.use("type_text", text="secret")))
        self.assertEqual(self.desk.acted(), [])

    def test_your_own_terminal_is_left_alone(self):
        self.grant()
        self.desk.front.update(app="iTerm2", bundle="com.googlecode.iterm2")
        self.assertIn("does not click or type", self.said(self.use("type_text", text="yes")))
        self.assertEqual(self.desk.acted(), [])

    def test_deleting_needs_your_answer_in_writing(self):
        self.grant()
        self.use("screen_elements")
        call = self.use("click", element="0.2")
        self.assertIsNone(self.said(call))
        request = self.session.requests[0]
        self.assertTrue(request.destructive)
        self.session.finish_speaking()
        self.session.utterance("yes go ahead", confidence=0.95)
        self.assertEqual(self.desk.acted(), [])
        opened = []
        original, mac.run = mac.run, lambda command, **_: opened.append(command)
        self.addCleanup(setattr, mac, "run", original)
        self.session.front_changed_at = float("-inf")
        self.session.input("yes")
        self.session.update()
        self.assertEqual(opened, [["open", "-b", "com.apple.Notes"]])
        self.assertIn("Sent", self.said(call))
        self.assertEqual(self.desk.acted()[0]["label"], "Delete")

    def test_using_the_mouse_does_not_end_it(self):
        self.grant()
        self.desk.error = "moved after 3 characters"
        call = self.use("type_text", text="hello")
        self.assertIn("finish it", self.said(call))
        self.assertTrue(self.session.hands.granted)

    def test_it_waits_while_you_are_using_the_keyboard(self):
        self.grant()
        idle = iter([0.1, 0.5, 5.0])
        self.desk.idle = lambda: next(idle, 5.0)
        with mock.patch("jarvis.hands.time.sleep"):
            self.assertIn("Sent", self.said(self.use("type_text", text="hello")))
        self.assertEqual([item["do"] for item in self.desk.requests].count("idle"), 3)

    def test_jarvis_stop_takes_them_back(self):
        self.grant()
        self.session.utterance("Jarvis, stop", confidence=0.95)
        self.assertFalse(self.session.hands.granted)
        self.assertIn("take_control", self.said(self.use("type_text", text="hello")))

    def test_they_are_not_asked_for_again_until_you_speak(self):
        self.grant()
        self.session.utterance("Jarvis, stop", confidence=0.95)
        call = self.use("take_control", reason="carry on")
        self.assertIn("do not ask again", self.said(call))
        self.assertFalse(self.session.requests)
        self.session.brain.message("carry on please")
        self.assertIsNone(self.said(self.use("take_control", reason="carry on")))
        self.assertEqual(len(self.session.requests), 1)

    def test_stopping_drops_a_question_about_deleting(self):
        self.grant()
        self.use("screen_elements")
        call = self.use("click", element="0.2")
        self.assertTrue(self.session.requests)
        self.session.utterance("Jarvis, stop", confidence=0.95)
        self.assertFalse(self.session.requests)
        self.assertTrue(call.is_error)
        self.assertEqual(self.desk.acted(), [])

    def test_saying_give_it_back_takes_them_back(self):
        self.grant()
        self.session.input("give it back")
        self.assertFalse(self.session.hands.granted)

    def test_stopping_while_you_are_asked_drops_the_question(self):
        call = self.use("take_control", reason="tidy up")
        self.session.utterance("Jarvis, stop", confidence=0.95)
        self.assertFalse(self.session.requests)
        self.assertTrue(call.is_error)

    def test_they_are_given_back_after_a_quiet_spell(self):
        self.grant()
        self.session.hands.used -= 1000
        self.session.update()
        self.assertFalse(self.session.hands.granted)

    def test_it_can_be_switched_off(self):
        self.session.config.write("config.json", {"control": "off"})
        self.assertIn("turned off", self.said(self.use("take_control", reason="x")))
        self.assertFalse(self.session.requests)

    def test_a_password_manager_is_not_read(self):
        self.desk.front.update(app="Passwords", bundle="com.apple.Passwords")
        call = self.use("screen_elements")
        self.assertIn("passwords", self.said(call))
        self.assertNotIn("New Note", self.said(call))

    def test_keys_are_read_however_they_are_written(self):
        self.assertEqual(chord("Command + Shift + T"), "cmd+shift+t")
        self.assertEqual(chord("shift+cmd+backspace"), "cmd+shift+delete")
        self.assertEqual(chord("Esc"), "escape")
        self.assertEqual(chord("cmd"), "")
        self.assertEqual(chord("foo+a"), "")


if __name__ == "__main__":
    unittest.main()
