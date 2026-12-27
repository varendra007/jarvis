import os
import unittest
from unittest import mock

from jarvis import mac
from jarvis.brain import TOOLS
from jarvis.bridge import Call

from support import FakeSession, arguments, folder


class Opening(unittest.TestCase):
    def setUp(self):
        self.root = folder(self)
        self.session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(self.session.close)
        patcher = mock.patch("jarvis.mac.run", return_value="")
        self.run = patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, tool, **values):
        call = Call(tool, values)
        self.session.brain.handle(call)
        return call

    def test_documents_open_and_anything_runnable_asks_first(self):
        note = self.root / "note.md"
        note.write_text("hi")
        self.assertFalse(self.call("open_path", path=str(note)).is_error)
        self.assertEqual(self.run.call_args[0][0], ["open", str(note)])
        self.run.reset_mock()
        for name in ("tool.command", "setup.py", "unknown.xyz"):
            (self.root / name).write_text("x")
            self.call("open_path", path=str(self.root / name))
        (self.root / "App.app").mkdir()
        self.call("open_path", path=str(self.root / "App.app"))
        os.chmod(str(note), 0o755)
        self.call("open_path", path=str(note))
        link = self.root / "harmless.txt"
        link.symlink_to(self.root / "tool.command")
        self.call("open_path", path=str(link))
        self.run.assert_not_called()
        self.assertEqual(len(self.session.requests), 6)

    def test_only_web_addresses_and_plain_app_names_are_accepted(self):
        for url in ("file:///etc/passwd", "vscode://x", "https://a b", "-a"):
            self.assertTrue(self.call("open_url", url=url).is_error, url)
        for name in ("/tmp/Evil.app", "-n", ""):
            self.assertTrue(self.call("open_app", name=name).is_error, name)
        self.run.assert_not_called()

    def test_notification_text_is_an_argument_not_script(self):
        message = 'x" & do shell script "id'
        self.call("notify", message=message)
        command = self.run.call_args[0][0]
        self.assertEqual(command[-1], message)
        self.assertFalse(any(message in part for part in command[:-1]))


def display(name, x, y=0, width=1920, height=1080, main=False):
    return {"name": name, "x": x, "y": y, "width": width, "height": height, "main": main}


# Listed out of order on purpose: numbering must not depend on the order macOS reports.
LAPTOP = display("Laptop", 0, width=1512, height=982, main=True)
RIGHT = display("Right", 1512, -98)
LEFT = display("Left", -1920, -98)
THREE = [RIGHT, LAPTOP, LEFT]


