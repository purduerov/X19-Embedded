"""
Comprehensive Software-in-the-Loop (SIL) End-to-End Test Suite.
Tests:
1. Spawns sil_bridge_server (running STM32 Node 1, Node 2, and Node 3 firmware).
2. Connects PiCoreSilBridge (using real X19-Core ZMQ publisher/subscriber & Protobuf schemas).
3. Connects an external simulated Pilot Topside Publisher/Subscriber.
4. Verifies bidirectional communication:
   - Pilot Joystick Protobuf -> Pi Core ZMQ -> CAN ID 0x100 -> Control Board PWM ramp.
   - Control Board IMU/Depth -> CAN ID 0x200 -> Pi Core ZMQ -> Surface Topside Protobuf SensorData.
   - Pi Shield Environment/Leak -> CAN ID 0x210 -> Pi Core ZMQ.
   - Emergency Break triggering -> Thruster neutral shutdown verified.
"""

import math
import os
import socket
import struct
from unittest.mock import Mock, patch
import sys
import time
import unittest
import importlib.util

from google.protobuf import descriptor_pool
import zmq

try:
    from workspace_paths import find_x19_repo_dir
except ModuleNotFoundError:
    sys.path.insert(0, os.path.dirname(__file__))
    from workspace_paths import find_x19_repo_dir

X19_CORE_DIR = str(find_x19_repo_dir("X19-Core"))
if X19_CORE_DIR not in sys.path:
    sys.path.insert(0, X19_CORE_DIR)

X19_SURFACE_DIR = str(find_x19_repo_dir("X19-Surface"))


