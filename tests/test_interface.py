import unittest
from unittest.mock import MagicMock, patch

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
