"""
Host-side tests for the Streamlit SIL dashboard control worker.

The dashboard used to emit exactly one PWM frame per operator action.  Node 2's
heartbeat watchdog then expired and forced the outputs back to neutral,
so sustained thrust was impossible.  ``SilDashboardClient`` now owns an explicit
deadman state machine and resends the last accepted command at 20 Hz, which is
what these tests pin.

Server-backed tests drive the native bridge over TCP. The deadline arithmetic
is also exercised against a controlled monotonic clock so OS timer jitter
cannot masquerade as a pacing bug.

Run from the repository root::

    python -m unittest tests.sil_stimulus.test_dashboard_control -v
"""

import io
import signal
import socket
import struct
import sys
import threading
import time
import traceback
import unittest
from unittest.mock import Mock, patch
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.sil_stimulus.sil_test_support import (
    ServerBackedTestCase,
    SilServerProcess,
    ThrusterSendSpy,
    describe_exit,
    free_tcp_port,
    require_server_executable,
)
from tools.rov_can.protocol import (
    CAN_ID_SIL_OUTPUT_STATUS,
    SIL_OUTPUT_STATUS_STRUCT,
    SIL_PACKET_SIZE,
    pack_sil_can_frame,
    unpack_sil_output_status,
)
from tools.rov_can.sil import recv_frames

# tests/sil_stimulus/test_dashboard_control.py -> tests/sil_stimulus -> tests
DASHBOARD_DIR = REPO_ROOT / "tests" / "sil_dashboard"
if str(DASHBOARD_DIR) not in sys.path:
    sys.path.insert(0, str(DASHBOARD_DIR))

import sil_dashboard_client  # noqa: E402  (path setup must precede the import)
from sil_dashboard_client import ControlState, SilDashboardClient  # noqa: E402

from tools.rov_params import (  # noqa: E402
    HEARTBEAT_TIMEOUT_S,
    ROV_ESC_ARMING_TIME_MS,
    ROV_NUM_THRUSTERS,
    ROV_PWM_MAX_US,
    ROV_PWM_MIN_US,
    ROV_PWM_STOP_US,
)

# Derived from shared/include/rov_parameters.h via tools/rov_params.py.
NEUTRAL_US = ROV_PWM_STOP_US
PWM_MIN_US = ROV_PWM_MIN_US
PWM_MAX_US = ROV_PWM_MAX_US
NEUTRAL_PWMS = [NEUTRAL_US] * ROV_NUM_THRUSTERS
CONTROL_PERIOD_S = 0.050
# Semantic upper bound on the mean control period, expressed against the firmware
# watchdog budget rather than against CONTROL_PERIOD_S.  Node 2 forces neutral
# when the newest thruster command is older than HEARTBEAT_TIMEOUT_S, so the
# period has to fit inside that budget with margin.
SEMANTIC_MEAN_GAP_MAX_S = HEARTBEAT_TIMEOUT_S * 0.75
SIM_MS_PER_WALL_S = 0.8  # generous lower bound; the C engine sleeps 10 ms per 10 ms tick


def _lock_is_held(lock) -> bool:
    """
    Diagnostic: is ``lock`` held by *some* thread right now?

    Neither :class:`threading.Lock` nor :class:`threading.RLock` in CPython
    exposes ownership, and ``_is_owned()`` on the reentrant flavour only answers
    for the calling thread.  The only portable question available is "can I take
    it right now", so that is what is asked, and the answer is released again
    immediately.  It cannot see a hold that begins and ends between the acquire
    and the release, so it is evidence of a *sustained* hold only -- which is
    exactly the case that would explain a worker stuck for whole seconds.
    """
    if lock.acquire(blocking=False):
        lock.release()
        return False
    return True