def _load_repo_module(module_name: str, file_path: str):
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {module_name} from {file_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


# Core owns the vehicle-side ZMQ endpoints; Surface owns the topside consumer.
from src.python.messaging import Publisher
from src.protocols.python import telemetry_pb2 as core_telemetry_pb2

surface_subscriber_module = _load_repo_module(
    "x19_surface_sil_subscriber",
    os.path.join(X19_SURFACE_DIR, "src", "zmq", "python", "messaging", "subscriber.py"),
)
# Both programs register telemetry.proto. Core can have additional fields, so
# load the Surface definitions in their own pool as on a separate topside PC.
with patch.object(descriptor_pool, "Default", return_value=descriptor_pool.DescriptorPool()):
    surface_telemetry_pb2 = _load_repo_module(
        "x19_surface_sil_telemetry_pb2",
        os.path.join(X19_SURFACE_DIR, "src", "zmq", "protocols", "python", "telemetry_pb2.py"),
    )
SurfaceSubscriber = surface_subscriber_module.Subscriber

BRIDGE_DIR = os.path.dirname(__file__)
if BRIDGE_DIR not in sys.path:
    sys.path.insert(0, BRIDGE_DIR)
from pi_core_sil_bridge import PiCoreSilBridge
from tools.rov_can.protocol import (
    CAN_ID_SIL_OUTPUT_STATUS, CAN_ID_SOLENOID_CMD, CAN_ID_THRUSTER_CMD, SIL_OUTPUT_STATUS_STRUCT, pack_sil_can_frame,
)
from tools.rov_can.sil import launch_server, server_executable, stop_server
from tools.rov_params import ROV_ESC_ARMING_TIME_MS


class TestCompanionWireFormat(unittest.TestCase):
    def test_pending_neutral_supersedes_a_burst_of_surface_input(self):
        # Use the actual Core subscriber with an in-process publisher. XPUB
        # exposes the subscription handshake so the first command cannot race it.
        address = "inproc://x19-pending-joystick"
        bridge = PiCoreSilBridge(zmq_telemetry_pub_addr="inproc://x19-pending-output", zmq_joystick_sub_addr=address)
        self.addCleanup(bridge.close)
        publisher = zmq.Context.instance().socket(zmq.XPUB)
        self.addCleanup(publisher.close, 0)
        publisher.connect(address)
        deadline = time.monotonic() + 2
        while not publisher.poll(5, zmq.POLLIN):
            bridge.joystick_sub.spin_once(timeout_ms=1)
            self.assertLess(time.monotonic(), deadline, "Core did not subscribe to pilot input")
        self.assertEqual(publisher.recv(), b"\x01joystick")

        local, peer = socket.socketpair()
        self.addCleanup(peer.close)
        self.addCleanup(local.close)
        local.setblocking(False)
        bridge.sock = Mock(wraps=local)
        for forward in (1, 1, 1, 1, 1, 0):
            cmd = surface_telemetry_pb2.JoystickCommand(forward=forward)
            publisher.send_multipart([b"joystick", cmd.SerializeToString()])
        packet = SIL_OUTPUT_STATUS_STRUCT.pack(*([1500] * 8), False, 0, 4100)
        peer.sendall(pack_sil_can_frame(CAN_ID_SIL_OUTPUT_STATUS, packet))
        bridge.step(0)
        self.assertEqual(bridge.joystick_count, 6)
        bridge.step(0)
        bridge.sock.sendall.assert_called_once_with(pack_sil_can_frame(CAN_ID_THRUSTER_CMD, bytes(16)))

    def test_shared_fields_cross_the_wire_in_both_directions(self):
        self.assertIsNot(core_telemetry_pb2.DESCRIPTOR.pool, surface_telemetry_pb2.DESCRIPTOR.pool)
        command = surface_telemetry_pb2.JoystickCommand(
            timestamp_us=123, forward=0.25, strafe=-0.5, vertical=0.75,
            pitch=-1.0, roll=0.125, yaw=-0.25,
        )
        received = core_telemetry_pb2.JoystickCommand.FromString(command.SerializeToString())
        for field, value in command.ListFields():
            self.assertEqual(getattr(received, field.name), value, field.name)

        data = core_telemetry_pb2.SensorData(timestamp_us=456, depth=1.5, temperature=20.25)
        data.acceleration.x = -0.5
        data.angular_velocity.z = 0.25
        decoded = surface_telemetry_pb2.SensorData.FromString(data.SerializeToString())
        self.assertEqual((decoded.timestamp_us, decoded.depth, decoded.temperature), (456, 1.5, 20.25))
        self.assertEqual((decoded.acceleration.x, decoded.angular_velocity.z), (-0.5, 0.25))


class TestTelemetryBridge(unittest.TestCase):
    def setUp(self):
        # Use Core's real SensorData schema without opening any ZMQ sockets.
        with patch("pi_core_sil_bridge._load_core",
                   return_value=(Mock(side_effect=lambda **kwargs: Mock()), Mock(), core_telemetry_pb2)):
            self.bridge = PiCoreSilBridge()
        self.addCleanup(self.bridge.close)

    def test_close_releases_optional_imu_publisher(self):
        imu = self.bridge.imu_pub = Mock()
        self.bridge.close()
        self.bridge.close()
        imu.close.assert_called_once_with()
        self.assertIsNone(self.bridge.imu_pub)

    def test_stop_requests_block_commands_without_claiming_a_board_response(self):
        bridge = self.bridge
        bridge.sock = Mock()
        bridge._process_can_frame(0x7FE, SIL_OUTPUT_STATUS_STRUCT.pack(*([1500] * 8), False, 0, 4100))
        self.assertFalse(bridge._motion_inhibited())
        for can_id, data in ((0x001, b"\xaa\x56\x01"), (0x005, b"\xef")):
            bridge._process_can_frame(can_id, data)
            self.assertFalse(bridge.emergency_break_received)
        for can_id, data in ((0x001, b"\xaa\x55\x01"), (0x005, b"\xef\x01\x01")):
            with self.subTest(can_id=can_id):
                bridge.emergency_break_received = False
                bridge._process_can_frame(can_id, data)
                self.assertTrue(bridge.emergency_break_received)
                self.assertFalse(bridge.node_emergency_brake_active)
                bridge.send_thruster_cmd([1700] * 8)
                bridge.send_solenoid_cmd(1)
                bridge.sock.sendall.assert_not_called()

    def test_brake_readback_without_a_local_request_inhibits_pilot_commands(self):
        bridge = self.bridge
        bridge.sock = Mock()
        bridge._process_can_frame(0x7FE, SIL_OUTPUT_STATUS_STRUCT.pack(*([1500] * 8), True, 0, 4100))
        self.assertTrue(bridge.node_emergency_brake_active)
        self.assertFalse(bridge.emergency_break_sent)
        bridge._on_joystick_received(core_telemetry_pb2.JoystickCommand(forward=1.0))
        bridge.send_solenoid_cmd(1)
        bridge.sock.sendall.assert_not_called()
        self.assertEqual(bridge.latest_pwms, [1500] * 8)

    def test_invalid_valve_masks_do_not_become_valid_commands(self):
        bridge = self.bridge
        bridge.sock = Mock()
        bridge._process_can_frame(0x7FE, SIL_OUTPUT_STATUS_STRUCT.pack(*([1500] * 8), False, 0, 4100))
        self.assertFalse(bridge._motion_inhibited())
        for mask in (True, -1023, 0x401, 3):
            bridge.send_solenoid_cmd(mask)
        self.assertEqual(bridge.latest_solenoid_mask, 0)
        bridge.sock.sendall.assert_not_called()

    @staticmethod
    def nav_frame(status):
        return struct.pack("<Q8fBB6x", 100, 1, 0, 0, 0, 0, 0, 0, 0, 1, status)

    @staticmethod
    def env_frame(temperature=24):
        return struct.pack("<3fBHHB2x", 1013.25, 40, temperature, 0, 5200, 2500, 0)

    def test_truncated_telemetry_does_not_stop_next_publication(self):
        bridge = self.bridge
        for can_id, size in ((0x200, 32), (0x200, 40), (0x200, 47), (0x210, 16), (0x300, 19)):
            with self.subTest(can_id=can_id, size=size):
                bridge._process_can_frame(can_id, bytes(size))
        self.assertEqual((bridge.nav_count, bridge.env_count, bridge.power_count), (0, 0, 0))
        self.assertIsNone(bridge.latest_depth)
        self.assertIsNone(bridge.latest_env)
        self.assertIsNone(bridge.latest_power)
        bridge.telemetry_pub.publish.assert_not_called()
        bridge._process_can_frame(0x200, self.nav_frame(1))
        bridge.telemetry_pub.publish.assert_not_called()
        bridge._process_can_frame(0x210, self.env_frame(0))
        bridge._process_can_frame(0x200, self.nav_frame(1))
        bridge.telemetry_pub.publish.assert_called_once()
        sample = bridge.telemetry_pub.publish.call_args.args[0]
        received = surface_telemetry_pb2.SensorData.FromString(sample.SerializeToString())
        self.assertEqual((received.timestamp_us, received.temperature, received.depth), (100, 0.0, 0.0))
        self.assertAlmostEqual(received.acceleration.z, -9.81, places=5)

    def test_depth_dropout_does_not_publish_a_false_surface_reading(self):
        bridge = self.bridge
        # Some versions of Core also provide a dedicated IMU topic.
        bridge.imu_pub = Mock()
        with patch.object(core_telemetry_pb2, "ImuData", create=True), \
             patch.object(core_telemetry_pb2, "Quaternion", create=True):
            for status in (2, 3, 255):
                bridge._process_can_frame(0x200, self.nav_frame(status))
                self.assertIsNone(bridge.latest_depth)
            bridge.telemetry_pub.publish.assert_not_called()
            self.assertEqual(bridge.imu_pub.publish.call_count, 3)
            bridge._process_can_frame(0x210, self.env_frame())
            bridge._process_can_frame(0x200, self.nav_frame(1))
            self.assertEqual(bridge.latest_depth, 0.0)
            self.assertEqual(bridge.telemetry_pub.publish.call_args.args[0].depth, 0.0)
            bridge._process_can_frame(0x200, self.nav_frame(3))
            self.assertIsNone(bridge.latest_depth)
            bridge.telemetry_pub.publish.assert_called_once()
            for packet in (self.nav_frame(0), self.nav_frame(0)[:41], self.nav_frame(0)[8:41]):
                bridge._process_can_frame(0x200, packet)
            self.assertEqual(bridge.telemetry_pub.publish.call_count, 4)

    def test_dashboard_preview_matches_the_bridge_and_decodes_on_surface(self):
        from tests.sil_dashboard import sil_dashboard_client as dashboard

        client = dashboard.SilDashboardClient()
        client.connected = True
        client.env_data = dashboard.EnvTelemetry.unpack(self.env_frame(19.5))
        client.last_rx_monotonic[0x210] = time.monotonic()
        self.bridge._process_can_frame(0x210, self.env_frame(19.5))
        packet = struct.pack("<Q8fBB6x", 6240000, 1, 0, 0, 0, 1, -2, 3, 2.5, 3, 1)
        self.bridge._process_can_frame(0x200, packet)
        preview = client._sensor_preview(dashboard.NavTelemetry.unpack(packet))
        message = self.bridge.telemetry_pub.publish.call_args.args[0]
        self.assertEqual(preview["raw_bytes"], message.SerializeToString())
        received = surface_telemetry_pb2.SensorData.FromString(preview["raw_bytes"])
        self.assertEqual((received.timestamp_us, received.depth, received.temperature), (6240000, 2.5, 19.5))
        self.assertEqual(received.angular_velocity.y, -2)
        self.assertAlmostEqual(received.acceleration.z, -9.81, places=5)


class TestJoystickMixer(unittest.TestCase):
    def test_axis_allocation_matches_plant_geometry(self):
        forward = core_telemetry_pb2.JoystickCommand(forward=1.0)
        self.assertEqual(PiCoreSilBridge._mix_joystick_to_pwms(forward), [1900] * 4 + [1500] * 4)

        yaw = core_telemetry_pb2.JoystickCommand(yaw=1.0)
        self.assertEqual(PiCoreSilBridge._mix_joystick_to_pwms(yaw), [1100, 1900, 1100, 1900] + [1500] * 4)

        roll = core_telemetry_pb2.JoystickCommand(roll=1.0)
        self.assertEqual(PiCoreSilBridge._mix_joystick_to_pwms(roll), [1500] * 4 + [1100, 1900, 1100, 1900])

        pitch = core_telemetry_pb2.JoystickCommand(pitch=1.0)
        self.assertEqual(PiCoreSilBridge._mix_joystick_to_pwms(pitch), [1500] * 4 + [1100, 1100, 1900, 1900])

    def test_combined_axes_scale_without_direction_clipping(self):
        command = core_telemetry_pb2.JoystickCommand(forward=1.0, yaw=1.0)
        self.assertEqual(PiCoreSilBridge._mix_joystick_to_pwms(command), [1500, 1900, 1500, 1900] + [1500] * 4)

    def test_non_finite_axis_is_fail_safe(self):
        command = core_telemetry_pb2.JoystickCommand(forward=float("nan"))
        self.assertEqual(PiCoreSilBridge._mix_joystick_to_pwms(command), [1500] * 8)


class TestFullSystemSil(unittest.TestCase):
    @staticmethod
    def _free_tcp_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            return probe.getsockname()[1]

    def setUp(self):
        self.server_proc = None
        self.bridge = None
        self.pilot_joystick_pub = None
        self.topside_telemetry_sub = None
        self.addCleanup(self._cleanup)

        server_exe = server_executable()
        if server_exe is None:
            self.fail("Build sil_bridge_server or point X19_SIL_SERVER at the binary")
        self.sil_port = self._free_tcp_port()
        telemetry_port = self._free_tcp_port()
        joystick_port = self._free_tcp_port()
        self.server_proc = launch_server(server_exe, self.sil_port)

        self.bridge = PiCoreSilBridge(
            sil_host="127.0.0.1",
            sil_port=self.sil_port,
            zmq_telemetry_pub_addr=f"tcp://127.0.0.1:{telemetry_port}",
            zmq_joystick_sub_addr=f"tcp://127.0.0.1:{joystick_port}",
        )
        self.assertTrue(
            self.bridge.connect_sil_server(timeout_sec=3.0),
            "Pi Core SIL Bridge must connect to STM32 SIL server",
        )

        self.received_sensor_packets = []

        def on_topside_telemetry(msg: surface_telemetry_pb2.SensorData):
            self.received_sensor_packets.append(msg)

        self.pilot_joystick_pub = Publisher(
            address=f"tcp://127.0.0.1:{joystick_port}", topic="joystick", bind=False
        )
        self.topside_telemetry_sub = SurfaceSubscriber(
            address=f"tcp://127.0.0.1:{telemetry_port}",
            topic="telemetry",
            message_type=surface_telemetry_pb2.SensorData,
            callback=on_topside_telemetry,
            bind=False,
        )

    def _cleanup(self):
        for resource in (self.topside_telemetry_sub, self.pilot_joystick_pub, self.bridge):
            if resource is not None:
                resource.close()
        stop_server(self.server_proc)

    def _pump_until(self, predicate, timeout_sec=4.0, tick=None):
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            if tick is not None:
                tick()
            self.bridge.step(timeout_sec=0.005)
            self.topside_telemetry_sub.spin_once(timeout_ms=1)
            if predicate():
                return True
        return predicate()

    def test_end_to_end_telemetry_and_controls(self):
        print("\n--- [SIL TEST 1] Verifying firmware telemetry and mocked output status ---")
        telemetry_ready = self._pump_until(
            lambda: self.bridge.nav_count > 0
            and self.bridge.env_count > 0
            and self.bridge.power_count > 0
            and any(15.0 <= packet.temperature <= 35.0 for packet in self.received_sensor_packets)
            and self.bridge.latest_node_pwms == [1500] * 8
        )
        self.assertTrue(telemetry_ready, "Navigation, environment, power, and output status must arrive")
        latest = self.received_sensor_packets[-1]
        print(f"Topside SensorData: depth={latest.depth:.2f}m, gyro_z={latest.angular_velocity.z:.4f}")
        for value in (
            latest.depth,
            latest.angular_velocity.x,
            latest.angular_velocity.y,
            latest.angular_velocity.z,
            latest.temperature,
        ):
            self.assertTrue(math.isfinite(value), "Decoded telemetry values must be finite")
        self.assertGreaterEqual(latest.depth, 0.0)
        self.assertLess(latest.depth, 100.0, "Depth must remain within the modeled vehicle range")
        self.assertGreaterEqual(self.bridge.latest_temp, 15.0)
        self.assertLessEqual(self.bridge.latest_temp, 35.0)
        self.assertGreaterEqual(latest.temperature, 15.0)
        self.assertLessEqual(latest.temperature, 35.0)
        self.assertIsNotNone(self.bridge.latest_env)
        self.assertGreaterEqual(self.bridge.latest_env.pressure_hpa, 800.0)
        self.assertLessEqual(self.bridge.latest_env.pressure_hpa, 1200.0)
        self.assertGreaterEqual(self.bridge.latest_env.humidity_pct, 0.0)
        self.assertLessEqual(self.bridge.latest_env.humidity_pct, 100.0)
        self.assertIsNotNone(self.bridge.latest_power)
        self.assertGreaterEqual(self.bridge.latest_power.tether_voltage_mv, 40000)
        self.assertLessEqual(self.bridge.latest_power.tether_voltage_mv, 56000)

        print("\n--- [SIL TEST 2] Checking pilot command against actual mocked PWM outputs ---")
        armed = self._pump_until(lambda: self.bridge.sim_time_ms >= ROV_ESC_ARMING_TIME_MS, timeout_sec=10.0)
        self.assertTrue(
            armed,
            f"Control board still arming at {self.bridge.sim_time_ms} ms (requires {ROV_ESC_ARMING_TIME_MS} ms)",
        )
        cmd = surface_telemetry_pb2.JoystickCommand(
            timestamp_us=int(time.time() * 1e6),
            forward=0.5,
            strafe=0.0,
            vertical=0.0,
            yaw=0.2,
        )
        command_reached_node = self._pump_until(
            lambda: self.bridge.latest_pwms[0] != 1500
            and self.bridge.latest_node_pwms[0] != 1500,
            tick=lambda: self.pilot_joystick_pub.publish(cmd),
        )
        self.assertTrue(command_reached_node, "Joystick command must move the simulated Control Board PWM")
        self.assertTrue(all(1000 <= pwm <= 2000 for pwm in self.bridge.latest_node_pwms))

        print("\n--- [SIL TEST 3] Checking a valid pneumatic command reaches the board ---")
        self.bridge.send_solenoid_cmd(0x0011)
        solenoids_reached_node = self._pump_until(
            lambda: self.bridge.latest_node_solenoid_mask == 0x0011
        )
        self.assertTrue(solenoids_reached_node, "Solenoid command must reach the mocked board outputs")

        # Keep sending neutral pilot messages over ZMQ. Repeating neutral
        # on CAN instead would prevent Node 2 from expiring the valve mask.
        neutral = surface_telemetry_pb2.JoystickCommand(timestamp_us=int(time.time() * 1e6))
        self.assertTrue(self._pump_until(
            lambda: self.bridge.latest_node_solenoid_mask == 0 and self.bridge.latest_node_pwms == [1500] * 8,
            tick=lambda: self.pilot_joystick_pub.publish(neutral),
        ), "Neutral pilot stream sustained a CAN heartbeat")
        self.assertFalse(self.bridge.node_emergency_brake_active)

        # Resume motion before testing the independent emergency latch.
        self.assertTrue(self._pump_until(
            lambda: self.bridge.latest_node_pwms[0] != 1500,
            tick=lambda: self.pilot_joystick_pub.publish(cmd),
        ))
        self.assertTrue(self.bridge.send_solenoid_cmd(0x0011))
        self.assertTrue(self._pump_until(lambda: self.bridge.latest_node_solenoid_mask == 0x0011))

        print("\n--- [SIL TEST 4] Verifying emergency brake and locked pneumatic outputs ---")
        self.bridge.send_emergency_break()
        brake_reached_node = self._pump_until(
            lambda: self.bridge.node_emergency_brake_active
            and self.bridge.latest_node_pwms == [1500] * 8
        )
        self.assertTrue(self.bridge.emergency_break_sent, "Bridge must send the emergency-break command")
        self.assertTrue(brake_reached_node, "Firmware must trip the brake and set all PWM outputs to neutral")

        joystick_count_before = self.bridge.joystick_count
        self.pilot_joystick_pub.publish(cmd)
        joystick_blocked = self._pump_until(
            lambda: self.bridge.joystick_count > joystick_count_before,
            timeout_sec=2.0,
        )
        self.assertTrue(joystick_blocked, "Bridge must receive pilot input during the latched emergency stop")
        self.assertEqual(self.bridge.latest_pwms, [1500] * 8)
        self.assertEqual(self.bridge.latest_node_pwms, [1500] * 8)
        self.assertEqual(self.bridge.latest_node_solenoid_mask, 0)

        status_count_before = self.bridge.node_status_count
        # Bypass the host interlock only on this private simulator socket.
        # The firmware must reject the frame independently of the bridge.
        self.bridge.sock.sendall(pack_sil_can_frame(CAN_ID_SOLENOID_CMD, struct.pack("<H", 0x0022)))
        post_estop_status_received = self._pump_until(
            lambda: self.bridge.node_status_count > status_count_before
        )
        self.assertTrue(post_estop_status_received, "Board output status must continue after E-stop")
        self.assertEqual(self.bridge.latest_node_solenoid_mask, 0, "E-stop must keep pneumatics de-energized")

if __name__ == "__main__":
    unittest.main()
