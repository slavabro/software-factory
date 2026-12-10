"""factory_runtime/host.py: the runtime's one owner of what differs between operating systems."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from factory_runtime import host


class ProcessStartTest(unittest.TestCase):
    def test_linux_reads_the_start_tick_after_the_command_even_with_spaces_and_parentheses(self):
        stat = "4242 (my (odd) cmd) S " + " ".join(str(n) for n in range(4, 60)) + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stat"
            path.write_text(stat)
            real = Path.read_text
            with mock.patch.object(host, "PLATFORM", "linux"), \
                    mock.patch.object(Path, "read_text", lambda self, *a, **k: real(path)):
                self.assertEqual(host.process_start(4242), "tick 22")

    def test_where_lstart_is_fixed_it_is_used(self):
        with mock.patch.object(host, "PLATFORM", "darwin"):
            self.assertIsNone(host.process_start(os.getpid()))

    def test_a_process_that_is_gone_has_no_start(self):
        with mock.patch.object(host, "PLATFORM", "linux"), \
                mock.patch.object(Path, "read_text", side_effect=OSError("gone")):
            self.assertIsNone(host.process_start(1))


if __name__ == "__main__":
    unittest.main()