class TestDashboardControlStateMachine(unittest.TestCase):
    """
    The state machine itself, including argument validation.

    These need no native binary: a client that was never connected is still
    required to reject unsafe commands and to report a coherent state.
    """

    def setUp(self) -> None:
        self.client = SilDashboardClient(port=1)
        self.addCleanup(self.client.disconnect)

    def test_control_worker_period_does_not_track_the_send_cost(self):
        """The next send must start on its deadline for every write duration."""
        now = 0.0
        starts = []
        costs = [0.004, 0.020] * 20

        def send(pwms):
            nonlocal now
            starts.append(now)
            now += costs[len(starts) - 1]

        def wait(remaining):
            nonlocal now
            now += remaining
            return False

        stop = Mock()
        stop.is_set.side_effect = [False] * len(costs) + [True]
        stop.wait.side_effect = wait
        with (
            patch.object(sil_dashboard_client, "time") as clock,
            patch.object(self.client, "connected", True),
            patch.object(self.client, "sock", object()),
            patch.object(self.client, "control_state", ControlState.RUNNING),
            patch.object(self.client, "_last_command", [1600] * 8),
            patch.object(self.client, "_send_thruster_frame", send),
        ):
            clock.monotonic.side_effect = lambda: now
            self.client._control_loop(stop)

        self.assertEqual(len(starts), len(costs))
        self.assertEqual(stop.wait.call_count, len(costs))
        for index, (stamp, cost) in enumerate(zip(starts, costs)):
            self.assertAlmostEqual(stamp, index * CONTROL_PERIOD_S)
            self.assertAlmostEqual(stop.wait.call_args_list[index].args[0], CONTROL_PERIOD_S - cost)

    def test_initial_state_is_disconnected(self):
        self.assertIs(self.client.control_state, ControlState.DISCONNECTED)
        self.assertFalse(self.client.pipeline_surface_cmd["raw_hex"])

    def test_stop_forgets_valve_selection_and_preserves_readback(self):
        self.client.solenoid_mask = 1
        self.client.actual_solenoid_mask = 1
        self.assertTrue(self.client.request_stop())
        self.assertEqual(self.client.solenoid_mask, 0)
        self.assertEqual(self.client.actual_solenoid_mask, 1)

    def test_offline_commands_cannot_change_the_last_operator_target(self):
        self.assertFalse(self.client.send_pwms([1600] * 8))
        self.assertFalse(self.client.send_surface_pilot_command(1.0, 0.0, 0.0, 0.0))
        self.assertFalse(self.client.send_solenoids(1))
        self.assertEqual(self.client.pwms, NEUTRAL_PWMS)
        self.assertEqual(self.client.pipeline_surface_cmd["surge"], 0.0)
        self.assertEqual(self.client.solenoid_mask, 0)

    def test_unavailable_protobuf_has_no_invented_hex_preview(self):
        self.client.sock = Mock()
        self.client.connected = True
        with patch("sil_dashboard_client.HAVE_PROTOBUF", False):
            self.assertTrue(self.client.send_surface_pilot_command(0.2, 0.0, 0.0, 0.0))
        self.assertEqual(self.client.pipeline_surface_cmd["raw_bytes"], b"")
        self.assertEqual(self.client.pipeline_surface_cmd["raw_hex"], "")

    def test_sensor_preview_uses_vehicle_time_and_skips_unusable_inputs(self):
        env = pack_sil_can_frame(0x210, struct.pack("<3fBHHB2x", 1000, 40, 0, 0, 5200, 500, 0))
        for imu, broken_env in ((3, False), (0, False), (3, True)):
            with self.subTest(imu=imu, broken_env=broken_env):
                nav = struct.pack("<Q8fBB6x", 76000, 1, 0, 0, 0, 1, 2, 3, 4, imu, 1)
                frames = env + (pack_sil_can_frame(0x210, b"short") if broken_env else b"")
                client = SilDashboardClient()
                client.sock = Mock()
                client.connected = client.running = True
                client.sock.recv.side_effect = [frames + pack_sil_can_frame(0x200, nav), b""]
                messages = Mock()
                messages.SensorData.return_value.SerializeToString.return_value = b"sample"
                with (
                    patch("sil_dashboard_client.select.select", return_value=([client.sock], [], [])),
                    patch("sil_dashboard_client.HAVE_PROTOBUF", True),
                    patch("sil_dashboard_client.telemetry_pb2", messages),
                ):
                    client._rx_loop()
                preview = client.pipeline_core_to_surface
                self.assertEqual(preview["timestamp_us"], 76000)
                self.assertEqual(preview["depth"], 4)
                self.assertEqual(preview["accel_z"], -9.81)
                if not imu or broken_env:
                    messages.SensorData.assert_not_called()
                    self.assertFalse(preview["raw_bytes"])
                    self.assertIsNone(preview["gyro_z"] if not imu else preview["temp"])
                else:
                    self.assertEqual(preview["raw_bytes"], b"sample")
                    self.assertEqual(messages.SensorData.call_args.kwargs["temperature"], 0)
                    self.assertEqual(messages.SensorData.call_args.kwargs["timestamp_us"], 76000)

    def test_external_stop_blocks_held_thrust_and_valves_without_faking_readback(self):
        from tools.rov_can.protocol import SIL_OUTPUT_STATUS_STRUCT, pack_sil_can_frame

        brake = SIL_OUTPUT_STATUS_STRUCT.pack(*NEUTRAL_PWMS, True, 0, 4510)
        for can_id, payload in ((0x001, bytes.fromhex("aa5501")), (0x005, bytes.fromhex("ef0101")),
                                (CAN_ID_SIL_OUTPUT_STATUS, brake)):
            with self.subTest(can_id=can_id):
                client = SilDashboardClient()
                client.sock = Mock()
                client.connected = client.running = True
                client.control_state = ControlState.RUNNING
                client._last_command = [1700] * 8
                client.solenoid_mask = 1
                peer = client.sock
                peer.recv.side_effect = [pack_sil_can_frame(can_id, payload), b""]
                with patch("sil_dashboard_client.select.select", return_value=([client.sock], [], [])):
                    client._rx_loop()
                self.assertTrue(client.estop_latched)
                self.assertTrue(client._control_stop.is_set())
                self.assertIs(client.control_state, ControlState.ESTOP)
                self.assertEqual(client._last_command, NEUTRAL_PWMS)
                self.assertEqual(client.solenoid_mask, 0)
                self.assertEqual(client.emergency_break_tripped, can_id == CAN_ID_SIL_OUTPUT_STATUS)
                self.assertEqual(client.emergency_break_requested, can_id != CAN_ID_SIL_OUTPUT_STATUS)
                client.connected = True
                self.assertFalse(client.send_pwms([1700] * 8))
                self.assertFalse(client.send_solenoids(1))
                peer.sendall.assert_not_called()
                peer.close.assert_called_once()

    def test_local_stop_refuses_valves_and_queued_commands(self):
        client = self.client
        client.sock = Mock()
        client.connected = True
        self.assertTrue(client.send_solenoids(1))
        self.assertTrue(client.request_emergency_break())
        client.sock.sendall.reset_mock()
        self.assertFalse(client.send_solenoids(2))
        self.assertIn("stop", client.last_solenoid_refusal.lower())
        self.assertEqual(client.solenoid_mask, 0)
        # Simulate an earlier command waiting for the socket write lock.
        client._send_thruster_frame([1700] * 8)
        client.sock.sendall.assert_not_called()

    def test_unsigned_alert_does_not_simulate_a_confirmed_brake(self):
        from tools.rov_can.protocol import pack_sil_can_frame

        client = self.client
        client.sock = Mock()
        client.connected = client.running = True
        frames = pack_sil_can_frame(0x001, b"\xaa\x56") + pack_sil_can_frame(0x005, b"\xef")
        client.sock.recv.side_effect = [frames, b""]
        with patch("sil_dashboard_client.select.select", return_value=([client.sock], [], [])):
            client._rx_loop()
        self.assertEqual(client.frame_count, 2)
        self.assertFalse(client.estop_latched)
        self.assertFalse(client.emergency_break_requested)
        self.assertFalse(client.emergency_break_tripped)
        self.assertTrue(all("Invalid" in record.decoded_summary for record in client.packet_log))

    def test_mask_outside_the_ten_bit_field_cannot_select_a_valve(self):
        self.client.sock = Mock()
        self.client.connected = True
        for mask in (True, -1023, 0x401):
            with self.subTest(mask=mask):
                self.assertFalse(self.client.send_solenoids(mask))
        self.client.sock.sendall.assert_not_called()

    def test_connect_refuses_a_closed_peer_and_discards_old_sensor_data(self):
        from tools.rov_can.protocol import pack_sil_can_frame

        self.client.last_rx_monotonic[0x210] = time.monotonic()
        self.client.last_rx_monotonic[CAN_ID_SIL_OUTPUT_STATUS] = time.monotonic()
        self.client.env_data = self.client.nav_data = self.client.power_data = object()
        self.client.history_depth.append(7.0)
        self.client.history_time.append(0.5)
        self.client.pipeline_core_to_surface["depth"] = 7.0
        peer = Mock()
        peer.recv.side_effect = [pack_sil_can_frame(CAN_ID_SIL_OUTPUT_STATUS, b"short"), b""]
        with (
            patch("sil_dashboard_client.socket.socket", return_value=peer),
            patch("sil_dashboard_client.select.select", return_value=([peer], [], [])),
        ):
            self.assertFalse(self.client.connect())
            self.assertEqual(self.client.last_rx_monotonic, {})
            self.assertIsNone(self.client.output_status_received_monotonic)
            self.assertIsNone(self.client.env_data)
            self.assertIsNone(self.client.nav_data)
            self.assertIsNone(self.client.power_data)
            self.assertEqual(self.client.history_depth, [])
            self.assertEqual(self.client.history_time, [])
            self.assertIsNone(self.client.pipeline_core_to_surface["depth"])
            self.assertFalse(self.client.connected)
            peer.sendall.assert_not_called()
            peer.close.assert_called_once()

    def test_connect_cannot_arm_before_the_first_output_status(self):
        from tools.rov_can.protocol import SIL_OUTPUT_STATUS_STRUCT, pack_sil_can_frame

        client = self.client
        peer = Mock()
        reading, release = threading.Event(), threading.Event()
        status = SIL_OUTPUT_STATUS_STRUCT.pack(*NEUTRAL_PWMS, True, 0, 3500)

        def wait_for_packet(*_):
            reading.set()
            if release.wait(0.01):
                release.clear()
                return [peer], [], []
            return [], [], []

        peer.recv.return_value = pack_sil_can_frame(CAN_ID_SIL_OUTPUT_STATUS, status)
        results = []
        with (
            patch("sil_dashboard_client.socket.socket", return_value=peer),
            patch("sil_dashboard_client.select.select", side_effect=wait_for_packet),
        ):
            connector = threading.Thread(target=lambda: results.append(client.connect()))
            connector.start()
            try:
                self.assertTrue(reading.wait(1.0))
                self.assertFalse(client.connected)
                self.assertFalse(client.send_pwms([1600] * 8))
                self.assertFalse(client.send_solenoids(1))
                self.assertEqual(client.pwms, NEUTRAL_PWMS)
                self.assertEqual(client.solenoid_mask, 0)
                release.set()
                connector.join(timeout=2)
                self.assertEqual(results, [True])
                self.assertTrue(client.emergency_break_tripped)
                self.assertIs(client.control_state, ControlState.ESTOP)
                self.assertFalse(client.send_pwms([1600] * 8))
                self.assertFalse(client.send_solenoids(1))
                peer.sendall.assert_not_called()
            finally:
                release.set()
                connector.join(timeout=2)
                client.disconnect()

    def test_failed_engine_launch_preserves_the_stop(self):
        self.client.request_emergency_break()
        child = Mock(stdout=io.StringIO("SIL Bridge: Failed to bind\n"))
        child.poll.return_value = 1
        with (
            patch("sil_dashboard_client.server_executable", return_value=Path("fake")),
            patch("sil_dashboard_client.subprocess.Popen", return_value=child),
        ):
            self.assertFalse(self.client.start_server_process())
        self.assertTrue(self.client.estop_latched)
        self.assertIsNone(self.client.server_proc)

    def test_connect_times_out_without_a_snapshot_and_retires_the_reader(self):
        peer = Mock()

        def idle(*_):
            time.sleep(0.005)
            return [], [], []

        with (
            patch("sil_dashboard_client.socket.socket", return_value=peer),
            patch("sil_dashboard_client.SERVER_START_TIMEOUT_S", 0.05),
            patch("sil_dashboard_client.select.select", side_effect=idle),
        ):
            self.assertFalse(self.client.connect())
        self.assertFalse(self.client.connected)
        self.assertIsNone(self.client.worker_thread)
        self.assertIsNone(self.client.sock)
        peer.close.assert_called_once()
        peer.sendall.assert_not_called()

    def test_a_new_stop_during_engine_start_has_priority(self):
        client = self.client

        class DelayedBanner(io.StringIO):
            def __iter__(self):
                client.request_emergency_break()
                yield f"Listening for Dashboard / Pi Companion on 127.0.0.1:{client.port}\n"

        child = Mock(stdout=DelayedBanner())
        child.poll.return_value = None
        self.addCleanup(client.stop_server_process)
        with (
            patch("sil_dashboard_client.server_executable", return_value=Path("fake")),
            patch("sil_dashboard_client.subprocess.Popen", return_value=child),
        ):
            self.assertTrue(client.start_server_process())
        self.assertTrue(client.estop_latched)

    def test_a_stop_during_restart_delay_cancels_the_restart(self):
        with (
            patch("sil_dashboard_client.time.sleep", side_effect=lambda _: self.client.request_emergency_break()),
            patch("sil_dashboard_client.subprocess.Popen") as popen,
        ):
            self.assertFalse(self.client.restart_engine(0.1))
        self.assertTrue(self.client.estop_latched)
        popen.assert_not_called()

    def test_an_automatic_start_cannot_clear_a_stop_after_the_ui_check(self):
        self.client.request_emergency_break()
        with patch("sil_dashboard_client.subprocess.Popen") as popen:
            self.assertFalse(self.client.start_server_process(automatic=True))
        self.assertTrue(self.client.estop_latched)
        popen.assert_not_called()

    def test_connect_failure_leaves_state_disconnected(self):
        # Port 1 is not served; connect() must fail closed.
        self.assertFalse(self.client.connect())
        self.assertIs(self.client.control_state, ControlState.DISCONNECTED)

    def test_start_control_loop_requires_a_connected_transport(self):
        self.assertFalse(self.client.start_control_loop())
        self.assertIs(self.client.control_state, ControlState.DISCONNECTED)
        self.assertIsNone(self.client._control_thread)

    def test_send_pwms_requires_exactly_eight_channels(self):
        with self.assertRaises(ValueError):
            self.client.send_pwms([1650] * 7)
        with self.assertRaises(ValueError):
            self.client.send_pwms([1650] * 9)

    def test_send_pwms_rejects_out_of_range_values(self):
        for bad in (PWM_MIN_US - 1, PWM_MAX_US + 1, 0, -1650):
            with self.subTest(pwm=bad):
                with self.assertRaises(ValueError):
                    self.client.send_pwms([bad] * 8)

    def test_send_pwms_rejects_non_finite_and_fractional_values(self):
        for bad in (float("nan"), float("inf"), 1500.5):
            with self.subTest(pwm=bad):
                with self.assertRaises(ValueError):
                    self.client.send_pwms([bad] * 8)

    def test_send_pwms_rejects_a_non_numeric_command_with_typeerror(self):
        """
        Invariant: the failure modes follow the usual Python split, so a caller
        bug (wrong type) is distinguishable from a bad value.
        """
        for bad in (None, "1500,1500,1500,1500,1500,1500,1500,1500", 1650, 3.5):
            with self.subTest(command=bad):
                with self.assertRaises(TypeError):
                    self.client.send_pwms(bad)
        for bad in ([None] * 8, ["1650"] * 8, [True] * 8, [object()] * 8):
            with self.subTest(command=bad[0]):
                with self.assertRaises(TypeError):
                    self.client.send_pwms(bad)

    def test_rejected_command_leaves_the_worker_command_untouched(self):
        out_of_range = [1650] * 8
        out_of_range[3] = PWM_MAX_US + 1
        with self.assertRaises(ValueError):
            self.client.send_pwms(out_of_range)
        self.assertEqual(self.client._last_command, NEUTRAL_PWMS)
        self.assertEqual(self.client.pwms, NEUTRAL_PWMS)
        self.assertIs(self.client.control_state, ControlState.DISCONNECTED)

    def test_stop_control_loop_is_idempotent_while_disconnected(self):
        self.assertTrue(self.client.stop_control_loop())
        self.assertTrue(self.client.stop_control_loop())
        # A stop on a client with no transport is honest about it: the state
        # stays DISCONNECTED rather than advertising a live STOPPED control path.
        self.assertIs(self.client.control_state, ControlState.DISCONNECTED)
        self.assertEqual(self.client._last_command, NEUTRAL_PWMS)

    def test_request_emergency_break_while_disconnected_only_latches(self):
        self.assertFalse(self.client.request_emergency_break())
        self.assertIs(self.client.control_state, ControlState.ESTOP)
        self.assertIsNone(self.client._control_thread)


class TestDashboardFeedback(unittest.TestCase):
    """A live TCP socket cannot stand in for advancing simulated output."""

    def setUp(self):
        self.client = SilDashboardClient()
        local, self.peer = socket.socketpair()
        self.addCleanup(self.peer.close)
        self.addCleanup(local.close)
        self.addCleanup(self.client.disconnect)
        self.transport = Mock(wraps=local)
        self.transport.connect = Mock()

    @staticmethod
    def status(tick=3400, pwm=1500, brake=0, mask=0):
        data = SIL_OUTPUT_STATUS_STRUCT.pack(*([pwm] * 8), brake, mask, tick)
        return pack_sil_can_frame(CAN_ID_SIL_OUTPUT_STATUS, data)

    def connect(self, initial):
        self.peer.sendall(initial)
        with (
            patch("sil_dashboard_client.socket.socket", return_value=self.transport),
            patch("sil_dashboard_client.SERVER_START_TIMEOUT_S", 0.75),
        ):
            return self.client.connect()

    def test_impossible_initial_snapshot_cannot_arm_the_worker(self):
        self.assertFalse(self.connect(self.status(pwm=0)))
        self.assertFalse(self.client.send_pwms([1700] * 8))
        self.transport.sendall.assert_not_called()
        self.assertIn("output", self.client.feedback_error.lower())

    def test_idle_socket_stops_the_worker_and_retires_the_connection(self):
        self.assertTrue(self.connect(self.status()))
        self.assertTrue(self.client.send_pwms([1700] * 8))
        self.assertTrue(self.client.send_solenoids(1))
        self.client.worker_thread.join(1.5)
        self.assertFalse(self.client.connected)
        self.assertFalse(self.client.worker_thread.is_alive())
        self.client._control_thread.join(1.0)
        self.assertFalse(self.client._control_thread.is_alive())
        self.transport.close.assert_called_once()
        self.assertEqual(self.client._last_command, NEUTRAL_PWMS)
        self.assertEqual(self.client.solenoid_mask, 0)
        self.assertFalse(self.client.estop_latched)
        self.assertFalse(self.client.emergency_break_tripped)
        self.assertFalse(self.client.send_solenoids(1))
        self.assertIn("output", self.client.feedback_error.lower())

    def test_duplicate_ticks_and_other_can_traffic_do_not_prolong_thrust(self):
        status = self.status()
        self.assertTrue(self.connect(status))
        first = self.client.output_status_received_monotonic
        self.assertTrue(self.client.send_pwms([1700] * 8))
        start = time.monotonic()
        while self.client.connected and time.monotonic() - start < 1.0:
            try:
                self.peer.sendall(status + pack_sil_can_frame(0x210, bytes(24)))
            except OSError:
                break
            time.sleep(0.02)
        self.client.worker_thread.join(0.15)
        self.assertFalse(self.client.connected)
        self.assertEqual(self.client.output_status_received_monotonic, first)
        self.assertIs(self.client.control_state, ControlState.DISCONNECTED)
        self.assertTrue(self.client.feedback_error)
        self.assertFalse(self.client.send_pwms([1700] * 8))

    def test_write_lock_rechecks_output_age_before_sending(self):
        self.client.sock = self.transport
        self.client.connected = True
        self.client.last_rx_monotonic[CAN_ID_SIL_OUTPUT_STATUS] = time.monotonic() - 2 * HEARTBEAT_TIMEOUT_S
        self.assertFalse(self.client.send_solenoids(1))
        self.transport.sendall.assert_not_called()
        self.assertFalse(self.client.connected)
        self.assertEqual(self.client.solenoid_mask, 0)

    def test_tick_wrap_is_progress_but_a_backward_jump_ends_the_session(self):
        self.assertTrue(self.connect(self.status(0xFFFFFFFA)))
        self.peer.sendall(self.status(4))
        deadline = time.monotonic() + HEARTBEAT_TIMEOUT_S
        while self.client.sim_time_ms != 4 and self.client.connected and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertEqual(self.client.sim_time_ms, 4)
        self.peer.sendall(self.status(2))
        self.client.worker_thread.join(0.75)
        self.assertFalse(self.client.connected)
        self.assertIn("clock", self.client.feedback_error.lower())