class Looking(unittest.TestCase):
    def setUp(self):
        self.seen = {"app": "Editor", "window": "notes", "accessibility": True, "screenRecording": True,
                     "displays": THREE, "frame": [1600, 0, 800, 600]}
        self.commands = []
        self.paths = []
        self.failure = None
        for target, replacement in (("jarvis.mac.front_window", lambda: self.seen), ("jarvis.mac.run", self.run_tool)):
            patcher = mock.patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_tool(self, command, timeout=15):
        self.commands.append(command)
        if command[0] == "screencapture":
            if self.failure:
                raise mac.MacError(self.failure)
            self.paths.append(command[-1])
            with open(command[-1], "wb") as handle:
                handle.write(b"jpeg")
        return ""

    def captures(self):
        """What each screencapture call aimed at."""
        return [command[2:-3] for command in self.commands if command[0] == "screencapture"]

    def look(self, **values):
        blocks, where = mac.look(**values)
        return blocks, "\n".join(block["text"] for block in blocks if block["type"] == "text"), where

    def images(self, blocks):
        return [block for block in blocks if block["type"] == "image"]

    def test_the_default_is_the_display_with_the_front_window(self):
        blocks, said, where = self.look()
        self.assertEqual(self.captures(), [["-R", "1512,-98,1920,1080"]])
        self.assertIn("1: Laptop (main)", said)
        self.assertIn("2: Left (left of the main display)", said)
        self.assertIn("3: Right (right of the main display, has the front window)", said)
        self.assertEqual([block["type"] for block in blocks], ["text", "text", "image"])
        self.assertEqual(blocks[1]["text"], "Next image: display 3, Right.")
        self.assertEqual(where, "Editor — notes (display 3)")

    def test_a_window_across_two_displays_counts_for_the_bigger_part(self):
        self.seen["frame"] = [-700, 0, 800, 600]
        self.look()
        self.assertEqual(self.captures(), [["-R", "-1920,-98,1920,1080"]])

    def test_without_a_usable_window_position_the_main_display_is_used(self):
        for frame in (None, [9000, 9000, 200, 200]):
            self.commands.clear()
            self.seen["frame"] = frame
            _, said, _ = self.look()
            self.assertEqual(self.captures(), [["-m"]])
            self.assertIn("front window is unknown", said)

    def test_a_display_can_be_named_by_number_or_position(self):
        left, right = ["-R", "-1920,-98,1920,1080"], ["-R", "1512,-98,1920,1080"]
        for wanted, expected in (("1", [["-m"]]), ("main", [["-m"]]), ("2", [left]), (3, [right]),
                                 ("Left", [left]), ("right", [right]), ("other", [["-m"], left])):
            self.commands.clear()
            self.look(display=wanted)
            self.assertEqual(self.captures(), expected, wanted)

    def test_stacked_displays_are_top_and_bottom(self):
        self.seen["displays"] = [LAPTOP, display("Above", -200, -1080)]
        self.seen["frame"] = None
        self.look(display="top")
        self.look(display="bottom")
        self.assertEqual(self.captures(), [["-R", "-200,-1080,1920,1080"], ["-m"]])
        with self.assertRaisesRegex(mac.MacError, "No single display is the left one"):
            mac.look(display="left")

    def test_all_displays_are_captured_and_labelled_in_order(self):
        blocks, _, where = self.look(display="all")
        self.assertEqual([block["text"] for block in blocks[1::2]], [
            "Next image: display 1, Laptop.", "Next image: display 2, Left.", "Next image: display 3, Right."])
        self.assertEqual(len(self.images(blocks)), 3)
        self.assertEqual(where, "Editor — notes (all displays)")

    def test_a_display_that_does_not_exist_captures_nothing(self):
        for wanted, message in (("4", "There is no display 4"), ("0", "There is no display 0"),
                                ("projector", "does not name a display")):
            with self.assertRaisesRegex(mac.MacError, message + ".*3: Right"):
                mac.look(display=wanted)
        self.assertEqual(self.captures(), [])

    def test_one_display(self):
        self.seen.update(displays=[LAPTOP], frame=[0, 0, 500, 500])
        for wanted in ("", "all"):
            blocks, _, where = self.look(display=wanted)
            self.assertEqual(len(self.images(blocks)), 1)
            self.assertEqual(where, "Editor — notes")
        for wanted in ("2", "other", "left"):
            with self.assertRaisesRegex(mac.MacError, "Only one display is connected"):
                mac.look(display=wanted)

    def test_missing_screen_recording_permission_says_how_to_fix_it(self):
        self.seen["screenRecording"] = False
        blocks, said, _ = self.look(display="all")
        self.assertEqual(self.captures(), [])
        self.assertEqual(self.images(blocks), [])
        self.assertEqual(said.count("Privacy & Security → Screen & System Audio Recording"), 1)
        self.assertIn("quit and reopen the terminal", said)

    def test_a_capture_that_fails_is_explained(self):
        self.failure = "could not create image from display"
        _, said, _ = self.look()
        self.assertIn("No screenshot of display 3", said)
        self.assertIn("asleep, locked", said)
        del self.seen["screenRecording"]  # An answer without it cannot rule out permission.
        _, said, _ = self.look()
        self.assertIn("Screen & System Audio Recording", said)

    def test_without_a_display_list_only_the_main_display_is_offered(self):
        self.seen = {}
        for wanted in ("", "all"):
            blocks, said, _ = self.look(display=wanted)
            self.assertEqual(len(self.images(blocks)), 1)
        self.assertIn("only the main one was captured", said)
        self.commands.clear()
        blocks, said, _ = self.look(display="2")
        self.assertEqual(self.captures(), [])
        self.assertIn("cannot be picked", said)

    def test_screenshot_false_captures_nothing(self):
        blocks, said, where = self.look(image=False, display="all")
        self.assertEqual(self.commands, [])
        self.assertEqual(len(blocks), 1)
        self.assertIn("Connected displays", said)
        self.assertEqual(where, "Editor — notes")

    def test_it_says_plainly_that_hidden_desktops_are_not_visible(self):
        for image in (True, False):
            _, said, _ = self.look(image=image)
            self.assertIn("Hidden desktops (Spaces) are not visible", said)
        described = next(item for item in TOOLS if item["name"] == "look_at_screen")
        self.assertIn("Hidden desktops (macOS Spaces) are not visible", described["description"])
        self.assertEqual(set(described["inputSchema"]["properties"]), {"screenshot", "display"})

    def test_only_whole_displays_are_ever_captured(self):
        self.look(display="all")
        for command in self.commands:
            self.assertNotIn("-l", command)  # -l would capture a single window, visible or not.

    def test_no_screenshot_file_is_left_behind(self):
        self.look(display="all")
        self.assertEqual(len(self.paths), 3)
        self.assertFalse(any(os.path.exists(os.path.dirname(path)) for path in self.paths))

    def test_the_tool_passes_the_display_on_and_reports_a_bad_one(self):
        session = FakeSession(arguments(engine=None, brain=True, cwd=folder(self), home=folder(self)))
        self.addCleanup(session.close)
        good, bad = Call("look_at_screen", {"display": "2"}), Call("look_at_screen", {"display": "7"})
        for call in (good, bad):
            session.brain.handle(call)
            self.assertTrue(call.done.wait(5))
        self.assertFalse(good.is_error)
        self.assertEqual(self.captures(), [["-R", "-1920,-98,1920,1080"]])
        self.assertTrue(bad.is_error)
        self.assertIn("There is no display 7", bad.content[0]["text"])


if __name__ == "__main__":
    unittest.main()
