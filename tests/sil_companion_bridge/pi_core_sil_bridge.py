"""Private SIL bridge between the simulated CAN bus and the sibling X19-Core ZMQ tools.

Pilot messages produce signed 0x100 commands. Navigation data feeds the
telemetry publisher. Output confirmation comes from simulated 0x7FE snapshots.
"""

from __future__ import annotations

import math
import select
import socket
import struct
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

if TYPE_CHECKING:
    from src.protocols.python import telemetry_pb2

from tests.sil_companion_bridge.workspace_paths import find_x19_repo_dir
from tools.rov_params import HEARTBEAT_TIMEOUT_S, ROV_NUM_THRUSTERS, ROV_PWM_STOP_US
from tools.rov_can.sil import validate_port
from tools.rov_can.sil_telemetry import SIM_GRAVITY_Z, SLOW_STREAM_TIMEOUT_S, sample_time_us, sensor_data
from tools.rov_can.protocol import (
    CAN_ID_EMERGENCY_BREAK,
    EMERGENCY_FRAME,
    is_stop_request,
    valid_solenoid_mask,
    conflicting_solenoid_valve,
    CAN_ID_THRUSTER_CMD,
    CAN_ID_SOLENOID_CMD,
    CAN_ID_NAV_TELEMETRY,
    CAN_ID_ENV_TELEMETRY,
    CAN_ID_POWER_TELEMETRY,
    CAN_ID_SIL_OUTPUT_STATUS,
    ThrusterCommand,
    SolenoidCommand,
    NavTelemetry,
    EnvTelemetry,
    PowerTelemetry,
    pack_sil_can_frame,
    read_sil_frames,
    sil_tick_advanced,
    unpack_sil_output_status,
)

def _load_core():
    """Load the real ZMQ and Protobuf adapters only when starting a bridge."""
    core = str(find_x19_repo_dir("X19-Core"))
    if core not in sys.path:
        sys.path.insert(0, core)
    from src.python.messaging import Publisher, Subscriber
    from src.protocols.python import telemetry_pb2

    return Publisher, Subscriber, telemetry_pb2


PILOT_DRAIN_BUDGET = 64