class TestSolenoidInterlock(unittest.TestCase):
    """
    The UI and CLI must refuse conflicting pairs before sending a command
    that would clear every solenoid, including those on unrelated valves.
    """

    def test_the_tool_and_the_client_share_one_interlock_rule(self):
        from tools.rov_can import protocol  # noqa: PLC0415 - only needed by this test

        self.assertIs(
            protocol.conflicting_solenoid_valve,
            sil_dashboard_client.conflicting_solenoid_valve,
            "one firmware rule, one implementation: a second copy would drift and "
            "the drift would be invisible",
        )

    def test_a_conflicting_mask_is_named_rather_than_silently_masked(self):
        # The internal index starts at zero. 0x007 conflicts on the first valve
        # even though the second valve also has a coil lit. 0x002 is legal.
        for mask, valve in ((0x007, 0), (0x003, 0), (0x00C, 1), (0x3FF, 0), (0x155, None), (0x002, None)):
            with self.subTest(mask=f"0x{mask:03X}"):
                self.assertEqual(
                    sil_dashboard_client.conflicting_solenoid_valve(mask),
                    valve,
                )

    def _armed_client(self):
        """A client that believes it is connected, with a real (unconnected) socket."""
        client = SilDashboardClient()
        client.connected = True
        client.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(client.disconnect)
        return client

    def test_send_solenoids_refuses_a_mask_that_energises_both_coils(self):
        client = self._armed_client()
        written = []
        client._send_frame = lambda *args, **kwargs: written.append(args[1])

        self.assertFalse(
            client.send_solenoids(0x007),
            "a mask the firmware rejects wholesale must not be reported as sent",
        )
        self.assertEqual(written, [], "the refusal has to come before the write")
        self.assertEqual(
            client.solenoid_mask,
            0x000,
            "a refused mask must not become the recorded command target; the board "
            "never applied it",
        )
        self.assertIn("both coils of valve 1", client.last_solenoid_refusal)
        self.assertIn("would clear all outputs", client.last_solenoid_refusal)

    def test_a_valid_mask_still_goes_out_unchanged(self):
        client = self._armed_client()
        written = []
        client._send_frame = lambda *args, **kwargs: written.append((args[1], args[2]))

        self.assertTrue(client.send_solenoids(0x0155))
        self.assertEqual([can_id for can_id, _ in written], [sil_dashboard_client.CAN_ID_SOLENOID_CMD])
        self.assertEqual(client.solenoid_mask, 0x155)
        self.assertIsNone(client.last_solenoid_refusal)


