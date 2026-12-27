import time
import unittest

from jarvis import glow


class GlowTests(unittest.TestCase):
    def test_only_iterm_outside_tmux_shows_pictures(self):
        self.assertTrue(glow.supported({"TERM_PROGRAM": "iTerm.app"}))
        self.assertTrue(glow.supported({"LC_TERMINAL": "iTerm2"}))
        self.assertFalse(glow.supported({"TERM_PROGRAM": "Apple_Terminal"}))
        self.assertFalse(glow.supported({"TERM_PROGRAM": "iTerm.app", "TMUX": "/tmp/tmux"}))

    def test_picture_keeps_the_shape_of_its_area_within_limits(self):
        width, height = glow.picture_size(110, 40, (8, 17))
        self.assertLessEqual(width, glow.MAX_WIDTH)
        self.assertLessEqual(height, glow.MAX_HEIGHT)
        self.assertAlmostEqual(width / height, 110 * 8 / (40 * 17), delta=0.02)

    def test_each_frame_is_placed_and_the_one_before_it_deleted(self):
        data = glow.sequence("A" * 5000, 4, 2, 60, 20, 7301, 7302)
        self.assertTrue(data.startswith(b"\x1b7\x1b[5;3H\x1b_Ga=T,f=100,i=7301,p=1,c=60,r=20,C=1,q=2,m=1;"))
        self.assertEqual(data.count(b"\x1b_G"), data.count(b"q=2"))
        self.assertIn(b"\x1b\\\x1b_Gq=2,m=0;" + b"A" * 904, data)
        self.assertTrue(data.endswith(b"\x1b_Ga=d,d=I,i=7302,q=2;\x1b\\\x1b8"))

    def test_a_slow_terminal_gets_fewer_pictures(self):
        sent = []
        picture = glow.Glow.__new__(glow.Glow)
        picture.child = type("Child", (), {"stdin": type("In", (), {"write": staticmethod(sent.append)})})
        picture.asked_at, picture.sent_at, picture.cell, picture.failed = 0.0, 0.0, (8, 17), False
        frame = dict(t=0, level=0, state="idle", wave=[], reduced=False)
        for held_up, expected in ((0.5, 0), (0.0, 1)):
            picture.write_time, picture.sent_at = held_up, time.monotonic() - 0.2
            picture.request(60, 20, **frame)
            self.assertEqual(len(sent), expected)
