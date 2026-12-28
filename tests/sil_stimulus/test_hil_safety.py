"""Check the HIL runner using a simulated clock and bus. No CAN adapter is opened."""

from __future__ import annotations

import io
import struct
import sys
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    import tomllib
except ImportError:  # pragma: no cover - Python 3.10 fallback
    import tomli as tomllib

from tools import hil_tester


CANONICAL_ID = "python-can>=4.3"


class HilPolicy(unittest.TestCase):
    def setUp(self):
        self.clock = 0.0
        self.frame = SimpleNamespace(
            arbitration_id=0x200, data=bytes(48), is_fd=True, is_remote_frame=False,
            is_error_frame=False, is_extended_id=False,
        )
        self.can = Mock()
        self.can.Message.side_effect = SimpleNamespace
        self.bus = self.can.Bus.return_value
        self.bus.recv.side_effect = self.receive
        self.log = io.StringIO()

    def receive(self, timeout):
        self.clock += min(timeout, 0.01)
        return self.frame

    def run_cli(self, *args):
        with (
            patch.object(hil_tester, "can", self.can),
            patch.object(hil_tester, "time", SimpleNamespace(monotonic=lambda: self.clock)),
            patch.object(sys, "argv", ["hil_tester", *args]),
            redirect_stdout(self.log),
        ):
            return hil_tester.main()

    def test_listen_only_passes_for_live_navigation_without_claiming_watchdog(self):
        self.assertEqual(self.run_cli(), 0)
        self.assertIn("[UNSUPPORTED]", self.log.getvalue())
        self.assertIn("[SKIP]", self.log.getvalue())
        self.bus.send.assert_not_called()
        self.bus.send_periodic.assert_not_called()
        self.bus.shutdown.assert_called_once()

    def test_required_watchdog_blocks_actuation_before_connecting(self):
        self.assertEqual(self.run_cli("--actuate", "--require-watchdog"), 1)
        self.can.Bus.assert_not_called()

    def test_bad_frames_faults_and_competing_commands_block_actuation(self):
        for changes in (
            {"data": bytes(41)}, {"is_fd": False}, {"is_extended_id": True},
            {"is_remote_frame": True}, {"is_error_frame": True},
            {"arbitration_id": 0x001}, {"arbitration_id": 0x005}, {"arbitration_id": 0x100},
        ):
            with self.subTest(changes=changes), patch.multiple(self.frame, **changes):
                self.assertEqual(self.run_cli("--actuate"), 1)
                self.bus.send.assert_not_called()

    def test_silence_after_enough_packets_still_blocks_actuation(self):
        def stale(timeout):
            frame = self.receive(timeout)
            return frame if self.clock < 1.8 else None

        self.bus.recv.side_effect = stale
        self.assertEqual(self.run_cli("--actuate"), 1)
        self.bus.send.assert_not_called()

    def test_receive_error_even_after_160_frames_is_a_failure(self):
        def disconnect(timeout):
            if self.clock >= 1.8:
                raise OSError("unplugged")
            return self.receive(timeout)

        self.bus.recv.side_effect = disconnect
        self.assertEqual(self.run_cli("--actuate"), 1)
        self.bus.send.assert_not_called()
        self.bus.shutdown.assert_called_once()

    def test_explicit_trial_is_limited_and_ends_with_neutral(self):
        self.assertEqual(self.run_cli("--actuate"), 0, self.log.getvalue())
        frames = [call.args[0] for call in self.bus.send.call_args_list]
        self.assertEqual(len(frames), 51)
        for frame in frames[:-1]:
            self.assertEqual(frame.arbitration_id, 0x100)
            self.assertTrue(frame.is_fd and frame.bitrate_switch)
            self.assertFalse(frame.is_extended_id)
            self.assertEqual(struct.unpack("<8h", frame.data), (100,) * 4 + (-100,) * 4)
        self.assertEqual(frames[-1].data, bytes(16))
        self.assertAlmostEqual(self.clock, 2.5)

    def test_abort_trial_on_fault_and_attempt_neutral(self):
        def trip(timeout):
            if self.bus.send.called:
                self.frame.arbitration_id = 0x005
            return self.receive(timeout)

        self.bus.recv.side_effect = trip
        self.assertEqual(self.run_cli("--actuate"), 1)
        self.assertEqual(self.bus.send.call_count, 2)
        self.assertEqual(self.bus.send.call_args.args[0].data, bytes(16))
        self.bus.shutdown.assert_called_once()

    def test_transmit_failure_also_attempts_neutral_and_closes(self):
        self.bus.send.side_effect = [OSError("queue full"), None]
        self.assertEqual(self.run_cli("--actuate"), 1)
        self.assertEqual(self.bus.send.call_args.args[0].data, bytes(16))
        self.bus.shutdown.assert_called_once()


class CanExtraIsDeclared(unittest.TestCase):
    """The CAN tools must be installable, and must not burden the CLI."""

    def setUp(self) -> None:
        with open(REPO_ROOT / "pyproject.toml", "rb") as handle:
            self.config = tomllib.load(handle)

    def test_can_extra_pins_a_bounded_python_can(self) -> None:
        extras = self.config["project"].get("optional-dependencies", {})
        self.assertIn("can", extras, "pyproject.toml must declare a 'can' extra")
        self.assertIn(CANONICAL_ID, extras["can"])

    def test_python_can_is_not_a_cli_runtime_dependency(self) -> None:
        """`rov build`/`rov flash`/`rov monitor` never open a CAN bus.

        Putting python-can in [project].dependencies would force it on every
        developer who only wants to flash a board, including on Windows where
        the SocketCAN backend is useless.
        """
        runtime = self.config["project"]["dependencies"]
        self.assertNotIn("python-can", runtime)
        self.assertFalse(
            [dep for dep in runtime if dep.startswith("python-can")],
            f"python-can must stay out of the CLI runtime deps, found: {runtime}",
        )


if __name__ == "__main__":
    unittest.main()