class TestDashboardControlAgainstServer(ServerBackedTestCase):
    """
    End-to-end control-path tests against the native SIL server.

    Skipped when the native binary has not been built; a skip is honest here,
    a silent pass would not be.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.server_exe = require_server_executable()

    def setUp(self) -> None:
        self.server = SilServerProcess(self.server_exe)
        self.server.start()
        self.addCleanup(self.server.stop)

        self.client = SilDashboardClient(port=self.server.port)
        self.assertTrue(self.client.connect(), "Dashboard client must reach the SIL server")
        self.addCleanup(self.client.stop_server_process)
        self.spy = ThrusterSendSpy(self.client)
        self.addCleanup(self.spy.restore)

    def test_busy_port_keeps_the_existing_session_and_the_new_clients_stop(self):
        other = SilDashboardClient(port=self.server.port)
        self.addCleanup(other.stop_server_process)
        other.request_emergency_break()
        self.assertFalse(other.start_server_process())
        self.assertTrue(other.estop_latched)
        self.assertIsNone(other.server_proc)
        tick = self.client.sim_time_ms
        self._wait_for(lambda: self.client.sim_time_ms > tick, 1.0, "the original client's next snapshot")
        self.assertTrue(self.client.connected)

    def test_an_offline_stop_survives_a_clear_brake_readback_on_reconnect(self):
        self.client.disconnect()
        self.assertFalse(self.client.request_emergency_break())
        self.assertTrue(self.client.connect())
        self.assertFalse(self.client.emergency_break_tripped)
        self.assertTrue(self.client.estop_latched)
        self.assertIs(self.client.control_state, ControlState.ESTOP)
        self.assertFalse(self.client.send_pwms([1600] * 8))
        self.assertFalse(self.client.send_solenoids(1))
        self.assertEqual(self.spy.count(), 0)

    def _wait_for(self, predicate, timeout_s: float, what: str) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.02)
        self.fail(f"Timed out after {timeout_s:.1f} s waiting for {what}; "
                  f"control_state={self.client.control_state}, "
                  f"actual_pwms={self.client.actual_pwms}, sim_time_ms={self.client.sim_time_ms}")

    def _wait_until_esc_armed(self) -> None:
        """Block until the board leaves its mandatory 3000 ms arming period."""
        self._wait_for(
            lambda: self.client.sim_time_ms >= ROV_ESC_ARMING_TIME_MS,
            timeout_s=ROV_ESC_ARMING_TIME_MS / 1000.0 / SIM_MS_PER_WALL_S + 6.0,
            what="the control board to finish ESC arming",
        )

    def _wait_for_neutral(self, timeout_s: float) -> None:
        self._wait_for(
            lambda: self.client.actual_pwms == NEUTRAL_PWMS,
            timeout_s=timeout_s,
            what="the board outputs to return to neutral",
        )

    def control_worker_diagnostics(self, thread: "threading.Thread") -> str:
        """
        Where the 20 Hz worker is, and what it is waiting on, read off the OS.

        A worker that outlives its join budget is one of a small number of
        things, and "the thread is still alive" does not distinguish any of them.
        The two that matter are *blocked inside the loop* (so the frame that
        blocked it is the answer) and *not being scheduled* (so no frame is the
        answer and the bug is elsewhere).  Only the live stack separates those,
        so the stack is captured here rather than argued about afterwards.

        The lock ownership probes are the other half.  ``self.lock`` is a plain
        :class:`threading.Lock` and exposes no ``_is_owned``, so ownership is
        probed by attempting a non-blocking acquire: if it succeeds, nobody held
        it and it is released again immediately.  That probe is not atomic with
        respect to the worker, so it can report "free" for a lock the worker
        holds for a microsecond -- it is evidence of a *long* hold, which is
        the only case that explains a multi-second stall.
        """
        if thread is None:
            return "  the client holds no control worker reference at all"
        ident = getattr(thread, "ident", None)
        lines = [
            f"  control worker diagnostics:",
            f"    thread                : name={thread.name!r} ident={ident} "
            f"daemon={thread.daemon}",
            f"    is_alive              : {thread.is_alive()}",
            f"    client._control_thread: {self.client._control_thread!r}",
            f"    stop_event is_set     : {self.client._control_stop.is_set()}",
            f"    control_state         : {self.client.control_state}",
            f"    connected             : {self.client.connected}",
            f"    self.lock             : "
            + ("HELD by some thread" if _lock_is_held(self.client.lock) else "free"),
            f"    _send_lock            : "
            + ("HELD by some thread" if _lock_is_held(self.client._send_lock) else "free"),
        ]
        frames = sys._current_frames()
        frame = frames.get(ident) if ident is not None else None
        if frame is None:
            lines.append("    >> the worker has no live frame: it is not runnable, "
                         "so it is NOT blocked in _control_loop. Look for whoever "
                         "starved or killed it.")
        else:
            lines.append("    >> the worker's live stack, innermost frame last:")
            for entry in traceback.extract_stack(frame):
                lines.append(f"      {entry.filename}:{entry.lineno} in {entry.name}")
        return "\n".join(lines)

    def live_control_workers(self) -> list:
        """
        Every live 20 Hz control worker in this process, found by the client's own
        thread name.

        ``client._control_thread`` is a single slot, and asserting on it asserts
        the wrong thing: ``connect()`` used to overwrite that slot with ``None``
        while the previous worker was still running, so the slot read "no worker"
        at the exact moment a worker was alive and still transmitting.  A stale
        reference reading clean is the failure this branch exists to remove, so
        the property here is "no control worker is alive", located by the name the
        client gives the thread rather than by the reference the client holds.

        The referenced thread is included too, so a worker that is alive but
        somehow unnamed is still caught.
        """
        candidates = {t for t in threading.enumerate() if t.name == sil_dashboard_client.CONTROL_THREAD_NAME}
        candidates.add(self.client._control_thread)
        return sorted(
            (t for t in candidates if t is not None and t.is_alive()),
            key=lambda t: t.name,
        )

    def assert_worker_stopped(self) -> None:
        """
        The 20 Hz control worker must be gone after a stop transition.

        The property asserted is "no control worker is alive", not "the reference
        I captured is dead"; see :meth:`live_control_workers`.  Those are different
        claims, the client can make the first true while the second is false, and
        only the first is the safety property -- a live worker keeps refreshing the
        firmware heartbeat behind a dashboard that believes it is parked.

        A *bounded wait*, not an instantaneous read.  The stop signal is observed
        by the worker thread, so its death is a moment in the future from the
        caller's point of view no matter how the join is written, and reading
        liveness in the same breath as the call races the scheduler.

        The budget is ``CONTROL_PERIOD_S`` and it is derived, not chosen.  It is
        the exact worst case the worker's own loop allows: the only wait in
        ``_control_loop`` is ``stop_event.wait(remaining)`` with
        ``remaining <= CONTROL_PERIOD_S``, and every other step is a non-blocking
        socket write or a short critical section, so a signalled worker must be
        gone within one control period.  This *replaces* an earlier
        ``2 x CONTROL_JOIN_TIMEOUT_S`` wait, which was 20x looser than the
        contract it was checking and so could only ever have been consumed by a
        real hang -- a tolerance rather than a bound.  The entry point
        (``disconnect``, ``request_stop``) has already spent its own join budget
        internally and returns no verdict, so the wait here is a second look at the
        same property, not a second chance at it.  A worker that outlives one
        control period still fails, and the message carries that worker's live
        stack, so the failure names where it is stuck and not merely that it is.
        """
        budget = sil_dashboard_client.CONTROL_PERIOD_S
        started = time.monotonic()
        while self.live_control_workers():
            if time.monotonic() - started >= budget:
                break
            time.sleep(0.005)
        elapsed = time.monotonic() - started
        live = self.live_control_workers()
        self.assertEqual(
            live,
            [],
            f"A 20 Hz control worker was still alive {elapsed * 1000:.1f} ms after the "
            f"stop transition, which is past the {budget * 1000:.0f} ms control period that "
            f"bounds how long a signalled worker can take to notice\n"
            f"{self.control_worker_diagnostics(live[0] if live else None)}",
        )

    def _wait_for_live_neutral_status(self, timeout_s: float) -> None:
        """Require a *fresh* neutral snapshot, not merely a stale neutral value."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self._wait_for(
                lambda: self.client.actual_pwms == NEUTRAL_PWMS
                and self.client.output_status_received_monotonic is not None
                and time.monotonic() - self.client.output_status_received_monotonic < 0.2,
                timeout_s=max(0.05, deadline - time.monotonic()),
                what="a fresh neutral output-status snapshot",
            )
            return

    def assert_output_status_is_live(self) -> None:
        """
        The 0x7FE snapshot must have arrived *recently*, not merely hold a value.

        ``actual_pwms`` is filled by the client's reader thread, so an assertion
        comparing it against an expected value is vacuous if telemetry has
        stopped: the last value received would still be sitting there, equal or
        not.  The existing per-test ``_wait_for(...)`` predicates establish
        liveness *before* they compare, but a test that sleeps and then compares
        -- ``test_pilot_command_entry_point_sustains_thrust`` does exactly that
        -- has to state the freshness requirement itself, or a dead telemetry
        path turns it into a test that passes when the vehicle is doing nothing.
        """
        received = self.client.output_status_received_monotonic
        age = None if received is None else time.monotonic() - received
        self.assertIsNotNone(
            received,
            "no 0x7FE output-status frame has been received at all, so every "
            "actual_pwms assertion in this test would be reading a default",
        )
        self.assertLess(
            age,
            0.2,
            f"the last 0x7FE snapshot is {age * 1000:.0f} ms old; telemetry has stopped, so "
            f"the comparison that follows would pass or fail on a stale value "
            f"(actual_pwms={self.client.actual_pwms})",
        )

    # ------------------------------------------------------------------
    # Sustained control
    # ------------------------------------------------------------------

    def test_command_is_resent_until_stop(self):
        """
        Invariant: a non-neutral command survives far longer than the firmware
        heartbeat window, then returns to neutral on an explicit stop.
        """
        self._wait_until_esc_armed()

        self.client.send_pwms([1650] * 8)
        self.assertTrue(self.client.start_control_loop(), "start_control_loop must be idempotent-True")
        self.assertIs(self.client.control_state, ControlState.RUNNING)

        # Let the 1 kHz slew ramp reach the commanded value.
        self._wait_for(
            lambda: max(self.client.actual_pwms) > NEUTRAL_US,
            timeout_s=2.0,
            what="the thruster outputs to leave neutral",
        )

        # Observe for longer than the 250 ms heartbeat window: a single-shot
        # command would already have decayed back to neutral by now.
        self._wait_for(
            lambda: self.client.actual_pwms == [1650] * 8,
            timeout_s=2.0,
            what="the outputs to reach the commanded 1650 us",
        )
        samples = []
        observation_deadline = time.monotonic() + 0.60
        while time.monotonic() < observation_deadline:
            samples.append(list(self.client.actual_pwms))
            time.sleep(0.02)
        self.assertTrue(samples, "the sustained observation window must not be empty")
        self.assertTrue(
            all(min(sample) > NEUTRAL_US for sample in samples),
            f"A single-shot command decays to neutral after the heartbeat deadline. "
            f"minimum observed channel was {min(min(s) for s in samples)} us",
        )
        self.assertEqual(self.client.actual_pwms, [1650] * 8)

        self.client.request_stop()
        self.assertIs(self.client.control_state, ControlState.STOPPED)
        self._wait_for_neutral(timeout_s=1.0)
        self.assertEqual(self.client.actual_pwms, NEUTRAL_PWMS)

    def test_control_worker_holds_20hz_over_a_two_second_window(self):
        """
        Invariant: the worker is paced by a monotonic deadline, not by a bare
        sleep, so the observed rate stays at 20 Hz and no gap ever reaches the
        250 ms firmware heartbeat window while the transport is loaded.

        A NON-neutral command is used deliberately: 20 Hz resend is only correct
        while the operator is actually commanding thrust.  An all-neutral
        command must stop the worker so the watchdog lapses, which
        ``test_all_neutral_command_arms_and_stops_the_worker`` pins.
        """
        window_s = 2.0
        with self.spy.inject_send_latency(0.004, 0.020):
            self.client.send_pwms([1600] * 8)
            self.assertTrue(self.client.start_control_loop())
            self.assertIs(self.client.control_state, ControlState.RUNNING)

            # Discard the immediate command and the worker's first tick.
            self.assertTrue(self.spy.wait_for_count(3, timeout_s=1.0))
            start = self.spy.snapshot()[0][-1]
            time.sleep(window_s)

        times, _ = self.spy.snapshot()
        observed = [t for t in times if start < t <= start + window_s + CONTROL_PERIOD_S]
        gaps = [b - a for a, b in zip([start] + observed, observed)]

        with self.spy.lock:
            delays = self.spy.injected_delays.copy()
        latency_detail = (
            f"Injected 4/20 ms waits took up to {max(delays, default=0) * 1000:.1f} ms. "
            f"{sum(d > CONTROL_PERIOD_S for d in delays)} of {len(delays)} exceeded a control period."
        )
        self.assertGreaterEqual(
            len(observed), int(window_s * 20 * 0.8),
            f"Worker must sustain ~20 Hz; only {len(observed)} frames in {window_s} s. {latency_detail} gaps={[round(g, 4) for g in gaps]}",
        )
        self.assertLessEqual(
            len(observed), int(window_s * 20 * 1.2) + 2,
            f"Worker must not over-send; {len(observed)} frames in {window_s} s. {latency_detail} gaps={[round(g, 4) for g in gaps]}",
        )
        self.assertLessEqual(
            max(gaps), HEARTBEAT_TIMEOUT_S,
            f"Every gap must stay inside the {HEARTBEAT_TIMEOUT_S * 1000:.0f} ms firmware "
            f"heartbeat window; worst gap was {max(gaps) * 1000:.1f} ms. "
            f"gaps={[round(g, 4) for g in gaps]}",
        )
        mean_gap = sum(gaps) / len(gaps)
        # Semantic bound first, then the tight band.  Mean gap is the number the
        # firmware actually cares about: the watchdog compares the newest command
        # timestamp against now, so the mean is the margin that keeps a healthy
        # heartbeat alive with twice the timeout to spare.  The tight band then
        # says the same thing precisely and catches per-iteration drift the mean
        # would average away.
        self.assertLess(
            mean_gap, SEMANTIC_MEAN_GAP_MAX_S,
            f"Mean gap {mean_gap * 1000:.1f} ms must fit inside the "
            f"{HEARTBEAT_TIMEOUT_S * 1000:.0f} ms firmware watchdog budget with margin "
            f"(limit {SEMANTIC_MEAN_GAP_MAX_S * 1000:.0f} ms), so a single slow tick "
            f"cannot expire the heartbeat. gaps={[round(g, 4) for g in gaps]}",
        )
        self.assertAlmostEqual(
            mean_gap, CONTROL_PERIOD_S, delta=0.006,
            msg=(f"Mean gap drifted to {mean_gap * 1000:.2f} ms instead of "
                 f"{CONTROL_PERIOD_S * 1000:.0f} ms. {latency_detail} gaps={[round(g, 4) for g in gaps]}"),
        )

    def test_all_neutral_command_arms_and_stops_the_worker(self):
        """
        Invariant: an all-neutral command is the operator's All Stop. It must
        leave the control path ARMED with no worker, and it must stop emitting
        frames so the firmware heartbeat lapses.

        This is the safety ruling, not a cosmetic one.  ``node2_force_neutral()``
        calls ``bsp_solenoid_set(0)`` and is invoked on ``heartbeat_lost``
        (nodes/node2_control_board/Core/Src/app.c), so the heartbeat is the
        only thing that releases the solenoids.  A 20 Hz resend of a neutral
        command would refresh that heartbeat forever and hold every solenoid
        energized behind a dashboard that claims to be running.
        """
        self.client.send_pwms([1650] * 8)
        self.assertIs(self.client.control_state, ControlState.RUNNING)
        self.assertIsNotNone(self.client._control_thread)
        self.assertTrue(self.client._control_thread.is_alive())
        self.assertTrue(self.spy.wait_for_count(1, timeout_s=1.0))
        # Let the worker prove it really is transmitting at 20 Hz.
        self.assertTrue(self.spy.wait_for_count(6, timeout_s=1.0))

        self.assertTrue(self.client.send_pwms(NEUTRAL_PWMS))

        self.assertIs(
            self.client.control_state, ControlState.ARMED,
            "An all-neutral command must ARM, not RUN: a running worker would keep "
            "refreshing the firmware heartbeat and never release the solenoids",
        )
        self.assertIsNone(self.client._control_thread, "The 20 Hz worker must be stopped by All Stop")
        self.assertEqual(self.client._last_command, NEUTRAL_PWMS)

        # The only frame this may put on the wire is the one confirming neutral
        # inside stop_control_loop; after that the worker must be silent so the
        # watchdog can lapse. 0.20 s is four control periods.
        self.assertTrue(
            self.spy.quiet_for(0.20),
            "A neutral command must stop the 20 Hz cadence so the firmware heartbeat "
            "lapses and node2_force_neutral() releases the solenoids",
        )
        _, payloads = self.spy.snapshot()
        self.assertEqual(payloads[-1], NEUTRAL_PWMS, "The last frame on the wire must be neutral")

        # ARMED is not terminal: a new non-neutral command re-arms RUNNING.
        self.assertTrue(self.client.send_pwms([1600] * 8))
        self.assertIs(self.client.control_state, ControlState.RUNNING)
        self.assertIsNotNone(self.client._control_thread)
        self.assertTrue(self.client._control_thread.is_alive())

    def test_all_neutral_pilot_command_also_stops_the_worker(self):
        """
        Invariant: the same ruling holds for the pilot adapter. Centering the
        stick maps to all-neutral, so it must stop the worker exactly as the
        explicit All Stop button does.
        """
        self.client.send_surface_pilot_command(0.5, 0.0, 0.0, 0.0)
        self.assertIs(self.client.control_state, ControlState.RUNNING)
        self.assertIsNotNone(self.client._control_thread)
        self.assertTrue(self.client._control_thread.is_alive())

        self.client.send_surface_pilot_command(0.0, 0.0, 0.0, 0.0)
        self.assertEqual(self.client.pwms, NEUTRAL_PWMS)
        self.assertIs(
            self.client.control_state, ControlState.ARMED,
            "Centering the pilot stick must ARM and stop the worker, not keep "
            "refreshing the firmware heartbeat",
        )
        self.assertIsNone(self.client._control_thread)
        self.assertTrue(self.spy.quiet_for(0.20), "A centered stick must silence the 20 Hz cadence")

    def test_start_control_loop_is_idempotent(self):
        """Invariant: a second start call must not spawn a second worker."""
        self.client.send_pwms([1650] * 8)
        first = self.client._control_thread
        self.assertIsNotNone(first)
        self.assertTrue(first.is_alive())

        self.assertTrue(self.client.start_control_loop())
        self.assertIs(self.client._control_thread, first, "start_control_loop must reuse the running worker")

        baseline = threading.active_count()
        for _ in range(5):
            self.assertTrue(self.client.start_control_loop())
        self.assertLessEqual(
            threading.active_count(), baseline,
            "Repeated start_control_loop calls must not create new threads",
        )

        # A doubled worker would transmit at 40 Hz; confirm the rate is still 20.
        self.assertTrue(self.spy.wait_for_count(1, timeout_s=1.0))
        start = self.spy.snapshot()[0][-1]
        time.sleep(1.0)
        times, _ = self.spy.snapshot()
        observed = [t for t in times if start < t <= start + 1.05]
        self.assertLessEqual(len(observed), 24, f"A duplicate worker doubled the send rate: {len(observed)} frames in 1 s")

    def test_pilot_command_entry_point_sustains_thrust(self):
        """
        Invariant: the Streamlit pilot adapter still works as a deadman
        command source rather than a one-shot.
        """
        self._wait_until_esc_armed()
        self.client.send_surface_pilot_command(0.5, 0.0, 0.0, 0.0)
        self.assertIs(self.client.control_state, ControlState.RUNNING)
        self.assertTrue(all(PWM_MIN_US <= pwm <= PWM_MAX_US for pwm in self.client.pwms))

        self._wait_for(
            lambda: max(self.client.actual_pwms) > NEUTRAL_US,
            timeout_s=2.0,
            what="the pilot command to reach the board",
        )
        self._wait_for(
            lambda: self.client.actual_pwms == self.client.pwms,
            timeout_s=2.0,
            what="the outputs to match the pilot allocation",
        )
        time.sleep(0.40)  # > 250 ms heartbeat window
        # Freshness first.  ``actual_pwms`` is filled by the client's reader
        # thread, so after a bare sleep the comparison below could be reading a
        # value that arrived before the sleep started -- and would then pass
        # vacuously on a host where telemetry had stopped.  Stating the
        # requirement makes the check fail loudly instead.
        self.assert_output_status_is_live()
        self.assertEqual(
            self.client.actual_pwms, self.client.pwms,
            "The pilot command must persist past the 250 ms heartbeat window",
        )

    # ------------------------------------------------------------------
    # Fail-safe transitions
    # ------------------------------------------------------------------

    def test_socket_error_in_the_worker_forces_neutral_and_stops_transmitting(self):
        """
        Invariant: a transport error stops transmission immediately. The
        firmware watchdog, not a neutral frame this process can no longer send,
        is what guarantees the outputs go neutral.
        """
        self._wait_until_esc_armed()
        self.client.send_pwms([1650] * 8)
        self._wait_for(
            lambda: max(self.client.actual_pwms) > NEUTRAL_US,
            timeout_s=2.0,
            what="the thruster outputs to leave neutral",
        )

        original = self.client._send_thruster_frame
        boom = {"count": 0}

        def failing(_pwms):
            boom["count"] += 1
            raise OSError("simulated transport failure")

        self.client._send_thruster_frame = failing
        try:
            self.assertTrue(self.spy.wait_for_count(1, timeout_s=1.0))
            self._wait_for(
                lambda: self.client.control_state is ControlState.DISCONNECTED,
                timeout_s=1.0,
                what="the worker to fault and drop the transport",
            )
        finally:
            self.client._send_thruster_frame = original

        self.assertFalse(self.client.connected, "A transport error must mark the client disconnected")
        self.assertEqual(self.client._last_command, NEUTRAL_PWMS, "The worker command must be forced neutral")
        self.assert_worker_stopped()
        # The OSError path deliberately skips the neutral frame: the socket is
        # already gone, so the worker must not retry against a dead transport.
        # Bringing the outputs back to neutral is the firmware watchdog's job.
        self.assertEqual(boom["count"], 1, "Exactly one failed send, no retry storm")
        self.assertTrue(
            self.spy.quiet_for(0.30),
            "A faulted worker must stop transmitting instead of retrying a dead socket",
        )

    def test_unexpected_worker_exception_forces_neutral(self):
        """Invariant: a non-OSError worker fault still drives outputs to neutral."""
        self._wait_until_esc_armed()
        self.client.send_pwms([1650] * 8)
        self._wait_for(
            lambda: max(self.client.actual_pwms) > NEUTRAL_US,
            timeout_s=2.0,
            what="the thruster outputs to leave neutral",
        )

        original = self.client._send_thruster_frame
        sent = {"n": 0}

        def flaky(_pwms):
            sent["n"] += 1
            if sent["n"] == 2:
                raise RuntimeError("simulated worker fault")
            return original(_pwms)

        self.client._send_thruster_frame = flaky
        self._wait_for(
            lambda: self.client.control_state is ControlState.STOPPED,
            timeout_s=1.0,
            what="the worker to fault into STOPPED",
        )
        self.client._send_thruster_frame = original

        self.assertTrue(self.client.connected, "A worker bug is not a transport failure")
        self.assert_worker_stopped()
        _, payloads = self.spy.snapshot()
        self.assertTrue(
            payloads[-1] == NEUTRAL_PWMS,
            f"An unexpected worker fault must emit a neutral frame; last sent was {payloads[-1]}",
        )
        self._wait_for_neutral(timeout_s=1.0)
        self.assertEqual(self.client.actual_pwms, NEUTRAL_PWMS)

    def test_disconnect_stops_transmission_and_the_watchdog_drops_to_neutral(self):
        """
        Invariant: after an explicit disconnect the worker stops transmitting,
        and the firmware heartbeat watchdog forces neutral on the first step past 250 ms.

        The reconnect is asserted exactly once, with no retry and no tolerance.
        That is not caution about flakiness, it is the point: a retry would turn
        a real defect into a green run, which is the entire class of failure this
        suite exists to eliminate.  ``SilDashboardClient.connect()`` returns
        False only when the blocking ``s.connect()`` raises ``OSError``, and a
        blocking connect to a live listener succeeds through the kernel's accept
        backlog whether or not the server has called ``accept()`` yet.  So a
        False here is not "the server had not got round to it" -- it means
        nothing was listening on that port at all.

        Which of the two things broke is therefore not a matter of inference, and
        this test does not infer it.  It reads both facts off the OS and says
        which: ``Popen.poll()`` for "is the engine process still alive", a
        bind-probe for "does anything still own the port", and the engine's own
        captured stdout/stderr for what it thought happened.  Those three go into
        the failure message, and ``ServerBackedTestCase`` repeats them on every
        other assertion in this class, so the next failure answers its own
        question instead of arriving as a bare ``False is not true``.
        """
        self._wait_until_esc_armed()
        self.client.send_pwms([1650] * 8)
        self._wait_for(
            lambda: self.client.actual_pwms == [1650] * 8,
            timeout_s=2.0,
            what="the outputs to reach 1650 us",
        )
        # Precondition, stated rather than assumed: the engine is up and owns the
        # port before the disconnect under test, so a later "nothing is
        # listening" is something that happened during the test.
        self.assertTrue(
            self.server.is_running,
            f"precondition: the engine was already gone before the disconnect under "
            f"test.\n{self.server.failure_report()}",
        )

        self.client.disconnect()
        self.assertIs(self.client.control_state, ControlState.DISCONNECTED)
        self.assert_worker_stopped()
        self.assertTrue(
            self.spy.quiet_for(0.30),
            "No thruster frame may be transmitted after the transport is disconnected",
        )

        # Reconnect (which the operator does with the engine restart button) and
        # read back the board: the watchdog, not the dashboard, neutralized it.
        reconnected = self.client.connect()
        if not reconnected:
            # Name the two possibilities separately.  They are different bugs
            # with different fixes, and collapsing them is what made the
            # original Linux failure undiagnosable.
            engine_gone = not self.server.is_running
            port_free = not self.server.port_is_bound()
            if engine_gone:
                cause = (
                    "The SIL engine PROCESS DIED while this test held no client. The "
                    "dashboard's connect() was refused because nothing was listening, "
                    "not because the reconnect raced. Read the exit status and the "
                    "server's own output below for the cause."
                )
            elif port_free:
                cause = (
                    "The engine process is still alive but has RELEASED the port, so the "
                    "connect() was refused by the OS. That is a different defect from a "
                    "dead process and from a connect that raced; the engine's own output "
                    "below should say whether it tore its listener down."
                )
            else:
                cause = (
                    "The engine process is ALIVE and still owns the port, yet the "
                    "client's connect() raised OSError. The refusal came from the "
                    "client or the socket layer, not from the simulator, and the engine "
                    "output below is unlikely to explain it."
                )
            self.fail(
                f"connect() after an explicit disconnect returned False.\n{cause}\n"
                f"{self.server.failure_report()}"
            )
        self.assertTrue(
            reconnected,
            "connect() after an explicit disconnect returned False; see the engine "
            "diagnostics appended to this message",
        )
        self.assertIs(self.client.control_state, ControlState.ARMED)
        self._wait_for_neutral(timeout_s=2.0)
        self._wait_for_live_neutral_status(timeout_s=2.0)
        self.assertEqual(self.client.actual_pwms, NEUTRAL_PWMS)

    def test_stop_control_loop_never_sends_after_the_socket_is_closed(self):
        """Invariant: idempotent stop on a dead transport raises nothing and sends nothing."""
        self.client.send_pwms([1650] * 8)
        self.client.sock.close()
        self.client.sock = None
        self.client.connected = False

        self.assertTrue(self.client.stop_control_loop())
        self.assertTrue(self.client.stop_control_loop())
        self.assertIs(self.client.control_state, ControlState.DISCONNECTED)
        self.assertEqual(self.client._last_command, NEUTRAL_PWMS)
        _, payloads = self.spy.snapshot()
        self.assertEqual(payloads[-1], [1650] * 8, "No neutral frame may be attempted on a dead socket")

    def test_request_stop_is_idempotent_and_idle_safe(self):
        """Invariant: repeated stops keep the outputs neutral and transmit nothing new."""
        self._wait_until_esc_armed()
        self.client.send_pwms([1650] * 8)
        self._wait_for(
            lambda: self.client.actual_pwms == [1650] * 8,
            timeout_s=2.0,
            what="the outputs to reach 1650 us",
        )

        self.client.request_stop()
        self.assertIs(self.client.control_state, ControlState.STOPPED)
        self._wait_for_neutral(timeout_s=1.0)
        self.assert_worker_stopped()

        # Each explicit stop may re-assert one neutral frame, but once the
        # worker is joined nothing may keep the 20 Hz cadence alive.
        for _ in range(5):
            self.assertTrue(self.client.request_stop())
        self.assertIs(self.client.control_state, ControlState.STOPPED)
        self.assertTrue(
            self.spy.quiet_for(0.30),
            "A stopped worker must not keep transmitting neutral frames",
        )

    # ------------------------------------------------------------------
    # Emergency break
    # ------------------------------------------------------------------

    def test_firmware_efuse_trip_stops_the_dashboard_worker(self):
        self._wait_until_esc_armed()
        self.assertTrue(self.client.send_pwms([1600] * 8))
        self._wait_for(lambda: self.client.actual_pwms == [1600] * 8, 2.0, "simulated thrust")
        self.assertTrue(self.client.send_solenoids(1))
        self._wait_for(lambda: self.client.actual_solenoid_mask == 1, 2.0, "simulated coil")
        # Inject the slab's alert on this private engine without invoking the UI stop.
        self.client._send_frame("Core -> STM32", 0x005, bytes.fromhex("ef01010000000000"), "eFuse test")
        self._wait_for(lambda: self.client.emergency_break_tripped and self.client.estop_latched,
                       2.0, "brake readback and client inhibition")
        self.assert_worker_stopped()
        self._wait_for_neutral(2.0)
        self.assertEqual(self.client.actual_solenoid_mask, 0)
        self.assertFalse(self.client.send_solenoids(1))
        self.assertFalse(self.client.send_pwms([1700] * 8))
        self.assertTrue(self.spy.quiet_for(0.30))

    def test_emergency_break_latches_and_blocks_further_commands(self):
        """
        Invariant: the authorized 0xAA 0x55 signature trips the board, the state
        latches in ESTOP, and no later command can resume thrust.
        """
        self._wait_until_esc_armed()
        self.client.send_pwms([1650] * 8)
        self._wait_for(
            lambda: self.client.actual_pwms == [1650] * 8,
            timeout_s=2.0,
            what="the outputs to reach 1650 us",
        )

        self.assertTrue(self.client.trigger_emergency_break())
        self.assertIs(self.client.control_state, ControlState.ESTOP)
        self.assert_worker_stopped()

        # The firmware only latches on the 0xAA 0x55 signature, so a tripped
        # brake is proof the authorized frame really reached native C.
        self._wait_for(
            lambda: self.client.emergency_break_tripped,
            timeout_s=2.0,
            what="the board to latch the emergency brake",
        )
        self._wait_for_neutral(timeout_s=2.0)

        signature_records = [
            record
            for record in list(self.client.packet_log)
            if record.name == "EMERGENCY_BREAK" and record.direction == "Core -> STM32"
        ]
        self.assertTrue(signature_records, "The authorized emergency frame must appear in the packet log")
        self.assertTrue(
            signature_records[-1].hex_data.startswith("AA 55 01"),
            f"Emergency frame must be 0xAA 0x55 0x01; logged {signature_records[-1].hex_data}",
        )

        # Latched: nothing the operator does may resume thrust.
        baseline = self.spy.count()
        displayed_before = list(self.client.pwms)
        self.assertFalse(self.client.send_pwms([1800] * 8), "send_pwms must refuse while ESTOP is latched")
        self.assertFalse(self.client.start_control_loop(), "start_control_loop must refuse while latched")
        self.client.send_surface_pilot_command(1.0, 0.0, 0.0, 0.0)
        self.assertIs(self.client.control_state, ControlState.ESTOP, "ESTOP must not clear silently")
        self.assertEqual(self.client._last_command, NEUTRAL_PWMS)
        self.assertEqual(
            self.client.pwms, displayed_before,
            "A command refused while ESTOP is latched must be a complete no-op",
        )
        self.assertTrue(
            self.spy.quiet_for(0.30),
            "No thruster frame may be transmitted while ESTOP is latched",
        )
        self.assertGreaterEqual(self.spy.count(), baseline)
        self.assertEqual(self.client.actual_pwms, NEUTRAL_PWMS)

        # The server continues to run after the TCP session ends.
        self.client.disconnect()
        self.assertTrue(self.client.connect())
        self.assertTrue(self.client.emergency_break_tripped)
        self.assertIs(self.client.control_state, ControlState.ESTOP)
        self.assertFalse(self.client.send_pwms([1600] * 8))
        self.assertFalse(self.client.send_solenoids(1))
        self.assertTrue(self.spy.quiet_for(0.1))
        self.assert_worker_stopped()

    def test_stop_after_emergency_break_cannot_downgrade_the_estop_latch(self):
        """
        Invariant: the ESTOP latch outranks every later stop transition.

        ``_transition_stopped`` is the single shared exit path, so an explicit
        ``request_stop()`` issued *after* an emergency break runs the same code
        as a worker fault would.  If the latch-preserving guard were dropped, a
        post-E-stop stop or socket error would rewrite ``control_state`` to
        STOPPED and the dashboard would present a tripped emergency break as a
        routine, already-handled stop.  That is the "looks safe again" failure,
        and it is why this is asserted directly rather than only incidentally.
        """
        self._wait_until_esc_armed()
        self.client.send_pwms([1650] * 8)
        self._wait_for(
            lambda: self.client.actual_pwms == [1650] * 8,
            timeout_s=2.0,
            what="the outputs to reach 1650 us",
        )

        self.assertTrue(self.client.trigger_emergency_break())
        self.assertIs(self.client.control_state, ControlState.ESTOP)
        self._wait_for(
            lambda: self.client.emergency_break_tripped,
            timeout_s=2.0,
            what="the board to latch the emergency brake",
        )
        frames_at_estop = self.spy.count()

        # The dangerous ordering: a stop arriving after the latch.
        self.assertTrue(self.client.request_stop())
        self.assertIs(
            self.client.control_state, ControlState.ESTOP,
            "An explicit stop after an emergency break must not downgrade ESTOP; "
            "otherwise a tripped brake is presented as a routine handled stop",
        )

        # stop_control_loop still does its job: one neutral frame, worker joined.
        self.assertEqual(self.client._last_command, NEUTRAL_PWMS)
        self.assert_worker_stopped()
        _, payloads = self.spy.snapshot()
        self.assertEqual(payloads[frames_at_estop:], [NEUTRAL_PWMS], "A post-E-stop stop may only re-assert neutral")
        self.assertTrue(
            all(p == NEUTRAL_PWMS for p in payloads[frames_at_estop:]),
            "No non-neutral frame may be emitted after the ESTOP latch",
        )

        # And the latch is still fully in force.
        self.assertFalse(self.client.start_control_loop())
        self.assertFalse(self.client.send_pwms([1700] * 8))
        self.assertIs(self.client.control_state, ControlState.ESTOP)
        self.assertTrue(self.spy.quiet_for(0.20))
        self._wait_for_neutral(timeout_s=1.0)

    # ------------------------------------------------------------------
    # Reconnect while a worker is still running
    # ------------------------------------------------------------------

    def _park_the_worker_inside_a_send(self, park_s: float) -> threading.Event:
        """
        Hold the 20 Hz worker inside its socket write until released.

        Returns the event that is set once the worker is parked, so the caller can
        act while the worker provably cannot re-check the control state.  Only the
        worker blocks: the test thread's own send has to go through, which is how
        the park is armed in the first place.
        """
        parked = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        original = self.client._send_thruster_frame

        def parked_send(pwms):
            if threading.current_thread().name == sil_dashboard_client.CONTROL_THREAD_NAME:
                parked.set()
                release.wait(park_s)
            return original(pwms)

        self.client._send_thruster_frame = parked_send
        self.addCleanup(setattr, self.client, "_send_thruster_frame", original)
        return parked

    def test_a_reconnect_while_a_worker_is_running_does_not_orphan_it(self):
        """
        Invariant: a new transport never inherits the previous one's worker.

        The 20 Hz worker watches the stop event it was *handed*, and
        ``connect()`` installs a fresh one.  The rx thread can end on its own for
        any reason -- ``_rx_loop`` sets ``connected = False`` on every exit path,
        including a socket error -- and the worker does not watch that, so it keeps
        running.  A reconnect in that state used to overwrite ``_control_stop``
        with a new ``Event`` and set ``_control_thread = None`` while the worker was
        still alive, which left it holding a thread object nobody referenced and
        waiting on an event nothing could set.  It could not be joined, it could
        not be signalled, and it went on pushing its held command onto the new
        transport while the client reported ``ARMED`` with a neutral
        ``_last_command``.

        That is a stale reference reading as a clean state, and it is invisible to
        an assertion about ``_control_thread`` -- which is exactly why the helper
        asserts on the live workers by name instead.  The worker is parked inside
        its write so the state is deterministic rather than a race: without the
        park it would usually notice ``ARMED`` and exit on its own within one
        50 ms tick, and the test would pass against the broken code for the wrong
        reason.
        """
        self._wait_until_esc_armed()
        parked = self._park_the_worker_inside_a_send(park_s=CONTROL_PERIOD_S * 5)

        self.client.send_pwms([1650] * 8)
        self.assertTrue(
            parked.wait(1.0),
            "the worker never entered a send, so nothing is parked and this test "
            "would prove nothing",
        )

        # Precondition: a worker is alive and mid-write.
        self.assertEqual(
            len(self.live_control_workers()),
            1,
            "exactly one worker should be running before the reconnect",
        )

        # The rx thread ends on its own. This is the real-world trigger: a socket
        # error inside _rx_loop, with no operator action at all.
        self.client.running = False
        self._wait_for(
            lambda: not self.client.connected,
            timeout_s=2.0,
            what="the rx thread to notice it has no transport",
        )
        self.assertEqual(
            len(self.live_control_workers()),
            1,
            "losing the rx thread must not stop the worker; that is what makes a "
            "reconnect able to orphan one",
        )

        self.assertTrue(
            self.client.connect(),
            "the reconnect under test must succeed; a refusal here is a different bug",
        )

        self.assertEqual(
            self.live_control_workers(),
            [],
            "connect() replaced the worker's stop event and cleared its thread "
            "reference while the worker was still running, so the worker is now "
            "unjoinable and unsignalable and is still transmitting the command it "
            "was holding onto the new transport. The client reports "
            f"control_state={self.client.control_state} and "
            f"_last_command={self.client._last_command}, both of which look clean.",
        )
        self.assertIsNone(
            self.client._control_thread,
            "sanity: the fix must leave no reference behind either",
        )
        self.assertEqual(
            self.client._last_command,
            NEUTRAL_PWMS,
            "a new transport hands the control path back neutral",
        )

    def test_the_reconnected_client_refuses_to_push_the_old_command_onto_the_new_transport(self):
        """
        The consequence of the orphan, stated separately because it is the part
        that reaches the vehicle: an orphan keeps resending at 20 Hz, which both
        holds a stale non-neutral command on the wire and keeps refreshing the
        firmware heartbeat behind a dashboard that says it is parked.
        """
        self._wait_until_esc_armed()
        parked = self._park_the_worker_inside_a_send(park_s=CONTROL_PERIOD_S * 5)

        self.client.send_pwms([1650] * 8)
        self.assertTrue(parked.wait(1.0), "the worker never entered a send")

        self.client.running = False
        self._wait_for(
            lambda: not self.client.connected,
            timeout_s=2.0,
            what="the rx thread to notice it has no transport",
        )
        self.assertTrue(self.client.connect())

        # Everything the reconnect itself transmitted, from here on.
        baseline = self.spy.count()
        self.assertTrue(
            self.spy.quiet_for(CONTROL_PERIOD_S * 6),
            "a worker orphaned by the reconnect went on transmitting after it: the "
            f"new transport received {self.spy.count() - baseline} frame(s) while the "
            f"client reported control_state={self.client.control_state} and a neutral "
            f"_last_command",
        )
        _, payloads = self.spy.snapshot()
        self.assertTrue(
            all(p == NEUTRAL_PWMS for p in payloads[baseline:]),
            "no non-neutral frame may appear on a freshly reconnected transport "
            f"unless the operator asked for one; saw {payloads[baseline:]}",
        )


