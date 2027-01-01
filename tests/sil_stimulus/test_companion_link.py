"""Exercise companion control and reconnects without a sibling checkout or ZMQ."""

import socket
import struct
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.sil_companion_bridge import pi_core_sil_bridge as companion
from tests.sil_stimulus.sil_test_support import SilServerProcess, require_server_executable
from tools.rov_can import protocol as can
from tools.rov_params import HEARTBEAT_TIMEOUT_S, ROV_ESC_ARMING_TIME_MS


def status(tick=4100, brake=False):
    return can.SIL_OUTPUT_STATUS_STRUCT.pack(*([1500] * 8), brake, 0, tick)


def pilot(forward=1.0):
    return SimpleNamespace(forward=forward, strafe=0.0, vertical=0.0, yaw=0.0, pitch=0.0, roll=0.0)


class TestCompanionLink(unittest.TestCase):
    def setUp(self):
        messages = SimpleNamespace(JoystickCommand=object, SensorData=SimpleNamespace, Vector3D=SimpleNamespace)
        adapters = (Mock(), Mock(), messages)
        with patch.object(companion, "_load_core", return_value=adapters):
            self.link = companion.PiCoreSilBridge()
        self.addCleanup(self.link.close)
        self.link.sock = Mock()
        self.pilot_callback = adapters[1].call_args.kwargs["callback"]
        self.link.joystick_sub.spin_once.return_value = False

    def queue_pilots(self, *commands):
        pending = iter(commands)

        def spin_once(timeout_ms):
            cmd = next(pending, None)
            if cmd is None:
                return False
            self.pilot_callback(cmd)
            return True

        self.link.joystick_sub.spin_once.side_effect = spin_once

    def feedback(self, tick=4100, brake=False):
        self.link._process_can_frame(can.CAN_ID_SIL_OUTPUT_STATUS, status(tick, brake))

    def test_sensor_data_waits_for_a_current_temperature_on_this_connection(self):
        nav = struct.pack("<Q8fBB6x", 45000, 1, 0, 0, 0, 0, 0, 0, 2, 3, 1)
        freezing = struct.pack("<3fBHHB2x", 1000, 40, 0, 0, 5200, 500, 0)
        with patch.object(companion.time, "monotonic", return_value=10.0) as now:
            self.link._process_can_frame(0x200, nav)
            self.assertEqual(self.link.latest_depth, 2.0)
            self.assertIsNone(self.link.latest_temp)
            self.link.telemetry_pub.publish.assert_not_called()
            self.link._process_can_frame(0x210, freezing)
            self.link._process_can_frame(0x200, nav)
            msg = self.link.telemetry_pub.publish.call_args.args[0]
            self.assertEqual((msg.temperature, msg.timestamp_us, msg.acceleration.z), (0.0, 45000, -9.81))
            self.assertIsNone(self.link.latest_latency_us)  # Sim clock and host epoch have different origins.
            now.return_value += 2.51
            self.link._process_can_frame(0x200, nav)
            self.assertIsNone(self.link.latest_temp)
            for invalid in (bytes(20), freezing[:-1], freezing[:17] + bytes([5, 0, 0])):
                self.link._process_can_frame(0x210, freezing)
                self.link._process_can_frame(0x210, invalid)
                self.link._process_can_frame(0x200, nav)
                self.assertIsNone(self.link.latest_temp)
            self.link._process_can_frame(0x210, freezing)
            self.link._disconnect()
            self.assertIsNone(self.link.latest_env)
            self.assertIsNone(self.link.latest_depth)
            self.link._process_can_frame(0x200, nav)
            self.link.telemetry_pub.publish.assert_called_once()

    def test_invalid_imu_does_not_publish_a_fallback_pose_or_erase_valid_depth(self):
        self.link.imu_pub = Mock()
        self.link._messages.ImuData = self.link._messages.Quaternion = SimpleNamespace
        self.link._process_can_frame(0x210, struct.pack("<3fBHHB2x", 1013, 40, 25, 0, 5200, 500, 0))
        for calibration, w, rate in ((0, 1, 0), (3, 0, 0), (3, float("nan"), 0), (3, 1, float("inf"))):
            packet = struct.pack("<Q8fBB6x", 45000, w, 0, 0, 0, rate, 0, 0, 4, calibration, 1)
            self.link._process_can_frame(0x200, packet)
            self.assertEqual(self.link.latest_depth, 4.0)
            self.link.imu_pub.publish.assert_not_called()
            self.link.telemetry_pub.publish.assert_not_called()
        valid = struct.pack("<Q8fBB6x", 55000, 1, 0, 0, 0, 0, 0, 0, 4, 3, 1)
        self.link._process_can_frame(0x200, valid)
        self.link.imu_pub.publish.assert_called_once()
        self.link.telemetry_pub.publish.assert_called_once()
        self.link._process_can_frame(0x200, valid[:-1])
        self.assertIsNone(self.link.latest_depth)

    def pair(self):
        sock, peer = socket.socketpair()
        self.addCleanup(peer.close)
        self.addCleanup(sock.close)
        self.link.sock = sock
        sock.setblocking(False)
        peer.setblocking(False)
        return peer

    def test_no_command_until_current_socket_reports_outputs(self):
        self.link._on_joystick_received(pilot())
        self.link.send_solenoid_cmd(1)
        self.link.sock.sendall.assert_not_called()
        self.feedback()
        self.link._on_joystick_received(pilot())
        self.link.send_solenoid_cmd(1)
        self.assertEqual([can.unpack_sil_can_frame(call.args[0])[0]
                          for call in self.link.sock.sendall.call_args_list],
                         [can.CAN_ID_THRUSTER_CMD, can.CAN_ID_SOLENOID_CMD])

    def test_pending_stop_is_processed_before_joystick(self):
        peer = self.pair()
        self.feedback()
        self.queue_pilots(pilot())
        peer.sendall(can.pack_sil_can_frame(can.CAN_ID_EMERGENCY_BREAK, can.EMERGENCY_FRAME))
        self.link.step(0)
        self.assertEqual(self.link.joystick_count, 1)
        self.assertTrue(self.link.emergency_break_received)
        self.assertFalse(self.link.node_emergency_brake_active)
        with self.assertRaises(BlockingIOError):
            peer.recv(1)

    def test_fragmented_stop_precedes_a_pilot_sample(self):
        peer = self.pair()
        self.feedback()
        self.queue_pilots(pilot())
        frame = can.pack_sil_can_frame(can.CAN_ID_EFUSE_FAULT_ALERT, can.EFUSE_SIGNATURE)
        peer.sendall(frame[:11])
        self.link.step(0)
        self.assertFalse(self.link.emergency_break_received)
        peer.sendall(frame[11:])
        self.queue_pilots(pilot())
        self.link.step(0)
        self.assertTrue(self.link.emergency_break_received)
        with self.assertRaises(BlockingIOError):
            peer.recv(1)

    def test_queued_pilot_commands_collapse_to_latest_sample(self):
        peer = self.pair()
        self.feedback()
        self.queue_pilots(pilot(), pilot(0.5), pilot(0))
        self.link.step(0)
        self.assertEqual(self.link.joystick_count, 3)
        self.assertEqual(peer.recv(4096), can.pack_sil_can_frame(can.CAN_ID_THRUSTER_CMD, bytes(16)))
        self.link.step(0)
        with self.assertRaises(BlockingIOError):
            peer.recv(1)

    def test_stop_arriving_while_polling_the_joystick_has_priority(self):
        peer = self.pair()
        self.feedback()

        def spin_once(timeout_ms):
            if self.link.joystick_count:
                return False
            peer.sendall(can.pack_sil_can_frame(can.CAN_ID_EMERGENCY_BREAK, can.EMERGENCY_FRAME))
            self.pilot_callback(pilot())
            return True

        self.link.joystick_sub.spin_once.side_effect = spin_once
        self.link.step(0)
        self.assertTrue(self.link.emergency_break_received)
        with self.assertRaises(BlockingIOError):
            peer.recv(1)

    def test_oversized_pilot_backlog_cannot_starve_bus_or_replay_its_tail(self):
        peer = self.pair()
        self.feedback()
        backlog = 2 * companion.PILOT_DRAIN_BUDGET + 5
        self.queue_pilots(*[pilot() for _ in range(backlog)])
        self.link.step(0)
        self.assertGreater(self.link.joystick_count, 0)
        self.assertLess(self.link.joystick_count, backlog)
        self.link.step(0)
        self.link.step(0)
        self.assertEqual(self.link.joystick_count, backlog)
        with self.assertRaises(BlockingIOError):
            peer.recv(1)
        self.queue_pilots(pilot(-0.5))
        self.link.step(0)
        _, payload = can.unpack_sil_can_frame(peer.recv(4096))
        self.assertEqual(can.ThrusterCommand.unpack(payload).throttle[0], -400)

    def test_reconnect_drops_pilot_messages_from_before_the_new_session(self):
        self.feedback()
        self.queue_pilots(pilot())
        self.link._disconnect()
        peer = self.pair()
        self.feedback(0)
        self.link.step(0)
        with self.assertRaises(BlockingIOError):
            peer.recv(1)
        self.queue_pilots(pilot(0))
        self.link.step(0)
        self.assertEqual(peer.recv(4096), can.pack_sil_can_frame(can.CAN_ID_THRUSTER_CMD, bytes(16)))

    def test_empty_poll_before_feedback_does_not_finish_reconnect(self):
        self.link._disconnect()
        peer = self.pair()
        self.link.step(0)
        self.queue_pilots(pilot())
        peer.sendall(can.pack_sil_can_frame(can.CAN_ID_SIL_OUTPUT_STATUS, status(0)))
        self.link.step(0)
        self.assertTrue(self.link.output_status_fresh)
        with self.assertRaises(BlockingIOError):
            peer.recv(1)
        self.queue_pilots(pilot(0))
        self.link.step(0)
        self.assertEqual(peer.recv(4096), can.pack_sil_can_frame(can.CAN_ID_THRUSTER_CMD, bytes(16)))

    def test_recovery_does_not_forward_input_waiting_during_a_feedback_gap(self):
        peer = self.pair()
        with patch.object(companion.time, "monotonic", return_value=1.0) as clock:
            self.feedback()
            clock.return_value += HEARTBEAT_TIMEOUT_S + 0.1
            self.queue_pilots(pilot())
            peer.sendall(can.pack_sil_can_frame(can.CAN_ID_SIL_OUTPUT_STATUS, status(4110)))
            self.link.step(0)
            self.assertTrue(self.link.output_status_fresh)
            with self.assertRaises(BlockingIOError):
                peer.recv(1)
            self.queue_pilots(pilot(0))
            self.link.step(0)
            self.assertEqual(peer.recv(4096), can.pack_sil_can_frame(can.CAN_ID_THRUSTER_CMD, bytes(16)))

    def test_idle_pilot_stream_allows_real_firmware_to_clear_solenoids(self):
        with SilServerProcess(require_server_executable()) as server:
            self.link.sil_port = server.port
            self.assertTrue(self.link.connect_sil_server())

            def pump(condition, forward=None, timeout=3):
                end = time.monotonic() + timeout
                while time.monotonic() < end:
                    self.link.step()
                    if forward is not None:
                        self.link._on_joystick_received(pilot(forward))
                    if condition():
                        return
                self.fail(f"Missing output at simulated {self.link.sim_time_ms} ms")

            pump(lambda: self.link.sim_time_ms >= ROV_ESC_ARMING_TIME_MS, timeout=10)
            pump(lambda: self.link.latest_node_pwms[0] > 1500, forward=1)
            self.assertTrue(self.link.send_solenoid_cmd(1))
            pump(lambda: self.link.latest_node_solenoid_mask == 1, forward=1)
            pump(lambda: self.link.latest_node_solenoid_mask == 0 and
                 self.link.latest_node_pwms == [1500] * 8, forward=0)
            self.assertFalse(self.link.node_emergency_brake_active)
            self.link.close()

    def test_stop_while_offline_survives_clear_readback_on_reconnect(self):
        self.link.sock = None
        self.assertFalse(self.link.send_emergency_break())
        self.link.sock = Mock()
        self.feedback()
        self.link._on_joystick_received(pilot())
        self.link.send_solenoid_cmd(1)
        self.link.sock.sendall.assert_not_called()
        self.assertFalse(self.link.emergency_break_sent)
        self.assertFalse(self.link.node_emergency_brake_active)
        self.assertTrue(self.link.send_emergency_break())
        self.assertTrue(self.link.emergency_break_sent)
        self.assertFalse(self.link.node_emergency_brake_active)
        self.assertEqual(can.unpack_sil_can_frame(self.link.sock.sendall.call_args.args[0]),
                         (can.CAN_ID_EMERGENCY_BREAK, can.EMERGENCY_FRAME.ljust(8, b"\0")))

    def test_brake_readback_cannot_be_undone_by_a_delayed_clear(self):
        self.feedback(brake=True)
        self.feedback(tick=4110)
        self.link._on_joystick_received(pilot())
        self.link.send_solenoid_cmd(1)
        self.link.sock.sendall.assert_not_called()
        self.assertFalse(self.link.node_emergency_brake_active)

    def test_lost_or_frozen_status_inhibits_commands_but_allows_stop(self):
        with patch.object(companion.time, "monotonic", return_value=1.0) as clock:
            self.feedback()
            clock.return_value += HEARTBEAT_TIMEOUT_S + 0.01
            self.link._on_joystick_received(pilot())
            self.feedback()  # Same tick must not renew a frozen stream.
            self.link.send_solenoid_cmd(1)
            self.link.sock.sendall.assert_not_called()
            self.feedback(tick=4110)
            self.assertTrue(self.link.send_solenoid_cmd(1))
            clock.return_value += HEARTBEAT_TIMEOUT_S + 0.01
            self.assertTrue(self.link.send_emergency_break())

    def test_truncated_status_invalidates_the_previous_sample(self):
        self.feedback()
        self.link._process_can_frame(can.CAN_ID_SIL_OUTPUT_STATUS, status(4110)[:-1])
        self.assertFalse(self.link.output_status_fresh)
        self.feedback()  # Replaying the previous good packet cannot revive it.
        self.link._on_joystick_received(pilot())
        self.link.sock.sendall.assert_not_called()
        self.feedback(4110)
        self.assertTrue(self.link.send_solenoid_cmd(1))

    def test_clock_rollback_waits_for_progress_past_last_accepted_tick(self):
        self.feedback()
        for tick in (4080, 4090, 4100):
            self.feedback(tick)
            self.assertFalse(self.link.output_status_fresh)
            self.assertEqual(self.link.sim_time_ms, 4100)
            self.link._on_joystick_received(pilot())
            self.assertFalse(self.link.send_solenoid_cmd(1))
        self.link.sock.sendall.assert_not_called()
        self.feedback(4110)
        self.assertTrue(self.link.send_solenoid_cmd(1))

    def test_brake_takes_priority_even_on_a_backward_tick(self):
        self.feedback()
        self.feedback(4090, brake=True)
        self.assertFalse(self.link.output_status_fresh)
        self.feedback(4110)
        self.assertTrue(self.link.output_status_fresh)
        self.link._on_joystick_received(pilot())
        self.assertFalse(self.link.send_solenoid_cmd(1))
        self.link.sock.sendall.assert_not_called()

    def test_clock_wrap_and_new_sessions_accept_low_ticks(self):
        self.feedback(0xFFFFFFFA)
        self.feedback(4)
        self.assertTrue(self.link.output_status_fresh)
        self.link._disconnect()
        self.link.sock = Mock()
        self.assertFalse(self.link.output_status_fresh)
        self.feedback(0)
        self.assertTrue(self.link.send_solenoid_cmd(1))

    def test_drain_limit_cannot_be_cleared_by_repeating_the_last_tick(self):
        packet = can.pack_sil_can_frame(can.CAN_ID_SIL_OUTPUT_STATUS, status())
        self.link.sock.recv.return_value = packet
        with patch.object(companion.select, "select", return_value=([self.link.sock], [], [])):
            self.link._receive_bus(0)
        self.assertFalse(self.link.output_status_fresh)
        self.feedback()
        self.assertFalse(self.link.send_solenoid_cmd(1))
        self.feedback(4110)
        self.assertTrue(self.link.send_solenoid_cmd(1))

    def test_continuous_neutral_samples_release_once_per_held_command(self):
        self.feedback()
        for forward in (1, 0, 0, 0, 0.5, 0, 0):
            self.link._on_joystick_received(pilot(forward))
        data = [can.unpack_sil_can_frame(call.args[0])[1] for call in self.link.sock.sendall.call_args_list]
        self.assertEqual([can.ThrusterCommand.unpack(payload).throttle[0] for payload in data], [800, 0, 400, 0])

    def test_failed_stop_retires_the_socket_and_inhibits_later_motion(self):
        self.feedback()
        previous = self.link.sock
        previous.sendall.side_effect = BrokenPipeError("test fault")
        self.assertFalse(self.link.send_emergency_break())
        previous.close.assert_called_once()
        self.assertIsNone(self.link.sock)
        self.assertFalse(self.link.emergency_break_sent)
        self.link.sock = Mock()
        self.feedback(4120)
        self.link._on_joystick_received(pilot())
        self.link.sock.sendall.assert_not_called()

    def test_partial_write_never_leaves_a_reusable_stream_or_active_target(self):
        for op in ("thrust", "solenoid"):
            with self.subTest(op=op):
                previous = self.link.sock = Mock()
                self.feedback()
                previous.sendall.side_effect = BlockingIOError("test backpressure")
                if op == "thrust":
                    self.link._on_joystick_received(pilot())
                else:
                    self.link.send_solenoid_cmd(1)
                previous.close.assert_called_once()
                self.assertIsNone(self.link.sock)
                self.assertEqual(self.link.latest_pwms, [1500] * 8)
                self.assertEqual(self.link.latest_solenoid_mask, 0)

    def test_reconnect_closes_previous_session_and_waits_for_its_own_snapshot(self):
        previous = self.link.sock
        self.feedback()
        self.link._rx_buf.extend(b"half a packet")
        with patch.object(companion.socket, "socket") as factory:
            self.assertTrue(self.link.connect_sil_server(0.5))
        previous.close.assert_called_once()
        current = factory.return_value
        self.assertIs(self.link.sock, current)
        self.assertFalse(self.link._rx_buf)
        self.link._on_joystick_received(pilot())
        current.sendall.assert_not_called()
        self.feedback()
        self.link._on_joystick_received(pilot())
        current.sendall.assert_called_once()

    def test_failed_connection_is_bounded_and_closed(self):
        self.link.sock = None
        failed = Mock()
        with patch.object(companion.socket, "socket", return_value=failed), \
                patch.object(companion.time, "monotonic", return_value=30.0) as clock:
            def connect(_endpoint):
                clock.return_value += 0.5
                raise TimeoutError("test timeout")
            failed.connect.side_effect = connect
            self.assertFalse(self.link.connect_sil_server(0.5))
        failed.settimeout.assert_called_once_with(0.5)
        failed.close.assert_called_once()
        self.assertIsNone(self.link.sock)

    def test_eof_and_reset_clear_partial_input_and_stop_forwarding(self):
        for eof in (True, False):
            with self.subTest(eof=eof), patch.object(companion.select, "select") as select:
                previous = self.link.sock = Mock()
                select.return_value = ([previous], [], [])
                self.feedback()
                self.link._on_joystick_received(pilot())
                previous.recv.side_effect = [b"abc", b"" if eof else ConnectionResetError("test reset")]
                self.link.step(0)
                previous.close.assert_called_once()
                self.assertIsNone(self.link.sock)
                self.assertFalse(self.link._rx_buf)
                self.assertEqual(self.link.latest_pwms, [1500] * 8)