class PiCoreSilBridge:
    def __init__(
        self,
        sil_host: str = "127.0.0.1",
        sil_port: int = 8765,
        zmq_telemetry_pub_addr: str = "tcp://127.0.0.1:5555",
        zmq_joystick_sub_addr: str = "tcp://127.0.0.1:5556",
    ):
        validate_port(sil_port)
        Publisher, Subscriber, self._messages = _load_core()
        self.sil_host = sil_host
        self.sil_port = sil_port
        self.sock: Optional[socket.socket] = None

        # ZMQ Publisher (mimicking Pi 5 Core publishing telemetry to Surface UI)
        self.telemetry_pub = Publisher(address=zmq_telemetry_pub_addr, topic="telemetry")

        # Optional IMU Publisher (publishing ImuData to topic "imu" when protobuf supports it)
        self.imu_pub = None
        if hasattr(self._messages, "ImuData") and hasattr(self._messages, "Quaternion"):
            try:
                if ":" in zmq_telemetry_pub_addr:
                    base_addr, port_str = zmq_telemetry_pub_addr.rsplit(":", 1)
                    if port_str.isdigit():
                        imu_addr = f"{base_addr}:{int(port_str) + 2}"
                    else:
                        imu_addr = zmq_telemetry_pub_addr + "_imu"
                else:
                    imu_addr = zmq_telemetry_pub_addr + "_imu"
                self.imu_pub = Publisher(address=imu_addr, topic="imu")
            except Exception:
                self.imu_pub = None

        # ZMQ Subscriber (mimicking Pi 5 Core receiving Joystick / Pilot commands from Surface)
        try:
            self.joystick_sub = Subscriber(
                address=zmq_joystick_sub_addr,
                topic="joystick",
                message_type=self._messages.JoystickCommand,
                callback=self._queue_joystick,
                bind=True,
            )
        except Exception:
            self.telemetry_pub.close()
            if self.imu_pub is not None:
                self.imu_pub.close()
            raise

        self._stop_latched = False
        self._status_time: Optional[float] = None
        self._status_tick: Optional[int] = None
        self._pending_pilot: Optional[telemetry_pb2.JoystickCommand] = None
        self._discard_pilot_backlog = False
        self._reset_commands()
        self.latest_node_pwms = [ROV_PWM_STOP_US] * ROV_NUM_THRUSTERS
        self.latest_node_solenoid_mask = 0
        self.joystick_count = 0
        self.emergency_break_received = False
        self.emergency_break_sent = False
        self.node_emergency_brake_active = False
        self.node_status_count = 0
        self.nav_count = 0
        self.env_count = 0
        self.power_count = 0
        self._clear_telemetry()
        self._rx_buf = bytearray()

    def _clear_telemetry(self):
        self.latest_depth = None
        self._env_received_at: Optional[float] = None
        self.latest_env: Optional[EnvTelemetry] = None
        self.latest_power: Optional[PowerTelemetry] = None
        # A simulator timestamp and Unix time have no shared origin.
        self.latest_latency_us = None

    @property
    def latest_temp(self) -> Optional[float]:
        env = self.latest_env
        if (env is not None and env.measurement_available and self._env_received_at is not None
                and time.monotonic() - self._env_received_at <= SLOW_STREAM_TIMEOUT_S):
            return env.temperature_c
        return None

    def _reset_commands(self):
        self.latest_pwms = [ROV_PWM_STOP_US] * ROV_NUM_THRUSTERS
        self.latest_solenoid_mask = 0
        self._neutral_sent = False

    def _latch_stop(self):
        # One bridge instance never rearms. A request and the last brake
        # observation are separate facts, including across a reconnect.
        self._stop_latched = True
        self._reset_commands()

    def _disconnect(self):
        previous, self.sock = self.sock, None
        self._status_time = None
        self._status_tick = None
        self._pending_pilot = None
        self._discard_pilot_backlog = True
        self._rx_buf.clear()
        self._clear_telemetry()
        self._reset_commands()
        if previous is not None:
            try:
                previous.close()
            except OSError:
                pass

    def connect_sil_server(self, timeout_sec: float = 5.0) -> bool:
        if not math.isfinite(timeout_sec) or timeout_sec <= 0:
            raise ValueError("SIL timeout must be positive and finite")
        self._disconnect()
        deadline = time.monotonic() + timeout_sec
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                candidate = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            except OSError as exc:
                print(f"[Pi-Core SIL Bridge] Socket creation failed: {exc}")
                return False
            try:
                candidate.settimeout(remaining)
                candidate.connect((self.sil_host, self.sil_port))
                candidate.setblocking(False)
            except OSError:
                candidate.close()
                time.sleep(max(0.0, min(0.05, deadline - time.monotonic())))
                continue
            self.sock = candidate
            print(f"[Pi-Core SIL Bridge] Connected to STM32 SIL Bus at {self.sil_host}:{self.sil_port}")
            return True
        print(f"[Pi-Core SIL Bridge] Failed to connect to SIL server at {self.sil_host}:{self.sil_port}")
        return False

    @staticmethod
    def _bounded_axis(value: float) -> float:
        if not math.isfinite(value):
            return 0.0
        return max(-1.0, min(1.0, float(value)))

    @classmethod
    def _mix_joystick_to_pwms(cls, cmd: telemetry_pb2.JoystickCommand) -> list[int]:
        """Allocate horizontal and vertical thrust without nonlinear clipping.

        The horizontal allocation matrix is the four-thruster X layout:
        surge, sway, and yaw are independent signed contributions.  When a
        combined command exceeds the normalized actuator range, scale the
        complete vector instead of clipping individual PWM values; clipping
        one axis first changes the requested vehicle direction.
        """
        fwd = cls._bounded_axis(cmd.forward)
        strf = cls._bounded_axis(cmd.strafe)
        vert = cls._bounded_axis(cmd.vertical)
        yaw = cls._bounded_axis(cmd.yaw)
        roll = cls._bounded_axis(cmd.roll)
        pitch = cls._bounded_axis(cmd.pitch)

        # Thruster order matches the SIL plant: FR, FL, RR, RL.  The signs
        # below make pure surge/sway/yaw and heave/roll/pitch commands produce
        # the corresponding force/moment instead of cancelling the command.
        horizontal = [fwd - strf - yaw, fwd + strf + yaw, fwd + strf - yaw, fwd - strf + yaw]
        horizontal_limit = max(abs(value) for value in horizontal)
        if horizontal_limit > 1.0:
            scale = 1.0 / horizontal_limit
            horizontal = [value * scale for value in horizontal]

        vertical_values = [vert - roll - pitch, vert + roll - pitch, vert - roll + pitch, vert + roll + pitch]
        vertical_limit = max(abs(value) for value in vertical_values)
        if vertical_limit > 1.0:
            scale = 1.0 / vertical_limit
            vertical_values = [value * scale for value in vertical_values]

        normalized = horizontal + vertical_values
        return [max(1000, min(2000, 1500 + int(value * 400))) for value in normalized]

    @property
    def sim_time_ms(self) -> int:
        """Last accepted simulator tick on this connection, or zero before the first snapshot."""
        return self._status_tick or 0

    @property
    def output_status_fresh(self) -> bool:
        return (self.sock is not None and self._status_time is not None
                and time.monotonic() - self._status_time <= HEARTBEAT_TIMEOUT_S)

    def _motion_inhibited(self) -> bool:
        # An incomplete packet can be the start of a stop or fault alert.
        return self._stop_latched or bool(self._rx_buf) or not self.output_status_fresh

    def _queue_joystick(self, cmd: telemetry_pb2.JoystickCommand):
        self.joystick_count += 1
        self._pending_pilot = cmd

    def _on_joystick_received(self, cmd: telemetry_pb2.JoystickCommand):
        if self._motion_inhibited():
            return
        self.send_thruster_cmd(self._mix_joystick_to_pwms(cmd))

    def _send(self, can_id: int, payload: bytes) -> bool:
        if self.sock is None:
            return False
        try:
            self.sock.sendall(pack_sil_can_frame(can_id, payload))
        except OSError as exc:
            # A partial nonblocking write loses packet boundaries. Discard the
            # stream and wait for explicit reconnect and fresh output status.
            self._disconnect()
            print(f"[Pi-Core SIL Bridge] CAN 0x{can_id:03X} write failed: {exc}")
            return False
        return True

    def send_thruster_cmd(self, pwms: list) -> bool:
        if self._motion_inhibited():
            return False
        cmd = ThrusterCommand(pwm_us=pwms)
        neutral = not any(cmd.throttle)
        # A recurring neutral pilot sample would keep the solenoid watchdog fed.
        if neutral and self._neutral_sent:
            return False
        if not self._send(CAN_ID_THRUSTER_CMD, cmd.pack()):
            return False
        self.latest_pwms = list(cmd.pwm_us)
        self._neutral_sent = neutral
        return True

    def send_solenoid_cmd(self, mask: int) -> bool:
        if self._motion_inhibited() or not valid_solenoid_mask(mask) or conflicting_solenoid_valve(mask) is not None:
            return False
        if not self._send(CAN_ID_SOLENOID_CMD, SolenoidCommand(solenoid_mask=mask).pack()):
            return False
        self.latest_solenoid_mask = mask
        return True

    def send_emergency_break(self) -> bool:
        self._latch_stop()
        if not self._send(CAN_ID_EMERGENCY_BREAK, EMERGENCY_FRAME.ljust(8, b"\0")):
            return False
        self.emergency_break_sent = True
        return True

    def _process_can_frame(self, can_id: int, payload: bytes):
        if can_id == CAN_ID_SIL_OUTPUT_STATUS:
            try:
                pwms, brake_active, solenoids, sim_time_ms = unpack_sil_output_status(payload, validate=True)
                # A brake still inhibits motion if the timestamp is out of order.
                if brake_active:
                    self._latch_stop()
                if self._status_tick is None or sil_tick_advanced(self._status_tick, sim_time_ms):
                    self._status_tick = sim_time_ms
                    self._status_time = time.monotonic()
            except ValueError:
                # Withhold permission but keep the last good tick. A duplicate
                # cannot make a malformed or out-of-order stream current again.
                self._status_time = None
                self._discard_pilot_backlog = True
                return
            self.latest_node_pwms = pwms
            self.node_emergency_brake_active = brake_active
            self.latest_node_solenoid_mask = solenoids
            self.node_status_count += 1

        elif can_id == CAN_ID_NAV_TELEMETRY:
            try:
                nav = NavTelemetry.unpack(payload)
            except (ValueError, struct.error):
                self.latest_depth = None
                return
            self.nav_count += 1
            self.latest_depth = nav.depth_meters if nav.depth_available else None

            ts_us = sample_time_us(nav)
            msg = sensor_data(self._messages, nav, self.latest_temp, ts_us)
            if msg is not None:
                self.telemetry_pub.publish(msg)

            # The separate IMU topic does not depend on depth or temperature.
            if self.imu_pub is not None and nav.imu_available:
                imu_msg = self._messages.ImuData(
                    timestamp_us=ts_us,
                    acceleration=self._messages.Vector3D(x=0.0, y=0.0, z=SIM_GRAVITY_Z),
                    angular_velocity=self._messages.Vector3D(
                        x=nav.gyro_x_rad_s, y=nav.gyro_y_rad_s, z=nav.gyro_z_rad_s
                    ),
                    orientation=self._messages.Quaternion(
                        w=nav.q_w, x=nav.q_x, y=nav.q_y, z=nav.q_z, accuracy_rad=0.01
                    ),
                )
                self.imu_pub.publish(imu_msg)

        elif can_id == CAN_ID_ENV_TELEMETRY:
            try:
                env = EnvTelemetry.unpack(payload)
            except (ValueError, struct.error):
                self._env_received_at = None
                return
            self.env_count += 1
            self.latest_env = env
            self._env_received_at = time.monotonic()

        elif can_id == CAN_ID_POWER_TELEMETRY:
            try:
                self.latest_power = PowerTelemetry.unpack(payload)
            except (ValueError, struct.error):
                return
            self.power_count += 1

        elif is_stop_request(can_id, payload):
            self.emergency_break_received = True
            self._latch_stop()

    def _receive_bus(self, timeout_sec: float):
        if self.sock is None:
            return
        try:
            if not select.select([self.sock], [], [], timeout_sec)[0]:
                return
            # Bound work per step even if a stalled client has a long backlog.
            for _ in range(16):
                chunk = self.sock.recv(4096)
                if not chunk:
                    self._disconnect()
                    return
                for can_id, payload in read_sil_frames(self._rx_buf, chunk):
                    self._process_can_frame(can_id, payload)
            # A stop could still be queued. Await a new snapshot after draining.
            self._status_time = None
            self._discard_pilot_backlog = True
        except BlockingIOError:
            pass
        except OSError:
            self._disconnect()

    def step(self, timeout_sec: float = 0.005):
        """Apply only the latest input from a bounded queue, after checking for stops."""
        if self._status_tick is not None and not self.output_status_fresh:
            self._discard_pilot_backlog = True
        self._receive_bus(timeout_sec)
        self._pending_pilot = None
        for i in range(PILOT_DRAIN_BUDGET):
            if not self.joystick_sub.spin_once(timeout_ms=1 if i == 0 else 0):
                break
        else:
            # A flood must not keep the bridge away from CAN alerts. Drop its
            # tail as well, until we observe an empty queue and a new sample.
            self._discard_pilot_backlog = True
            self._pending_pilot = None
            return

        latest, self._pending_pilot = self._pending_pilot, None
        if self._discard_pilot_backlog:
            # An empty poll before this connection's first usable snapshot
            # says nothing about commands arriving in the remaining gap.
            self._discard_pilot_backlog = self._motion_inhibited()
            return
        if latest is not None and not self._motion_inhibited():
            self._receive_bus(0)  # A stop may have arrived during the ZMQ poll.
            if not self._discard_pilot_backlog:
                self._on_joystick_received(latest)

    def close(self):
        self._disconnect()
        for name in ("imu_pub", "telemetry_pub", "joystick_sub"):
            resource = getattr(self, name)
            if resource is not None:
                resource.close()
                setattr(self, name, None)