class TestDashboardEngineRestart(ServerBackedTestCase):
    """
    The engine-restart disarm path, driven through the real production code.

    Separate from ``TestDashboardControlAgainstServer`` because this class lets
    the client own the SIL server process itself (via
    ``start_server_process()``) instead of sharing one started by
    ``SilServerProcess``. Two servers cannot bind the same port, so the two
    fixtures are mutually exclusive.

    It still gets the shared failure diagnostics: ``ServerBackedTestCase`` falls
    back to the client's own ``c_stdout_log`` when there is no fixture-owned
    engine, so a failure here reports the engine's captured output too.
    """

    @classmethod
    def setUpClass(cls) -> None:
        require_server_executable()

    def setUp(self) -> None:
        self.client = SilDashboardClient(port=free_tcp_port())
        self.addCleanup(self.client.stop_server_process)
        self.assertTrue(
            self.client.start_server_process(),
            "start_server_process() must launch the real sil_bridge_server",
        )
        self._connect()

    def _connect(self) -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if self.client.connect():
                return
            time.sleep(0.05)
        self.fail("The client never connected to the engine it started")

    def test_engine_restart_clears_the_estop_latch(self):
        """
        The child must confirm its own listener before an explicit start
        releases the old latch. The subsequent connection separately waits
        for an output snapshot.
        """
        self.assertTrue(self.client.trigger_emergency_break())
        self.assertIs(self.client.control_state, ControlState.ESTOP)
        self.assertFalse(
            self.client.send_pwms([1650] * 8),
            "A latched ESTOP must refuse commands before the restart",
        )
        self.assertTrue(
            self.client._estop_latched,
            "request_emergency_break() must set the latch",
        )

        # Exactly what the "Restart Engine" button does.
        self.client.stop_server_process()
        self.assertIs(
            self.client.control_state, ControlState.DISCONNECTED,
            "stop_server_process() disconnects but must NOT clear the latch",
        )
        self.assertTrue(
            self.client._estop_latched,
            "stop_server_process() must leave the ESTOP latch in place",
        )

        self.assertTrue(
            self.client.start_server_process(),
            "Restarting the engine must launch a new sil_bridge_server",
        )
        self.assertFalse(
            self.client._estop_latched,
            "start_server_process() is the operator's explicit restart and must "
            "clear the ESTOP latch by itself, before any reconnect",
        )

        self._connect()
        self.assertIs(self.client.control_state, ControlState.ARMED)
        self.assertTrue(
            self.client.send_pwms([1650] * 8),
            "After an engine restart the control path must accept commands again",
        )
        self.assertIs(self.client.control_state, ControlState.RUNNING)

    def test_engine_restart_is_required_to_rearm_after_estop(self):
        """
        Invariant: while the engine keeps running the latch holds, so a stop and
        reconnect without a restart does not silently hand thrust back.
        """
        self.assertTrue(self.client.trigger_emergency_break())
        self.assertIs(self.client.control_state, ControlState.ESTOP)

        self.client.disconnect()
        self.assertIs(self.client.control_state, ControlState.DISCONNECTED)
        self.assertTrue(
            self.client._estop_latched,
            "A bare disconnect must not clear the ESTOP latch; the operator has to "
            "restart the engine",
        )

    def test_explicit_restart_connects_to_a_different_child_with_a_fresh_snapshot(self):
        old = self.client.server_proc
        self.assertTrue(self.client.request_emergency_break())
        self.assertTrue(self.client.restart_engine(settle_s=0.0))
        self.assertIsNot(self.client.server_proc, old)
        self.assertIsNotNone(old.poll())
        self.assertFalse(self.client.estop_latched)
        self.assertFalse(self.client.emergency_break_tripped)
        self.assertIsNotNone(self.client.output_status_received_monotonic)
        self.assertIs(self.client.control_state, ControlState.ARMED)
        self.assertTrue(self.client.send_pwms(NEUTRAL_PWMS))


