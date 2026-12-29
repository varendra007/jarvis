import unittest
from unittest import mock

from jarvis import mac

VM = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               10000.
Pages active:                            400000.
Pages wired down:                        200000.
Pages occupied by compressor:             55360.
"""
PS = """ 40.0 1048576 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome
 80.5 2097152 /Applications/Google Chrome.app/Contents/Frameworks/X/Google Chrome Helper.app/Contents/MacOS/Helper
 99.0  524288 /usr/libexec/mds_stores
  1.0   10240 /Applications/Xcode.app/Contents/Developer/Library/Python.app/Contents/MacOS/Python
garbage
"""


class Status(unittest.TestCase):
    def test_memory_in_use(self):
        self.assertEqual(mac.memory_line(VM, 24 * 2 ** 30), "Memory: 10 GB of 24 GB in use")
        self.assertEqual(mac.memory_line("something else", 24 * 2 ** 30), "")

    def test_helpers_count_as_their_application(self):
        processor, memory = mac.busiest(PS)
        self.assertIn("Google Chrome 120%, mds_stores 99%, Python 1%", processor)
        self.assertIn("Google Chrome 3.0 GB, mds_stores 0.5 GB", memory)
        self.assertEqual(mac.busiest(""), [])

    def test_what_cannot_be_read_is_left_out(self):
        with mock.patch.object(mac, "run", side_effect=mac.MacError("no")):
            said = mac.status()
        self.assertIn("Disk:", said)
        self.assertNotIn("Memory:", said)


if __name__ == "__main__":
    unittest.main()
