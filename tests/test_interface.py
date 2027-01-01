import curses
import time
import unicodedata
import unittest
from unittest.mock import MagicMock, patch

from jarvis import interface
from jarvis.interface import Terminal
from support import FakeSession, arguments, folder


class ConversationPanel(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession(arguments(cwd=folder(self)))
        self.addCleanup(self.session.close)
        self.session.notes.clear()
        with patch.object(Terminal, "palette"):
            self.terminal = Terminal(MagicMock(), self.session)

    def draw(self, rows=5, width=30, compact=False):
        lines = []
        self.terminal.put = lambda y, x, text, *args: lines.append(text)
        self.terminal.panel(1, 1, width, rows + 1, None, compact)
        return lines

    def test_only_visible_history_is_wrapped_and_reused_until_resize(self):
        for n in range(500):
            self.session.log("You", f"message {n}")
        self.assertEqual(self.draw()[1:], ["YOU", "message 498", "", "YOU", "message 499"])
        self.assertEqual(self.terminal.wrap_note.cache_info().misses, 2)
        self.draw()
        self.assertEqual(self.terminal.wrap_note.cache_info().misses, 2)
        self.assertIn("499", self.draw(width=7))

    def test_scrolling_with_a_stream_and_an_editable_voice_draft(self):
        self.session.log("You", "First")
        self.session.log("Jarvis", "Second")
        self.session.partial = "In progress"
        self.session.review = self.terminal.buffer = "Draft"
        self.assertEqual(self.draw()[1:], ["JARVIS", "In progress", "", "HEARD · EDIT BELOW · ENTER SENDS", "Draft"])
        self.terminal.offset = 2
        self.assertEqual(self.draw(compact=True)[1:], ["First", "JARVIS", "Second", "JARVIS", "In progress"])
        self.terminal.offset = 1000
        self.assertEqual(self.draw(), ["YOU", "First", "", "JARVIS", "Second"])

    def test_compact_view_preserves_internal_blank_rows(self):
        self.session.log("Jarvis", "A\n\nB\n")
        self.assertEqual(self.draw(compact=True), ["JARVIS", "A", "", "B"])
class Painting(unittest.TestCase):
    def test_shortcuts_for_plain_text_change_nothing(self):
        for text in ("", "plain", "tab\there", "café", "e\u0301", "日本語", "🎉 done", "⣿⣤ ink", "a\x07b"):
            wide = sum(0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in "WF" else 1
                       for char in text)
            self.assertEqual(interface.cells(text), wide, text)
            self.assertEqual(interface.safe(text), "".join(char if char.isprintable() else " " for char in text))
            for width in range(-1, 8):
                cut = interface.clip(text, width)
                self.assertTrue(text.startswith(cut) and interface.cells(cut) <= max(0, width))
                self.assertTrue(cut == text or interface.cells(text[:len(cut) + 1]) > width)

    def test_the_screen_rests_only_while_nothing_happens(self):
        session = FakeSession(arguments(cwd=folder(self)))
        self.addCleanup(session.close)
        with patch.object(Terminal, "palette"):
            terminal = Terminal(MagicMock(), session)
        session.listening = False
        self.assertFalse(terminal.quiet(), "just opened")
        terminal.typed_at = time.monotonic() - 60
        self.assertTrue(terminal.quiet())
        drawn, passes = [], []

        def key():
            passes.append(len(drawn))
            if len(passes) == 11:
                return "x"
            if len(passes) == 14:
                session.fleet.primary.busy = True
            if len(passes) == 20:
                raise KeyboardInterrupt
            raise curses.error

        terminal.window.get_wch = key
        terminal.key = lambda key: True
        with patch.object(terminal, "draw", lambda: drawn.append(1)), patch.object(session, "update"), \
                self.assertRaises(KeyboardInterrupt):
            terminal.run()
        self.assertEqual(passes[9], 5)  # Every other time while nothing happens.
        self.assertEqual(passes[19] - passes[10], 9)  # Each time once a key is pressed or work begins.