# --------------------------------------------------------------------------
# The failure diagnostics themselves
# --------------------------------------------------------------------------
#
# The reconnect test above can only answer "did the engine die, or did the
# connect race?" if the fixture it reports through actually works.  These tests
# are that proof, and they need no engine binary: a stand-in child that binds a
# socket and prints a banner exercises exactly the capture path, and an inner
# TestCase with a deliberately failing method exercises exactly the reporting
# path.  Without them a regression in the diagnostics would stay invisible until
# the next real engine failure -- which is precisely when it is most expensive.


class TestEngineFailureDiagnostics(unittest.TestCase):
    """
    The fixture must capture the engine's output, and keep it after teardown.

    Driven against the real ``sil_bridge_server`` rather than a stand-in, because
    the strings these assertions look for are the engine's own banner and
    connection messages -- the exact text a failure report has to carry.  A
    synthetic child would prove the pipe works without proving the useful thing.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.server_exe = require_server_executable()

    def setUp(self) -> None:
        self.server = SilServerProcess(self.server_exe)
        self.addCleanup(self.server.stop)

    def test_the_engines_own_output_is_captured_rather_than_discarded(self):
        """
        Invariant: what the engine printed is reachable after it has spoken.

        The whole point of the change.  ``SilServerProcess`` used to launch with
        ``stdout=DEVNULL``, so the engine's startup banner, its
        "Client disconnected, waiting for reconnection..." line, and any bind or
        crash message were produced and thrown away, and a failure left no
        evidence at all.
        """
        self.server.start()
        self.assertTrue(self.server.is_running)
        output = self.server.server_output()
        self.assertIn(
            "Software-in-the-Loop (SIL) Multi-Node Bus Server Active",
            output,
            "the engine's own stdout must be captured, not sent to DEVNULL",
        )
        self.assertIn(
            f"127.0.0.1:{self.server.port}",
            output,
            "the banner must name the port the fixture chose, so a report can be "
            "matched to the engine it came from",
        )

    def test_captured_output_survives_the_fixtures_own_teardown(self):
        """
        Invariant: teardown cannot destroy the evidence it is asked to preserve.

        A diagnostic that only works while the fixture is alive is nearly
        useless: a failure is reported after the context manager has exited, and
        an ``addCleanup``-ordered ``stop()`` removes the log file.  So the
        content is read out and retained before the file goes, and
        ``server_output()`` keeps answering from memory.
        """
        self.server.start()
        self.assertIn("Bus Server Active", self.server.server_output())
        capture = self.server._log_path
        self.assertTrue(capture.is_file())
        self.server.stop()
        self.assertIn(
            "Bus Server Active",
            self.server.server_output(),
            "stop() must retain the captured output; the failure message is built "
            "after teardown has run",
        )
        # Parallel runs own other logs in the same temporary directory.
        self.assertFalse(capture.exists(), "stop() left this server's capture file on disk")

    def test_the_report_separates_a_dead_engine_from_a_refused_connect(self):
        """
        Invariant: the two failure modes cannot report the same sentence.

        This is the requirement the original Linux failure violated.  The report
        has to name liveness, name the exit, and say which of "the engine is
        gone" / "the engine is alive" applies -- because those two have
        different fixes and must never be conflated.
        """
        self.server.start()
        self.assertIn("process alive         : yes", self.server.failure_report())
        killed = self._report_after_kill()
        self.assertIn("process alive         : NO", killed)
        self.assertIn(
            "this is not a connect race",
            killed,
            "a reaped engine process means nothing is listening, which is the "
            "opposite conclusion from a connect that raced",
        )
        # How it died is platform-shaped -- POSIX reports a signal, Windows a
        # terminate exit code -- so the assertion is that the fate is *named at
        # all* rather than left as "still running".  The signal-name mapping
        # itself is pinned separately, where it can be exercised on every
        # platform rather than only on the one that produced it.
        self.assertNotIn(
            "still running",
            killed,
            "a reaped process has a known fate; the report must state it",
        )

    def _report_after_kill(self) -> str:
        self.server.process.kill()
        self.server.process.wait(timeout=5)
        return self.server.failure_report()

    def test_an_exit_by_signal_is_named_rather_than_only_numbered(self):
        """
        Invariant: ``returncode`` is translated, because the number means nothing.

        POSIX reports a signal death as a negative return code, and ``-13`` is
        SIGPIPE -- the single most informative token in a whole engine-crash
        report.  Windows has no SIGPIPE at all, so there the same call must
        still report the number rather than raise on an unknown enum member.
        """
        self.assertIn("still running", describe_exit(None))
        self.assertIn("exited normally with code 3", describe_exit(3))
        for name in ("SIGTERM", "SIGABRT"):
            with self.subTest(signal=name):
                number = int(getattr(signal, name))
                self.assertIn(name, describe_exit(-number))
                self.assertIn(str(number), describe_exit(-number))
        # SIGPIPE exists only where a socket send can raise it.  Where it does
        # not, the contract is still that the number survives and nothing raises.
        pipe = describe_exit(-13)
        if hasattr(signal, "SIGPIPE"):
            self.assertIn("SIGPIPE", pipe)
        else:
            self.assertIn("signal 13", pipe)
            self.assertIn("unnamed", pipe)


# The engine's one loop iteration: ``platform_sleep_ms(10)`` at
# sil_bridge_server.c:427.  Every iteration advances the simulation by 10 ms,
# calls accept(), calls recv() on the current client, and then transmits the
# 0x7FE snapshot plus any pending CAN frames on that same client.  So a peer that
# has gone away is written to once per iteration, and this is the interval after
# which such a write is not a hope but a certainty.
SERVER_LOOP_PERIOD_S = 0.010

#: A backlog this many bytes in the receive buffer is far past the point where
#: ``close()`` could be mistaken for a graceful shutdown.  0x7FE is one packet per
#: iteration and 0x200 nav telemetry is two, so this is a few tens of
#: milliseconds of a client that simply stopped reading -- which is what a
#: browser tab, a suspended laptop, or a paused dashboard does.
RUDE_CLOSE_BACKLOG_BYTES = 4 * SIL_PACKET_SIZE

#: How many loop iterations to let the engine run after the rude close, so its
#: next ``send()`` to the departed peer is guaranteed to have been attempted.
#: Twenty iterations is 200 ms, against a per-iteration send that happens
#: unconditionally while a client is attached.  This is the one wall-clock term
#: in the test and it cannot be turned into a poll on the engine's own output,
#: because the engine prints nothing on the departure path it takes once the
#: signal is ignored: ``send()`` simply fails and the existing handler at
#: sil_bridge_server.c:406-409 closes the client silently.  Waiting for a
#: *visible* event would therefore mean waiting for the very log line the fix
#: removes.  What replaces the sleep as evidence is the assertion that follows:
#: the process is reaped-or-not by the OS, and a fresh client is served.
RUDE_CLOSE_SETTLE_ITERATIONS = 20
RUDE_CLOSE_SETTLE_S = SERVER_LOOP_PERIOD_S * RUDE_CLOSE_SETTLE_ITERATIONS


class TestEngineSurvivesARudeClient(ServerBackedTestCase):
    """
    Invariant: the engine outlives a client that disconnects without warning.

    This is the contract behind the Linux-only CI failure
    ``test_disconnect_stops_transmission_and_the_watchdog_drops_to_neutral``,
    where the client's reconnect found nothing listening.

    The mechanism, in the engine's own terms.  The engine streams 0x7FE and 0x200
    at 100 Hz, so a client that stops reading accumulates a backlog.  A client
    that then closes with that backlog still unread is closed *rudely*: the
    kernel answers the peer with RST instead of FIN.  RST is the whole difference
    between the two exits the engine already handles.  A clean FIN shows up as
    ``recv() == 0`` and the engine takes the branch at
    sil_bridge_server.c:313-323, which closes the client and keeps the listener.
    A RST shows up as ``recv() < 0``, which is also what ``EAGAIN`` looks like on
    this non-blocking socket, so neither branch can distinguish it -- the client
    descriptor stays attached, the engine transmits to it again, and on Linux
    that ``send()`` fails *and* raises SIGPIPE, whose default action terminates
    the process.  The engine's own recovery path (a ``send()`` returning ``<= 0``
    closes the client and serving continues) was already correct and never got to
    run.

    Cross-platform strength, stated plainly because it is not uniform:

    * **On Linux this test fails without the fix and passes with it.**  It is the
      only place in the suite that can observe the defect at all, and it is why
      the fix is trusted rather than assumed.  This was verified, not assumed:
      building the pre-fix source and the post-fix source with the same compiler
      and running this file against each gives one failure without the fix and a
      clean pass with it.
    * **On Windows this test passes either way.**  Winsock has no SIGPIPE: a send
      to a reset peer returns ``SOCKET_ERROR``/``WSAECONNRESET`` and the existing
      handler runs, so the engine was never at risk here and the test has nothing
      to discriminate.  Treat a green run on Windows as evidence that the
      scenario is *survivable*, not that the fix is present.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.server_exe = require_server_executable()

    def setUp(self) -> None:
        self.server = SilServerProcess(self.server_exe)
        self.server.start()
        self.addCleanup(self.server.stop)

    def _wait_for_unread_backlog(self, sock: socket.socket, minimum: int, timeout_s: float) -> bool:
        """
        Block until at least ``minimum`` bytes sit UNREAD in the receive buffer.

        Polls :meth:`_peek_pending`, which uses ``MSG_PEEK`` and so consumes
        nothing: the bytes are still unread when the socket is closed, which is
        the entire precondition for the RST that triggers the bug.  Sleeping for a
        fixed time instead would leave the test asserting on a condition it had
        never checked, and would silently become vacuous on a host slow enough
        that no telemetry arrived at all.
        """
        deadline = time.monotonic() + timeout_s
        while True:
            if self._peek_pending(sock) >= minimum:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)

    def test_a_rude_disconnect_does_not_kill_the_engine_and_a_new_client_is_served(self):
        """
        The load-bearing half, and the whole point of this class.

        Step by step, with each step justified by the engine's source rather than
        by what usually happens to work:

        1. connect, and never read.  The engine's loop transmits 0x7FE and 0x200
           every 10 ms into a receive buffer nobody is draining, so a backlog is
           guaranteed rather than hoped for;
        2. confirm the backlog with ``MSG_PEEK`` -- precondition established, not
           assumed;
        3. ``close()`` with those bytes still unread.  On Linux this is a RST;
        4. let the engine run :data:`RUDE_CLOSE_SETTLE_ITERATIONS` loop
           iterations, during which it is guaranteed to have called ``send()`` on
           the departed client at least once;
        5. assert the process was not reaped, and that it is still *serving* --
           a fresh client is accepted and receives a real 0x7FE snapshot.

        Step 5's second half matters as much as the first: a process that is
        alive but wedged would satisfy a bare liveness check, and the operator
        symptom is a dashboard that cannot reconnect, not a dashboard that can
        read a PID file.
        """
        rude = socket.create_connection(("127.0.0.1", self.server.port), timeout=3.0)
        self.addCleanup(rude.close)

        self.assertTrue(
            self._wait_for_unread_backlog(
                rude, RUDE_CLOSE_BACKLOG_BYTES, timeout_s=2.0
            ),
            f"precondition failed: the engine never queued {RUDE_CLOSE_BACKLOG_BYTES} "
            f"unread bytes for a client that was not reading, so the close below "
            f"would be graceful and would prove nothing about a rude one.",
        )

        # Deliberately NO drain, and no shutdown(SHUT_WR).  close() on a socket
        # whose receive buffer still holds data is what turns this into an RST.
        rude.close()

        # Precondition wait, not a tolerance: the engine has one loop iteration
        # per SERVER_LOOP_PERIOD_S and transmits to the attached client on every
        # one, so this is the interval after which the send that would raise
        # SIGPIPE is a certainty rather than a race.
        time.sleep(RUDE_CLOSE_SETTLE_S)

        self.assertIsNone(
            self.server.process.poll(),
            "the SIL engine was killed by a client that disconnected with "
            "telemetry still unread in its receive buffer. A client closing a "
            "browser tab does exactly this, and the engine must survive it.\n"
            f"{self.server.failure_report()}",
        )

        # Still serving: a new client is accepted and gets a fresh snapshot.  The
        # engine restarts nothing here, so any data at all is proof that the
        # original process is still the one doing the work.
        replacement = socket.create_connection(("127.0.0.1", self.server.port), timeout=3.0)
        self.addCleanup(replacement.close)
        frames = recv_frames(replacement, timeout=2.0)
        self.assertTrue(
            frames,
            "a fresh client was accepted but received no telemetry, so the engine "
            "is not actually serving after the rude disconnect.\n"
            f"{self.server.failure_report()}",
        )
        self.assertIn(
            CAN_ID_SIL_OUTPUT_STATUS,
            [can_id for can_id, _ in frames],
            "the replacement client must be served the 0x7FE output snapshot, "
            "which is what the dashboard reads its state from",
        )
        pwms, brake_active, solenoids, sim_time_ms = unpack_sil_output_status(
            next(payload for can_id, payload in frames if can_id == CAN_ID_SIL_OUTPUT_STATUS)
        )
        self.assertEqual(
            len(pwms), 8,
            "a 0x7FE snapshot carries one PWM per thruster; a short record is a "
            "framing fault, not a live engine",
        )
        self.assertGreater(
            sim_time_ms,
            0,
            "a zero simulation clock means the engine stopped stepping, so its "
            "survival is not the survival the operator needs",
        )

    def test_graceful_disconnect_keeps_the_engine_serving(self):
        """Half-close, then drain to EOF so the final close has no unread bytes."""
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=3.0) as transient:
            # The server can accept and send between connect() and the very
            # first peek. Send FIN explicitly and let the server finish.
            transient.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + 2.0
            while True:
                remaining = deadline - time.monotonic()
                self.assertGreater(remaining, 0, "server kept transmitting after FIN")
                transient.settimeout(remaining)
                if not transient.recv(65536):
                    break

        self.assertIsNone(
            self.server.process.poll(),
            "a client that disconnects with nothing unread must not kill the "
            "engine; the engine's own recv() == 0 branch is supposed to handle "
            f"it.\n{self.server.failure_report()}",
        )
        replacement = socket.create_connection(("127.0.0.1", self.server.port), timeout=3.0)
        self.addCleanup(replacement.close)
        self.assertTrue(
            recv_frames(replacement, timeout=2.0),
            f"the engine stopped serving after a clean FIN.\n{self.server.failure_report()}",
        )

    def _peek_pending(self, sock: socket.socket) -> int:
        """Observe the unread backlog without consuming bytes or waiting for more."""
        sock.setblocking(False)
        try:
            try:
                return len(sock.recv(65536, socket.MSG_PEEK))
            except (BlockingIOError, InterruptedError):
                return 0
        except OSError as exc:
            self.fail(
                f"the client could not inspect its own receive buffer: {exc}\n"
                f"{self.server.failure_report()}"
            )
        finally:
            # Blocking again, because the tests that read from this socket use
            # recv_frames(), which manages its own window.
            sock.setblocking(True)


