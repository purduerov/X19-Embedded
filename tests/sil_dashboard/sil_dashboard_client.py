"""Transport, CAN decoding, and shared state for the Embedded SIL dashboard."""

import os
import sys
import time
import socket
import select
import threading
import subprocess
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Dict, Any

# Path configuration strictly within X19-Embedded
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
from tools.rov_params import (  # noqa: E402
    HEARTBEAT_TIMEOUT_S,
    ROV_NUM_THRUSTERS,
    ROV_PWM_MAX_US,
    ROV_PWM_MIN_US,
    ROV_PWM_STOP_US,
)

from tests.sil_companion_bridge.workspace_paths import load_core_schema

try:
    telemetry_pb2 = load_core_schema()
except (ImportError, OSError, RuntimeError, TypeError, ValueError):
    # A single-repo checkout can still display decoded readings and controls.
    telemetry_pb2 = None
HAVE_PROTOBUF = telemetry_pb2 is not None

from tools.rov_can.protocol import (
    conflicting_solenoid_valve,
    CAN_ID_EMERGENCY_BREAK,
    EMERGENCY_FRAME as EMERGENCY_BREAK_SIGNATURE,
    is_stop_request,
    valid_solenoid_mask,
    CAN_ID_EFUSE_FAULT_ALERT,
    CAN_ID_THRUSTER_CMD,
    CAN_ID_SOLENOID_CMD,
    CAN_ID_NAV_TELEMETRY,
    CAN_ID_ENV_TELEMETRY,
    CAN_ID_POWER_TELEMETRY,
    CAN_ID_SIL_OUTPUT_STATUS,
    SIL_OUTPUT_STATUS_STRUCT,
    SIL_PACKET_SIZE,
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
from tools.rov_can.pacing import ControlStop
from tools.rov_can.sil_telemetry import SIM_GRAVITY_Z, SLOW_STREAM_TIMEOUT_S, sample_time_us, sensor_data
from tools.rov_can.sil import SERVER_START_TIMEOUT_S, launch_server, server_executable, stop_server

# --- Deadman control constants -------------------------------------------------
# These mirror the firmware in shared/include/rov_parameters.h.  They are the
# only place the host is allowed to encode the PWM envelope or the watchdog
# window; nothing here may widen them.
PWM_MIN_US = ROV_PWM_MIN_US
PWM_MAX_US = ROV_PWM_MAX_US
NEUTRAL_PWM_US = ROV_PWM_STOP_US
NEUTRAL_PWMS = [NEUTRAL_PWM_US] * ROV_NUM_THRUSTERS

# The control worker resends the last accepted command every 50 ms so Node 2's
# heartbeat watchdog never expires while the operator holds a command.
CONTROL_PERIOD_S = 0.050
FEEDBACK_TIMEOUT = f"SIL output clock stopped advancing for {HEARTBEAT_TIMEOUT_S * 1000:g} ms."
CONTROL_JOIN_TIMEOUT_S = 1.0
# The 20 Hz worker's thread name. Exposed as a constant because it is the only
# handle on a worker whose ``_control_thread`` reference has been dropped: a
# caller that needs to know whether ANY worker is alive has to find them by name,
# and a duplicated string literal would let the two drift.
CONTROL_THREAD_NAME = "sil-dashboard-control"

class ControlState(str, Enum):
    """
    Explicit dashboard deadman state.

    * ``DISCONNECTED`` covers both a closed transport and a connection
      waiting for its first output snapshot. Commands are disabled.
    * ``STOPPED``: an explicit ``request_stop()``, or a worker fault, cancelled
      the held command. ``_last_command`` is neutral and no worker is running.
    * ``ARMED``: transport up, no non-neutral command held, and deliberately
      **no 20 Hz worker**. Written by ``connect()`` and by an all-neutral
      ``send_pwms()``. The absence of the worker is the safety property: the
      firmware heartbeat watchdog only latches when no thruster command refreshes
      it, and that latch is what forces PWM neutral *and* releases the solenoids
      via ``node2_force_neutral()``
      (nodes/node2_control_board/Core/Src/app.c).
    * ``RUNNING``: a non-neutral command is held and resent every 50 ms (20 Hz).
      The refreshed heartbeat is what keeps the board out of its failsafe while
      the operator is commanding thrust.
    * ``ESTOP`` inhibits commands after a local request, an incoming
      stop or an active brake readback. Only the readback confirms the
      simulated brake. The latch survives a disconnect and reconnect.
    """

    DISCONNECTED = "disconnected"
    STOPPED = "stopped"
    ARMED = "armed"
    RUNNING = "running"
    ESTOP = "estop"


CAN_ID_MAP = {
    CAN_ID_EMERGENCY_BREAK: ("EMERGENCY_BREAK", "Emergency stop request"),
    CAN_ID_EFUSE_FAULT_ALERT: ("EFUSE_FAULT_ALERT", "Priority 0: Power Slab Fault"),
    CAN_ID_THRUSTER_CMD: ("THRUSTER_CMD", "Priority 1: 8 signed throttles"),
    CAN_ID_SOLENOID_CMD: ("SOLENOID_CMD", "Priority 1: 10-Ch Solenoids"),
    CAN_ID_NAV_TELEMETRY: ("NAV_TELEMETRY", "Priority 2: 100 Hz IMU + Depth"),
    CAN_ID_ENV_TELEMETRY: ("ENV_TELEMETRY", "1 Hz SIL enclosure data and immediate leak flags"),
    CAN_ID_POWER_TELEMETRY: ("POWER_TELEMETRY", "1 Hz SIL power data"),
    CAN_ID_SIL_OUTPUT_STATUS: ("SIL_OUTPUT_STATUS", "SIL-only mocked output snapshot"),
}

@dataclass
class CanPacketRecord:
    timestamp: str
    direction: str  # "Core -> STM32" or "STM32 -> Core"
    can_id: int
    name: str
    dlc: int
    hex_data: str
    decoded_summary: str


def _stream_age(client: "SilDashboardClient", can_id: int) -> Optional[float]:
    received_at = client.last_rx_monotonic.get(can_id)
    return None if received_at is None else max(0.0, time.monotonic() - received_at)


def _stale_after(can_id: int) -> float:
    return {
        CAN_ID_NAV_TELEMETRY: 0.5,
        CAN_ID_ENV_TELEMETRY: SLOW_STREAM_TIMEOUT_S,
        CAN_ID_POWER_TELEMETRY: SLOW_STREAM_TIMEOUT_S,
        CAN_ID_SIL_OUTPUT_STATUS: HEARTBEAT_TIMEOUT_S,
    }.get(can_id, 2.0)


def stream_age_label(client: "SilDashboardClient", can_id: int) -> str:
    """Age of the latest sample. Output time advances only with the SIL clock."""
    age = _stream_age(client, can_id)
    if can_id in client.invalid_streams:
        return "invalid frame" if age is None else f"invalid frame · last valid {age:.2f}s ago"
    if age is None:
        return "waiting"
    stale = age > _stale_after(can_id) or not client.connected
    return f"{'STALE' if stale else 'LIVE'} · {age:.2f}s"


def stream_is_current(client: "SilDashboardClient", can_id: int) -> bool:
    age = _stream_age(client, can_id)
    return (can_id not in client.invalid_streams and age is not None
            and age <= _stale_after(can_id) and client.connected)


def output_status_is_current(client: "SilDashboardClient") -> bool:
    return stream_is_current(client, CAN_ID_SIL_OUTPUT_STATUS)


def environment_available(client: "SilDashboardClient", env: Optional[EnvTelemetry]) -> bool:
    return env is not None and env.measurement_available and stream_is_current(client, CAN_ID_ENV_TELEMETRY)


def compute_thrust_allocation(surge: float, sway: float, heave: float, yaw: float, pitch: float = 0.0, roll: float = 0.0) -> List[int]:
    """
    Standard Purdue ROV X19 8-Thruster Allocation Matrix:
    Maps 6-DOF Pilot commands (-1.0 to 1.0) into 8-Thruster PWMs (1000 to 2000 us).
    Horizontal thrusters (45-degree vectored configuration):
      T0 (Front-Left):  +surge +sway +yaw
      T1 (Front-Right): +surge -sway -yaw
      T2 (Aft-Left):    +surge -sway +yaw
      T3 (Aft-Right):   +surge +sway -yaw
    Vertical thrusters:
      T4 (Front-Left):  -heave +pitch -roll
      T5 (Front-Right): -heave +pitch +roll
      T6 (Aft-Left):    -heave -pitch -roll
      T7 (Aft-Right):   -heave -pitch +roll
    """
    raw_h = [
        surge + sway + yaw,   # T0
        surge - sway - yaw,   # T1
        surge - sway + yaw,   # T2
        surge + sway - yaw,   # T3
    ]
    raw_v = [
        -heave + pitch - roll,  # T4
        -heave + pitch + roll,  # T5
        -heave - pitch - roll,  # T6
        -heave - pitch + roll,  # T7
    ]

    max_h = max([abs(x) for x in raw_h] + [1.0])
    norm_h = [x / max_h for x in raw_h]

    max_v = max([abs(x) for x in raw_v] + [1.0])
    norm_v = [x / max_v for x in raw_v]

    all_norm = norm_h + norm_v
    pwms = [int(1500 + x * 400) for x in all_norm]
    return [max(1100, min(1900, p)) for p in pwms]

class SilDashboardClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765):
        self.host = host
        self.port = port
        self.sock: Optional[socket.socket] = None
        self.server_proc: Optional[subprocess.Popen] = None
        self.engine_stopped = False
        self.feedback_error: Optional[str] = None
        self.connected = False
        self.running = False
        self.lock = threading.Lock()
        # Multiple dashboard sessions share this client. Never join workers
        # under the state lock they use to finish a packet.
        self._lifecycle_lock = threading.RLock()
        self._stop_generation = 0
        # Serializes socket writes only. It is deliberately NOT the state lock:
        # holding self.lock across a blocking sendall would stall _rx_loop and
        # blind the dashboard to telemetry exactly when something has gone wrong.
        # Re-entrant because the worker can fault while already inside a write.
        self._send_lock = threading.RLock()

        # 20 Hz deadman control worker
        self.control_state = ControlState.DISCONNECTED
        self._last_command: List[int] = list(NEUTRAL_PWMS)
        self._control_stop = threading.Event()
        self._control_thread: Optional[threading.Thread] = None
        self._estop_latched = False
        self.worker_thread: Optional[threading.Thread] = None

        # Packet history & C console stream
        self.packet_log = deque(maxlen=250)
        self.c_stdout_log = deque(maxlen=150)
        self._last_logged_payload: Dict[int, bytes] = {}
        self._last_logged_time: Dict[int, float] = {}

        # Live vehicle state
        self.pwms = list(NEUTRAL_PWMS)
        self.actual_pwms = list(NEUTRAL_PWMS)
        self.solenoid_mask = 0
        self.actual_solenoid_mask = 0
        # Why the last send_solenoids() refused, for the UI to show. None means the
        # last request was accepted (or never made).
        self.last_solenoid_refusal: Optional[str] = None
        self.sim_time_ms = 0
        self.last_rx_monotonic: Dict[int, float] = {}
        # A malformed frame invalidates the live reading but preserves the
        # age of the last decoded sample for diagnostics.
        self.invalid_streams: set[int] = set()
        self.nav_data: Optional[NavTelemetry] = None
        self.env_data: Optional[EnvTelemetry] = None
        self.power_data: Optional[PowerTelemetry] = None
        self.emergency_break_tripped = False
        self.emergency_break_requested = False
        self.frame_count = 0
        self.history_depth: List[float] = []
        self.history_time: List[float] = []

        # End-to-End Pipeline state
        self.pipeline_surface_cmd: Dict[str, Any] = {
            "surge": 0.0, "sway": 0.0, "heave": 0.0,
            "yaw": 0.0, "pitch": 0.0, "roll": 0.0,
            "timestamp_us": 0, "raw_hex": "", "raw_bytes": b"",
        }
        self.pipeline_core_to_surface = self._empty_preview()

    @staticmethod
    def _empty_preview() -> Dict[str, Any]:
        return {
            "timestamp_us": 0,
            "depth": None,
            "temp": None,
            "gyro_x": None,
            "gyro_y": None,
            "gyro_z": None,
            "accel_x": 0.0,
            "accel_y": 0.0,
            "accel_z": SIM_GRAVITY_Z,
            "raw_hex": "",
            "raw_bytes": b"",
        }

    def _sensor_preview(self, nav: NavTelemetry) -> Dict[str, Any]:
        preview = self._empty_preview()
        preview["timestamp_us"] = sample_time_us(nav)
        if nav.depth_available:
            preview["depth"] = nav.depth_meters
        if nav.imu_available:
            preview.update(gyro_x=nav.gyro_x_rad_s, gyro_y=nav.gyro_y_rad_s, gyro_z=nav.gyro_z_rad_s)
        env = self.env_data
        if environment_available(self, env):
            preview["temp"] = env.temperature_c
        if HAVE_PROTOBUF and telemetry_pb2:
            try:
                message = sensor_data(telemetry_pb2, nav, preview["temp"], preview["timestamp_us"])
                if message is not None:
                    raw = message.SerializeToString()
                    preview.update(raw_bytes=raw, raw_hex=raw.hex(" ").upper())
            except (AttributeError, TypeError, ValueError, OverflowError):
                # An incompatible optional schema must not interrupt output feedback.
                pass
        return preview

    def restart_engine(self, settle_s: float = 0.3) -> bool:
        """Restart and reconnect as one operation across dashboard sessions."""
        generation = self._stop_generation
        with self._lifecycle_lock:
            self.stop_server_process()
            time.sleep(settle_s)
            return self._start_server_process(generation) and self.connect()

    def start_server_process(self, *, automatic: bool = False) -> bool:
        """Only an explicit start of a new local engine can release an old stop."""
        return self._start_server_process(None if automatic else self._stop_generation)

    def _start_server_process(self, reset_generation: Optional[int]) -> bool:
        with self._lifecycle_lock:
            # Recheck here in case another tab stopped while we waited.
            if (self.engine_stopped or self.feedback_error) and reset_generation is None:
                return False
            with self.lock:
                if self._estop_latched and reset_generation != self._stop_generation:
                    return False
            if self.server_proc is not None and self.server_proc.poll() is None:
                return True
            executable = server_executable()
            if not executable or self.connected or self.host not in ("127.0.0.1", "localhost"):
                return False
            self.server_proc = None
            try:
                self.server_proc = launch_server(executable, self.port, on_line=self._record_c_output)
            except (OSError, ValueError) as exc:
                self._record_c_output(str(exc))
                return False
            self.engine_stopped = False
            with self.lock:
                if reset_generation == self._stop_generation:
                    self._estop_latched = False
                    self.emergency_break_requested = self.emergency_break_tripped = False
            return True

    def _record_c_output(self, line: str) -> None:
        with self.lock:
            self.c_stdout_log.append(f"[{time.strftime('%H:%M:%S')}] {line}")

    def stop_server_process(self):
        with self._lifecycle_lock:
            self.engine_stopped = True
            self.disconnect()
            stop_server(self.server_proc)
            self.server_proc = None

    def connect(self) -> bool:
        """Wait for this transport's first output status before accepting commands."""
        with self._lifecycle_lock:
            if self.connected:
                return True
            # A previous reader may have exited on its own while the control
            # worker was still sending. Keep its event reachable until it exits.
            self.disconnect()
            if self._control_thread is not None or self.worker_thread is not None:
                return False
            sock = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(SERVER_START_TIMEOUT_S)
                host = "127.0.0.1" if self.server_proc is not None else self.host
                sock.connect((host, self.port))
                sock.setblocking(False)
            except OSError:
                if sock is not None:
                    sock.close()
                return False

            ready = threading.Event()
            with self.lock:
                self.sock = sock
                self.last_rx_monotonic.clear()
                self.invalid_streams.clear()
                self.nav_data = self.env_data = self.power_data = None
                self.history_depth.clear()
                self.history_time.clear()
                self.pipeline_core_to_surface = self._empty_preview()
                self.emergency_break_tripped = self.emergency_break_requested = False
                self.solenoid_mask = 0
                self._last_command = list(NEUTRAL_PWMS)
                self._control_stop = threading.Event()
                self.running = True
                self.worker_thread = threading.Thread(target=self._rx_loop, args=(sock, ready), daemon=True)
                self.worker_thread.start()
            if ready.wait(SERVER_START_TIMEOUT_S) and self.connected:
                return True
            self.disconnect()
            return False

    def disconnect(self):
        with self._lifecycle_lock:
            with self.lock:
                self.running = self.connected = False
                reader, sock = self.worker_thread, self.sock
                self.sock = None
            self.stop_control_loop(send_neutral=False)
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            if reader is not None and reader is not threading.current_thread():
                reader.join(timeout=CONTROL_JOIN_TIMEOUT_S)
                if not reader.is_alive():
                    self.worker_thread = None
            with self.lock:
                self.control_state = ControlState.DISCONNECTED

    def send_surface_pilot_command(self, surge: float, sway: float, heave: float, yaw: float, pitch: float = 0.0, roll: float = 0.0) -> bool:
        """
        Executes the full Topside Surface -> Core -> STM32 pipeline:
        1. Packs Surface Protobuf JoystickCommand.
        2. Computes Core 8-Thruster Allocation Matrix.
        3. Hands CAN ID 0x100 to the 20 Hz control worker.

        This is a deadman input, not a one-shot: while the operator holds the
        axis the worker resends the allocation at 20 Hz, and any STOP / ESTOP /
        disconnect forces neutral.
        """
        timestamp_us = int(time.time() * 1e6)
        raw_pb_bytes = b""

        if HAVE_PROTOBUF and telemetry_pb2:
            try:
                cmd_proto = telemetry_pb2.JoystickCommand(
                    timestamp_us=timestamp_us,
                    forward=float(surge),
                    strafe=float(sway),
                    vertical=float(heave),
                    pitch=float(pitch),
                    roll=float(roll),
                    yaw=float(yaw),
                )
                raw_pb_bytes = cmd_proto.SerializeToString()
            except Exception:
                # The optional schema can be absent or incompatible. Only
                # serialized bytes belong in the wire preview.
                pass

        pwms = compute_thrust_allocation(surge, sway, heave, yaw, pitch, roll)
        with self.lock:
            if self._estop_latched or not self.connected or self.sock is None:
                return False
            self.pipeline_surface_cmd = {
                "surge": surge, "sway": sway, "heave": heave,
                "yaw": yaw, "pitch": pitch, "roll": roll,
                "timestamp_us": timestamp_us,
                "raw_hex": raw_pb_bytes.hex(" ").upper(),
                "raw_bytes": raw_pb_bytes,
            }

        return self.send_pwms(pwms)

    # ------------------------------------------------------------------
    # Transport primitives
    # ------------------------------------------------------------------

    @property
    def output_status_received_monotonic(self) -> Optional[float]:
        """Timestamp shared by the transmitter deadline and the UI readback."""
        return self.last_rx_monotonic.get(CAN_ID_SIL_OUTPUT_STATUS)

    def _feedback_expired(self) -> bool:
        last = self.output_status_received_monotonic
        return last is not None and time.monotonic() - last > HEARTBEAT_TIMEOUT_S

    def _retire_session(self, sock, reason: Optional[str] = None) -> None:
        """Stop refreshing commands on a failed connection without claiming a brake."""
        with self.lock:
            if sock is None or self.sock is not sock:
                return
            self.connected = self.running = False
            self.sock = None
            self.feedback_error = reason
            self.control_state = ControlState.ESTOP if self._estop_latched else ControlState.DISCONNECTED
            self._last_command = list(NEUTRAL_PWMS)
            self.pwms = list(NEUTRAL_PWMS)
            self.solenoid_mask = 0
            stop = self._control_stop
        stop.set()
        try:
            sock.close()
        except OSError:
            pass

    def _send_frame(self, direction: str, can_id: int, payload: bytes, summary: str) -> None:
        """
        Push one complete SIL frame down the wire.

        A blocking or contended send must not stall _rx_loop. Only _send_lock
        is held during sendall, so a 73-byte write
        from the UI thread cannot interleave with a worker write and corrupt the
        framing. Raises OSError if the transport is gone.
        """
        sock = self.sock
        if sock is None or not self.connected:
            raise OSError("SIL transport is not connected")
        frame = pack_sil_can_frame(can_id, payload)
        with self._send_lock:
            # Recheck after waiting behind a writer. The session or feedback
            # may have changed since the user issued the command.
            if self.sock is not sock or not self.connected:
                raise OSError("SIL transport changed before transmission")
            if can_id in (CAN_ID_THRUSTER_CMD, CAN_ID_SOLENOID_CMD) and any(payload):
                if self._estop_latched:
                    return
                if self._feedback_expired():
                    self._retire_session(sock, FEEDBACK_TIMEOUT)
                    raise OSError(FEEDBACK_TIMEOUT)
            sock.sendall(frame)
        self._record_packet(direction, can_id, payload, summary)

    def _send_thruster_frame(self, pwms: List[int]) -> None:
        """Transmit one CAN ID 0x100 frame. Raises OSError on transport failure."""
        channels = list(pwms)
        payload = ThrusterCommand(pwm_us=channels).pack()
        self._send_frame("Core -> STM32", CAN_ID_THRUSTER_CMD, payload, f"PWMs: {channels}")

    # ------------------------------------------------------------------
    # Deadman control state machine
    # ------------------------------------------------------------------

    def _transition_stopped(self, send_neutral: bool = True) -> None:
        """
        Single fail-safe transition shared by worker faults, explicit stop, and
        emergency break, so every exit path behaves identically.

        Never downgrades a latched ESTOP: a socket error arriving after an
        emergency break must not make the UI look safe.
        """
        self._control_stop.set()
        if send_neutral and self.connected and self.sock is not None:
            try:
                self._send_thruster_frame(list(NEUTRAL_PWMS))
            except OSError:
                # The firmware watchdog is the backstop once the transport is
                # gone; there is nothing further this process can transmit.
                self.connected = False
        with self.lock:
            self._last_command = list(NEUTRAL_PWMS)
            # A later edit must not carry an old coil into a new mask.
            # Only incoming feedback can change actual_solenoid_mask.
            self.solenoid_mask = 0
            if self._estop_latched:
                # A latched ESTOP outranks every other transition: a socket
                # error arriving after an emergency break must not make the
                # dashboard look safe again.
                return
            if self.connected and self.sock is not None:
                self.control_state = ControlState.STOPPED
            else:
                self.control_state = ControlState.DISCONNECTED

    def start_control_loop(self) -> bool:
        """
        Start the 20 Hz resend worker, at most once per transport.

        Returns True when a worker is running (including one this call started
        earlier) and False when the transport is down or ESTOP is latched.
        """
        with self.lock:
            if self._estop_latched:
                return False
            if not self.connected or self.sock is None:
                return False
            existing = self._control_thread
            if existing is not None and existing.is_alive():
                return True
            # A fresh event per generation: if a previous worker ever failed to
            # join, clearing the shared event would resurrect its stop signal.
            stop_event = ControlStop()
            self._control_stop = stop_event
            self.control_state = ControlState.RUNNING
            thread = threading.Thread(
                target=self._control_loop,
                args=(stop_event,),
                name=CONTROL_THREAD_NAME,
                daemon=True,
            )
            self._control_thread = thread
            thread.start()
        return True

    def stop_control_loop(self, send_neutral: bool = True) -> bool:
        """
        Signal the worker, join it with a bounded timeout, and force neutral.

        Idempotent, and never writes a frame once the transport is down.
        Returns False only if a worker refused to stop within the join timeout,
        which is a test failure, not a normal outcome.
        """
        with self.lock:
            thread = self._control_thread
            self._control_stop.set()
        joined = True
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=CONTROL_JOIN_TIMEOUT_S)
            joined = not thread.is_alive()
        with self.lock:
            if joined and self._control_thread is thread:
                self._control_thread = None
        # _transition_stopped also sets _control_stop and clears the command; it
        # deliberately does not join, so the worker may call it on its own way out.
        self._transition_stopped(send_neutral=send_neutral)
        return joined

    def request_stop(self) -> bool:
        """
        Operator STOP: cancel the held command and drive the outputs neutral.

        DELIBERATELY leaves ``self.pwms`` and ``self.pipeline_surface_cmd``
        alone, and only neutralises the worker's held command.

        The dashboard reads both of those fields as the value it *seeds* its
        slider widgets from, and it diffs those widgets against a UI-owned
        per-tab baseline rather than against these fields.  That means publishing a
        new value here would not re-arm anything by itself -- the diffs would see
        the seeded sliders already matching it and stay quiet -- but it would still
        be a lie: the operator would see a "commanded target" the board was never
        told.  Consumers depend on these two fields meaning "the operator's
        commanded value, unchanged since they dialled it in", so keep them that way
        and do not reset them here.

        A visible consequence is that after a stop the dashboard still shows the
        pre-stop commanded target while the board reads back neutral.  The real fix
        is to separate the display target from the diff baseline, not to reset
        either field from here.
        """
        return self.stop_control_loop(send_neutral=True)

    @property
    def estop_latched(self) -> bool:
        """
        True while the emergency-break latch is holding.

        A local stop, a recognized incoming stop or an active brake readback
        sets this latch. Check it BEFORE RECONNECTING so an automatic render
        leaves a stopped engine alone. Reconnecting preserves the latch.
        Only a confirmed new engine after an explicit start clears the latch,
        and a newer stop during startup takes priority.

        ``control_state`` cannot answer this question: :meth:`disconnect`
        overwrites it with ``DISCONNECTED`` while leaving the latch set, so a
        latched client can report a non-ESTOP state.
        """
        return self._estop_latched

    def _control_loop(self, stop_event: threading.Event) -> None:
        """
        Resend the last accepted command every CONTROL_PERIOD_S until stopped.

        Pacing is a monotonic deadline, not ``Event.wait(0.05)``. A bare wait
        pays the send duration twice on some ticks and not at all on others, so
        the cadence becomes bursty: a run of over-long gaps followed by a
        catch-up tick with a near-zero gap. Measured with a 12 ms send cost, a
        bare wait spans 12-78 ms per gap while this loop holds 46-64 ms. The
        stop event is only ever used to end the wait early.
        """
        next_tick = time.monotonic()
        while not stop_event.is_set():
            with self.lock:
                if self.control_state is not ControlState.RUNNING:
                    return
                pwms = list(self._last_command)

            if not self.connected or self.sock is None:
                # The transport died under us: stop transmitting immediately and
                # let the firmware watchdog force neutral.
                with self.lock:
                    if not self._estop_latched:
                        self.control_state = ControlState.DISCONNECTED
                return

            try:
                self._send_thruster_frame(pwms)
            except OSError:
                # The socket is already broken, so a neutral frame cannot be
                # delivered; retrying would only spin against a dead transport.
                self.connected = False
                self._transition_stopped(send_neutral=False)
                return
            except Exception:
                # A non-transport fault (a bug, not a dead socket) leaves the
                # transport usable, so the neutral frame must really go out.
                self._transition_stopped(send_neutral=True)
                return

            next_tick += CONTROL_PERIOD_S
            remaining = next_tick - time.monotonic()
            if remaining > 0.0:
                if stop_event.wait(remaining):
                    return
            else:
                # A send overran its own period. Resync instead of firing a
                # catch-up burst; the next deadline is a full period out, so the
                # watchdog is fed as fast as the transport allows without
                # emitting a pair of back-to-back command frames.
                next_tick = time.monotonic()

    def send_pwms(self, pwms: List[int]) -> bool:
        """
        Accept a thruster command, transmit it now, and hold it at 20 Hz.

        Compatibility entry point: the Streamlit UI still calls this.  A
        non-neutral value becomes the worker's held command until
        request_stop(), an emergency break, a transport error, or disconnect.

        An all-neutral value is the operator's All Stop and deliberately does
        NOT keep the worker alive.  A 20 Hz resend refreshes the firmware
        heartbeat, and the heartbeat is the only thing that makes Node 2 release
        the solenoids: ``node2_force_neutral()`` calls ``bsp_solenoid_set(0)`` and
        is called on ``heartbeat_lost``
        (nodes/node2_control_board/Core/Src/app.c).  Resending neutral would
        therefore hold the solenoids energized forever behind a dashboard that
        claims to be running.  So a neutral command goes to ARMED with no
        worker, and the watchdog lapses.

        Returns False when the command was refused (ESTOP latched, or no
        transport).  Raises ``TypeError`` for a non-numeric argument and
        ``ValueError`` for the wrong channel count or an out-of-range,
        non-finite, or fractional value.
        """
        command = ThrusterCommand(pwm_us=pwms)
        validated = command.pwm_us
        neutral = all(value == NEUTRAL_PWM_US for value in validated)
        with self.lock:
            if self._estop_latched:
                return False
            if not self.connected or self.sock is None:
                self.control_state = ControlState.DISCONNECTED
                return False
            self.pwms = list(validated)
            self._last_command = list(validated)
            if not neutral:
                self.control_state = ControlState.RUNNING

        if neutral:
            # stop_control_loop sends the one confirming neutral frame and joins
            # the worker. ARMED must be written *after* it, because
            # _transition_stopped would otherwise overwrite it with STOPPED.
            self.stop_control_loop(send_neutral=True)
            with self.lock:
                if self._estop_latched or not self.connected:
                    return False
                self.control_state = ControlState.ARMED
            return True

        if not self.start_control_loop():
            return False
        try:
            # Send the operator's command straight away so UI response is not
            # quantized to the next 50 ms tick; the worker sustains it after this.
            self._send_thruster_frame(list(validated))
        except OSError:
            self.connected = False
            self._transition_stopped(send_neutral=False)
            return False
        return not self._estop_latched

    def _latch_estop(self) -> None:
        """Inhibit motion locally without waiting for the sender or claiming a board response."""
        with self.lock:
            self._stop_generation += 1
            self._estop_latched = True
            self.control_state = ControlState.ESTOP
            self._last_command = list(NEUTRAL_PWMS)
            self.solenoid_mask = 0
            stop = self._control_stop
        stop.set()

    def request_emergency_break(self) -> bool:
        """
        Trip the authorized emergency break and latch ESTOP.

        Node 2 only accepts 0xAA 0x55 (PR #46), so those bytes are sent exactly
        as the firmware requires. The stop survives reconnects until an
        explicit start successfully launches a fresh local engine.
        """
        self._latch_estop()
        # Stop the worker without a neutral frame first: the emergency frame is
        # the higher-priority message and must be the next thing on the wire.
        self.stop_control_loop(send_neutral=False)
        if not self.connected or self.sock is None:
            return False
        try:
            self._send_frame(
                "Core -> STM32",
                CAN_ID_EMERGENCY_BREAK,
                EMERGENCY_BREAK_SIGNATURE,
                "EMERGENCY STOP REQUEST SENT",
            )
            self.emergency_break_requested = not self.emergency_break_tripped
        except OSError:
            self.connected = False
            return False
        # The board forces neutral the instant it latches; sending the neutral
        # thruster frame as well keeps the dashboard readback and the packet log
        # consistent with what the firmware is doing.
        try:
            self._send_thruster_frame(list(NEUTRAL_PWMS))
        except OSError:
            self.connected = False
            return False
        return True

    def trigger_emergency_break(self) -> bool:
        """
        Backwards-compatible alias for request_emergency_break().

        Kept because the Streamlit UI and existing operator runbooks call this
        name; the authorized 0xAA 0x55 0x01 signature is unchanged.
        """
        return self.request_emergency_break()

    def send_solenoids(self, mask: int) -> bool:
        """
        Send a valid mask. On a conflict leave the command target unchanged
        and return False without sending a frame.
        """
        if not valid_solenoid_mask(mask):
            self.last_solenoid_refusal = "The valve mask must be a ten-bit integer."
            return False
        requested = mask
        valve = conflicting_solenoid_valve(requested)
        if valve is not None:
            self.last_solenoid_refusal = (
                f"refused 0x{requested:03X}: it energises both coils of valve {valve + 1} "
                f"(channels {2 * valve} and {2 * valve + 1}). Sending this mask "
                "would clear all outputs on the solenoid bank. Clear one coil of that pair first."
            )
            return False
        self.last_solenoid_refusal = None
        with self.lock:
            if self._estop_latched:
                self.last_solenoid_refusal = "Emergency stop is latched."
                return False
            if not self.connected or self.sock is None:
                self.last_solenoid_refusal = "No live SIL output snapshot."
                return False
            self.solenoid_mask = requested
        cmd = SolenoidCommand(solenoid_mask=requested)
        payload = cmd.pack()
        try:
            self._send_frame(
                "Core -> STM32", CAN_ID_SOLENOID_CMD, payload, f"Bitmask: 0x{requested:04X}"
            )
        except OSError:
            self.connected = False
            return False
        return not self._estop_latched

    def _record_packet(self, direction: str, can_id: int, payload: bytes, summary: str):
        now = time.monotonic()
        telemetry_ids = {CAN_ID_NAV_TELEMETRY, CAN_ID_ENV_TELEMETRY, CAN_ID_POWER_TELEMETRY}
        if can_id in telemetry_ids:
            last_payload = self._last_logged_payload.get(can_id)
            last_time = self._last_logged_time.get(can_id, 0.0)
            if last_payload == payload and (now - last_time) < 2.0:
                return
            self._last_logged_payload[can_id] = payload
            self._last_logged_time[can_id] = now

        name = CAN_ID_MAP.get(can_id, ("UNKNOWN", ""))[0]
        rec = CanPacketRecord(
            timestamp=time.strftime("%H:%M:%S") + f".{int(time.time()*1000)%1000:03d}",
            direction=direction,
            can_id=can_id,
            name=name,
            dlc=len(payload),
            hex_data=" ".join(f"{b:02X}" for b in payload),
            decoded_summary=summary,
        )
        self.packet_log.append(rec)

    def _rx_loop(self, sock=None, ready: Optional[threading.Event] = None):
        sock = self.sock if sock is None else sock
        buf = bytearray()
        starting = ready is not None
        feedback_error = None
        while self.running and (starting or self.connected) and sock is not None and self.sock is sock:
            try:
                rlist, _, _ = select.select([sock], [], [], 0.05)
                if self._feedback_expired():
                    feedback_error = FEEDBACK_TIMEOUT
                    break
                if not rlist:
                    continue
                chunk = sock.recv(SIL_PACKET_SIZE * 4)
                if not chunk:
                    break
                for can_id, payload in read_sil_frames(buf, chunk):
                    self.frame_count += 1
                    summary = ""

                    if can_id == CAN_ID_SIL_OUTPUT_STATUS:
                        # A truncated capture supplies no new evidence. Keep
                        # reading without extending the last valid deadline.
                        if len(payload) < SIL_OUTPUT_STATUS_STRUCT.size:
                            continue
                        try:
                            actual_pwms, brake_active, actual_solenoids, sim_time_ms = unpack_sil_output_status(
                                payload, validate=True
                            )
                            advanced = (self.output_status_received_monotonic is None
                                        or sil_tick_advanced(self.sim_time_ms, sim_time_ms))
                        except ValueError as exc:
                            feedback_error = str(exc)
                            break
                        self.actual_pwms = actual_pwms
                        self.emergency_break_tripped = brake_active
                        self.emergency_break_requested = self.emergency_break_requested and not brake_active
                        if brake_active and not self._estop_latched:
                            self._latch_estop()
                        self.actual_solenoid_mask = actual_solenoids
                        self.sim_time_ms = sim_time_ms
                        if advanced:
                            self.last_rx_monotonic[can_id] = time.monotonic()
                        summary = (
                            f"Actual PWM: {actual_pwms}; brake={brake_active}; "
                            f"solenoids=0x{actual_solenoids:03X}; sim={sim_time_ms} ms"
                        )

                    elif can_id == CAN_ID_NAV_TELEMETRY:
                        try:
                            nav = NavTelemetry.unpack(payload)
                        except ValueError:
                            self.invalid_streams.add(can_id)
                            self.nav_data = None
                            self.pipeline_core_to_surface = self._empty_preview()
                            continue
                        summary = f"Depth: {nav.depth_label}"
                        if nav.imu_available:
                            summary += (f", YawRate: {nav.gyro_z_rad_s:.3f} rad/s, "
                                        f"Q:({nav.q_w:.2f},{nav.q_x:.2f},{nav.q_y:.2f},{nav.q_z:.2f})")
                        else:
                            summary += ", IMU unavailable"
                        if nav.depth_available:
                            self.history_depth.append(nav.depth_meters)
                            self.history_time.append(time.time())
                            if len(self.history_depth) > 100:
                                self.history_depth.pop(0)
                                self.history_time.pop(0)

                        preview = self._sensor_preview(nav)
                        with self.lock:
                            self.nav_data = nav
                            self.pipeline_core_to_surface = preview

                    elif can_id == CAN_ID_ENV_TELEMETRY:
                        try:
                            env = EnvTelemetry.unpack(payload)
                        except ValueError:
                            self.invalid_streams.add(can_id)
                            continue
                        self.env_data = env
                        summary = f"Pres: {env.pressure_hpa:.1f}hPa, Hum: {env.humidity_pct:.1f}%, Leak: 0x{env.leak_flags:02X}"
                    elif can_id == CAN_ID_POWER_TELEMETRY:
                        try:
                            pwr = PowerTelemetry.unpack(payload)
                        except ValueError:
                            self.invalid_streams.add(can_id)
                            continue
                        self.power_data = pwr
                        summary = (
                            f"48V Rail: {pwr.tether_voltage_mv/1000:.1f}V @ {pwr.tether_current_ma/1000:.1f}A, "
                            f"Max temp: {pwr.pcb_temp_c_tenths/10:.1f}C, Flags: 0x{pwr.status_flags:04X}"
                        )

                    elif can_id in (CAN_ID_EMERGENCY_BREAK, CAN_ID_EFUSE_FAULT_ALERT):
                        if is_stop_request(can_id, payload):
                            self._latch_estop()
                            self.emergency_break_requested = not self.emergency_break_tripped
                            summary = "Emergency stop request" if can_id == CAN_ID_EMERGENCY_BREAK else "eFuse fault alert"
                        else:
                            summary = "Invalid stop signature"

                    if can_id != CAN_ID_SIL_OUTPUT_STATUS:
                        self.last_rx_monotonic[can_id] = time.monotonic()
                        self.invalid_streams.discard(can_id)
                    self._record_packet("STM32 -> Core", can_id, payload, summary)

                # Process the whole batch, including any stop alert following
                # the first snapshot, before publishing the connection.
                if feedback_error:
                    break
                if starting and self.output_status_received_monotonic is not None:
                    with self.lock:
                        if not self.running or self.sock is not sock:
                            break
                        self.control_state = ControlState.ESTOP if self._estop_latched else ControlState.ARMED
                        self.feedback_error = None
                        self.connected = True
                        starting = False
                    ready.set()
            except Exception:
                break
        self._retire_session(sock, feedback_error)
        if ready is not None:
            ready.set()
