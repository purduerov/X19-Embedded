"""Keep host-side limits tied to complete literal firmware definitions."""

import tempfile
import unittest
from pathlib import Path

from tools import rov_params


class TestFirmwareParameters(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.header = Path(folder.name) / "board.h"

    def test_inline_comments_and_numeric_suffixes(self):
        self.header.write_text(
            "#define ROV_V (-1.25e2f) /* voltage (V) */\n"
            "#define ROV_MS (250UL) // watchdog\n"
            "#define ROV_MASK (0x400U)\n",
            encoding="utf-8",
        )
        expected = {"ROV_V": -125.0, "ROV_MS": 250, "ROV_MASK": 1024}
        self.assertEqual(rov_params._load_params(self.header, tuple(expected)), expected)

    def test_expression_does_not_silently_become_its_first_term(self):
        self.header.write_text("#define ROV_LIMIT (30U) * (10U)\n", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, r"board\.h.*ROV_LIMIT"):
            rov_params._load_params(self.header, ("ROV_LIMIT",))

    def test_missing_header_identifies_its_path(self):
        with self.assertRaisesRegex(RuntimeError, r"board\.h"):
            rov_params._load_params(self.header, ("ROV_LIMIT",))

    def test_stimulus_uses_the_firmware_arming_window(self):
        from tools.can_stimulus_pkg.constants import ESC_ARMING_SIM_MS

        # Pin the agreed three seconds independently of how the tool reads it.
        self.assertEqual(rov_params.ROV_ESC_ARMING_TIME_MS, 3000)
        self.assertEqual(ESC_ARMING_SIM_MS, rov_params.ROV_ESC_ARMING_TIME_MS)