class TestServerBackedDiagnosticsAreWired(unittest.TestCase):
    """
    Invariant: a failure in a server-backed class really does carry the evidence.

    The wrapper in ``ServerBackedTestCase`` installs itself on the test method
    in ``__init__``, which is easy to break silently -- a renamed attribute,
    changed unittest internals, a subclass that forgets its base -- and the
    symptom would only appear on the next *real* engine failure, as an
    undiagnosable one.  So the mechanism is pinned directly here: run an inner
    case the way the runner does and require the engine block in the recorded
    failure.

    Both inner cases are defined *inside* the test methods, not at module
    scope.  A module-level ``TestCase`` with a ``test_*`` method is collected by
    ``unittest discover``, which would run a deliberately failing case as part
    of the suite and report an error -- the exact thing being tested here would
    then break the run it is meant to describe.
    """

    class _Stub:
        """Enough of ``SilServerProcess`` for the report; no child, no socket."""

        def failure_report(self) -> str:
            return "  sil_bridge_server diagnostics:\n    process alive         : NO"

    def test_an_assertion_failure_is_reissued_with_the_engine_diagnostics(self):
        class _Failing(ServerBackedTestCase):
            def setUp(self) -> None:
                self.server = self.OUTER._Stub()

            def test_it_fails(self) -> None:
                self.assertTrue(False, "the original failure text")

        _Failing.OUTER = self
        result = unittest.TestResult()
        _Failing("test_it_fails").run(result)
        self.assertEqual(result.testsRun, 1, "the inner case must have run at all")
        self.assertEqual(len(result.failures), 1, f"expected one failure: {result.errors}")
        text = result.failures[0][1]
        self.assertIn(
            "the original failure text",
            text,
            "the wrapper must preserve the assertion's own message",
        )
        self.assertIn(
            "process alive         : NO",
            text,
            "the engine diagnostics must be appended to the failure, or a dead "
            "engine and a refused connect stay indistinguishable",
        )

    def test_an_inlined_report_is_not_appended_a_second_time(self):
        """
        Invariant: a test that quotes the engine report itself does not get it twice.

        Several tests inline ``failure_report()`` so their evidence survives even
        if this base class is ever dropped.  Appending a second copy would print
        the same seven lines twice and bury the assertion's own text, which is
        the opposite of what the diagnostics are for.
        """
        class _Quoting(ServerBackedTestCase):
            def setUp(self) -> None:
                self.server = self.OUTER._Stub()

            def test_it_fails(self) -> None:
                self.assertTrue(False, "quoted inline\n" + self.server.failure_report())

        _Quoting.OUTER = self
        result = unittest.TestResult()
        _Quoting("test_it_fails").run(result)
        self.assertEqual(len(result.failures), 1, f"expected one failure: {result.errors}")
        text = result.failures[0][1]
        self.assertEqual(
            text.count("sil_bridge_server diagnostics"),
            1,
            "the engine report must appear exactly once, or the failure text is "
            "half duplicated noise:\n" + text,
        )
        self.assertIn("quoted inline", text, "the assertion's own message must survive")

    def test_a_passing_test_is_left_completely_alone(self):
        class _Passing(ServerBackedTestCase):
            def test_it_passes(self) -> None:
                self.assertTrue(True)

        result = unittest.TestResult()
        _Passing("test_it_passes").run(result)
        self.assertEqual(result.testsRun, 1)
        self.assertEqual(len(result.failures) + len(result.errors), 0)
        self.assertEqual(len(result.skipped), 0, "the wrapper must not introduce a skip")

    def test_a_dotted_test_id_still_loads(self):
        """
        Invariant: the wrapper does not break ``module.Class.test_name``.

        This one is here because it broke.  A first attempt used a plain
        ``def`` wrapper, and ``TestLoader.loadTestsFromName`` in CPython 3.14
        checks ``isinstance(getattr(instance, name), types.FunctionType)`` to
        tell a test method from a static method
        (unittest/loader.py:187).  A function on the instance failed that check,
        the loader fell through, and calling the unbound method produced
        ``TypeError: missing 1 required positional argument: 'self'`` -- for
        every test in every class that inherited the base.  Discovery did not
        notice, because discovery never takes that branch, so only a dotted id
        revealed it.

        The id is built from ``__name__`` rather than hard-coded, because
        ``discover -s tests/sil_stimulus`` imports this module as a *top-level*
        ``test_dashboard_control`` while ``python -m unittest
        tests.sil_stimulus....`` imports it as a package submodule.  A fixed
        ``tests.sil_stimulus....`` prefix loads a second, distinct copy of the
        module under the dotted form, so the class identity differs and the
        assertion below is about the import style rather than about the loader.

        Loading runs no test, so this needs no engine binary.
        """
        loaded = unittest.TestLoader().loadTestsFromName(
            f"{__name__}.TestDashboardEngineRestart"
            ".test_engine_restart_clears_the_estop_latch"
        )
        self.assertEqual(loaded.countTestCases(), 1, f"dotted load produced: {loaded}")
        (case,) = list(loaded)
        self.assertIsInstance(
            case, unittest.TestCase,
            "the loader must return a real test case, not an error placeholder -- "
            "that is what the plain-function wrapper produced",
        )
        self.assertEqual(type(case).__name__, "TestDashboardEngineRestart")
        self.assertEqual(
            case._testMethodName,
            "test_engine_restart_clears_the_estop_latch",
        )


if __name__ == "__main__":
    unittest.main()
