"""Drive a private native SIL process for repeated command and watchdog cycles.

Run with python -m tests.sil_stimulus.soak --seconds 600 from the workspace
root. No CAN backend, attach mode or external destination is available.
"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import random
import sys
import time
from typing import NamedTuple
import unittest

from tests.sil_stimulus.sil_test_support import SilServerProcess, require_server_executable
from tools.rov_can import protocol as can
from tools.rov_can.sil import listener_banner
from tools.rov_params import (
    ROV_ESC_ARMING_TIME_MS,
    ROV_HEARTBEAT_TIMEOUT_MS, ROV_NUM_SOLENOID_CHANNELS, ROV_NUM_THRUSTERS,
    ROV_PWM_STOP_US,
    ROV_THRUSTER_SLEW_UNITS_PER_SEC,
)

DEFAULT_SEED = 341
REPORT_INTERVAL_S = 300
MOCK_LOGIC_RAIL = (5200, 2500)  # mV, mA on the private simulator
TICK_MS = 10
COMMAND_WAIT_TICKS = 1000 // TICK_MS
NEUTRAL = [ROV_PWM_STOP_US] * ROV_NUM_THRUSTERS
UINT32_MASK = 0xFFFFFFFF


class SoakFailure(RuntimeError):
    """A simulated output, clock or telemetry stream violated its contract."""


class Snapshot(NamedTuple):
    pwm: list[int]
    brake: bool
    coils: int
    tick: int

    @property
    def neutral(self):
        return self.pwm == NEUTRAL and self.coils == 0


class Monitor:
    """Read and check every snapshot without accumulating a history in memory."""

    def __init__(self):
        self.last = None
        self._last_wall_ns = None
        self._max_wall_gap_ns = 0
        self._gap_after_tick = None
        self.elapsed_ms = 0
        self.counts = dict(snapshots=0, nav=0, environment=0, power=0, power_ready=0,
                           power_stopped=0, watchdog_stops=0, reconnections=0)
        self.last_seen = dict(nav=0, environment=0, power=0)
        self.last_nav_us = None
        self.depth_valid = False
        self.enabled = 0

    def statistics(self):
        return dict(self.counts, simulated_ms=self.elapsed_ms,
                    max_wall_gap_ms=round(self._max_wall_gap_ns / 1e6, 3),
                    gap_after_tick_ms=self._gap_after_tick)

    def _check_navigation(self, payload):
        nav = can.NavTelemetry.unpack(payload)
        quat = (nav.q_w, nav.q_x, nav.q_y, nav.q_z)
        values = (*quat, nav.gyro_x_rad_s, nav.gyro_y_rad_s, nav.gyro_z_rad_s, nav.depth_meters)
        if not all(map(math.isfinite, values)):
            raise SoakFailure(f"Non-finite navigation data: {nav}")
        # No time master is attached. The 64-bit vehicle timestamp and the
        # preceding snapshot come from the same step of the virtual clock.
        if (len(payload) != 48 or nav.timestamp_us % 1000
                or (nav.timestamp_us // 1000) & UINT32_MASK != self.last.tick
                or (self.last_nav_us is not None and nav.timestamp_us <= self.last_nav_us)):
            raise SoakFailure(f"Invalid navigation time {nav.timestamp_us} us at {self.last.tick} ms")
        if nav.imu_status != 3 or abs(sum(x * x for x in quat) - 1.0) > 1e-3:
            raise SoakFailure(f"Invalid simulated IMU: {nav}")
        if nav.depth_status == 1 and nav.depth_available:
            self.depth_valid = True
        elif nav.depth_status != 2 or self.depth_valid or self.elapsed_ms >= 200:
            raise SoakFailure(f"Lost simulated depth: {nav}")
        self.last_nav_us = nav.timestamp_us

    def _check_power(self, payload):
        """Check Node 3 against the private mock plant, including startup and shutdown."""
        power = can.PowerTelemetry.unpack(payload)
        loads = power.v12_current_ma
        if (len(payload) != 20 or power.tether_voltage_mv != 48000
                or (power.v5_voltage_mv, power.v5_current_ma) != MOCK_LOGIC_RAIL
                or power.status_flags != int(self.last.brake)):
            raise SoakFailure(f"Unexpected power report at {self.last.tick} ms: {power}")

        # In mock_physics.c two idle thrusters draw 400 mA. Even the marker
        # at +/-121 us draws less than 4 A per pair. At 4 A the model's
        # steady-state rise above 25 C is 4^2 * 0.008 * 15 = 1.92 C.
        if (any(ma and not 400 <= ma <= 4000 for ma in loads)
                or not 250 <= power.pcb_temp_c_tenths <= 270):
            raise SoakFailure(f"Implausible simulated load or temperature: {power}")
        # The firmware computes converter output power, including 20 mV/A
        # droop, plus logic power. Allow 2 mA for PMBus and wire rounding.
        watts = power.v5_voltage_mv * power.v5_current_ma / 1e6
        for ma in loads:
            amps = ma / 1000
            watts += (12 - 0.02 * amps) * amps
        expected_ma = watts * 1e6 / power.tether_voltage_mv
        if abs(power.tether_current_ma - expected_ma) > 2:
            raise SoakFailure(f"Expected {expected_ma:.2f} mA of simulated tether current: {power}")

        active = sum(ma > 0 for ma in loads)
        if self.last.brake:
            if active:
                raise SoakFailure(f"Converter load persisted after the simulated stop: {power}")
            self.counts["power_stopped"] += 1
            return

        # One-way startup, with a 500 ms logic dwell and 50 ms stagger.
        # Restrict the absolute tick check to startup so wrap remains valid.
        if (active < self.enabled or any(loads[active:])
                or (self.elapsed_ms < 1000 and self.last.tick < 500 and active)
                or (self.elapsed_ms >= 1000 and active != len(loads))):
            raise SoakFailure(f"Invalid converter sequence at {self.last.tick} ms: {loads}")
        self.enabled = active
        if active == len(loads):
            self.counts["power_ready"] += 1

    def _telemetry(self, frame_id, payload):
        if frame_id == can.CAN_ID_NAV_TELEMETRY:
            channel = "nav"
            self._check_navigation(payload)
        elif frame_id == can.CAN_ID_ENV_TELEMETRY:
            channel = "environment"
            env = can.EnvTelemetry.unpack(payload)
            if (len(payload) != 20 or env.enclosure_status != "OK"
                    or (env.rail_voltage_mv, env.rail_current_ma) != MOCK_LOGIC_RAIL):
                raise SoakFailure(f"Unexpected enclosure reading: {env}")
        elif frame_id == can.CAN_ID_POWER_TELEMETRY:
            channel = "power"
            self._check_power(payload)
        else:
            return
        self.last_seen[channel] = self.elapsed_ms
        self.counts[channel] += 1

    def read(self, stream, *, reconnect=False):
        # A peer that sends only telemetry must not keep a failed run alive.
        for _ in range(128):
            frame = stream.read(can.SIL_PACKET_SIZE)
            if len(frame) != can.SIL_PACKET_SIZE:
                raise SoakFailure(f"Incomplete SIL frame ({len(frame)} bytes)")
            frame_id, payload = can.unpack_sil_can_frame(frame)
            if frame_id == can.CAN_ID_SIL_OUTPUT_STATUS:
                break
            if self.last is None:
                raise SoakFailure("Telemetry arrived before the first output snapshot")
            self._telemetry(frame_id, payload)
        else:
            raise SoakFailure("Missing SIL output snapshots")

        # Wall time includes periods when the host is suspended on macOS.
        # Clock corrections can also change it. Keep this diagnostic separate
        # from the simulator tick and all output and timing assertions.
        wall_ns = time.time_ns()
        if self.last is not None and wall_ns - self._last_wall_ns > self._max_wall_gap_ns:
            self._max_wall_gap_ns = wall_ns - self._last_wall_ns
            self._gap_after_tick = self.last.tick
        self._last_wall_ns = wall_ns
        try:
            state = Snapshot(*can.unpack_sil_output_status(payload, validate=True))
        except ValueError as exc:
            raise SoakFailure(f"Invalid simulated outputs: {exc}") from exc
        if self.last is not None:
            delta = (state.tick - self.last.tick) & UINT32_MASK
            if delta != TICK_MS and not (reconnect and 0 < delta <= 2000 and delta % TICK_MS == 0):
                raise SoakFailure(f"Unexpected tick interval {delta} ms after {self.last.tick} ms")
            self.elapsed_ms += delta
            if self.last.brake and not state.brake:
                raise SoakFailure(f"Emergency latch cleared at {state.tick} ms")
            # The mock PWM view maps two signed throttle units to one us.
            # A watchdog or latched stop can return all outputs to neutral immediately.
            limit = math.ceil(ROV_THRUSTER_SLEW_UNITS_PER_SEC * delta / 2000)
            if not state.neutral and any(abs(a - b) > limit for a, b in zip(self.last.pwm, state.pwm)):
                raise SoakFailure(f"Excessive throttle step: {self.last} -> {state}")
        self.last = state
        self.counts["snapshots"] += 1
        for channel, last in self.last_seen.items():
            if self.elapsed_ms - last > (200 if channel == "nav" else 2200):
                raise SoakFailure(f"Stale {channel} telemetry at {state.tick} ms")
        return state


def thrusters(pwm):
    return can.pack_sil_can_frame(can.CAN_ID_THRUSTER_CMD, can.ThrusterCommand(pwm_us=pwm).pack())


def coils(mask):
    return can.pack_sil_can_frame(can.CAN_ID_SOLENOID_CMD, mask.to_bytes(2, "little"))


@contextmanager
def connection(server, monitor):
    with server.connect_socket() as sock, sock.makefile("rb") as stream:
        monitor.read(stream, reconnect=True)
        yield sock.sendall, lambda: monitor.read(stream)


def drive(send, read, target, mask):
    """Keep a 20 Hz command stream until all eight ramps and the valve settle."""
    command = thrusters(target) + coils(mask)
    for attempt in range(COMMAND_WAIT_TICKS):
        if attempt % 5 == 0:
            send(command)
        state = read()
        if state.brake:
            raise SoakFailure(f"Unexpected brake during drive: {state}")
        if state.pwm == target and state.coils == mask:
            return
    raise SoakFailure(f"Did not reach {target}, mask {mask:#x}: {state}")


def wait_for_marker(read, marker, expected_mask):
    """Check the first simulation tick that proves an ordered command was consumed."""
    # This bounds the TCP exchange including already-buffered snapshots.
    # The separate watchdog assertion starts at the first confirmed tick.
    for _ in range(COMMAND_WAIT_TICKS):
        state = read()
        if state.brake or state.neutral:
            raise SoakFailure(f"Outputs stopped before the command marker: {state}")
        if state.pwm == marker:
            if state.coils != expected_mask:
                raise SoakFailure(f"Coil interlock expected {expected_mask:#x} on the marker tick: {state}")
            return
    raise SoakFailure(f"No command marker in the response window: {state}")


def watchdog_cycle(send, read, target, channel):
    mask = 1 << channel
    drive(send, read, target, mask)
    marker = target.copy()
    marker[0] += 1
    # TCP preserves order. A queued snapshot can predate the conflicting mask.
    # A one-us change on a settled channel proves the following heartbeat
    # arrived. Both coils must already be released on that very snapshot.
    conflict = mask | (1 << (channel ^ 1))
    oversized = can.pack_sil_can_frame(can.CAN_ID_SOLENOID_CMD, mask.to_bytes(8, "little"))
    for malformed in (coils(conflict), oversized):
        send(malformed + thrusters(marker))
        wait_for_marker(read, marker, 0)
        drive(send, read, target, mask)

    # Anchor expiry to the accepted heartbeat, independent of host scheduling.
    send(thrusters(marker))
    wait_for_marker(read, marker, mask)
    for step in range(1, ROV_HEARTBEAT_TIMEOUT_MS // TICK_MS + 2):
        if step == ROV_HEARTBEAT_TIMEOUT_MS // (2 * TICK_MS):
            send(can.pack_sil_can_frame(can.CAN_ID_THRUSTER_CMD, b"\x00")
                 + can.pack_sil_can_frame(can.CAN_ID_THRUSTER_CMD, bytes(20)))
        state = read()
        expired = step * TICK_MS > ROV_HEARTBEAT_TIMEOUT_MS
        if state.brake or (expired and not state.neutral) or (
            not expired and (state.pwm != marker or state.coils != mask)
        ):
            raise SoakFailure(f"Watchdog mismatch after {step * TICK_MS} ms: {state}")


def _server_digest(executable: Path) -> str:
    digest = hashlib.sha256()
    with executable.open("rb") as binary:
        for chunk in iter(lambda: binary.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(seconds: float, *, seed: int = DEFAULT_SEED, executable: Path | None = None) -> dict:
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("seconds must be positive and finite")
    rng = random.Random(seed)
    monitor = Monitor()
    selected = (require_server_executable() if executable is None else executable).resolve()
    digest = _server_digest(selected)
    server = SilServerProcess(selected, quiet=True)
    launch = dict(server=str(selected), server_sha256=digest, seed=seed, requested_seconds=seconds,
                  started_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    start = time.monotonic()
    report_at = start + REPORT_INTERVAL_S
    try:
        with server:
            if listener_banner(server.port) not in server.server_output():
                raise SoakFailure("Cannot confirm ownership of the loopback listener")
            if _server_digest(selected) != digest:
                raise SoakFailure("Simulator binary changed during startup")
            # An incremental build can replace the executable just before
            # launch. Record the verified binary while the test is running.
            print(json.dumps(dict(event="soak_started", **launch), sort_keys=True), file=sys.stderr, flush=True)
            with connection(server, monitor) as (send, read):
                if monitor.last.tick >= ROV_ESC_ARMING_TIME_MS:
                    raise SoakFailure("First snapshot arrived after the arming window")
                while monitor.last.tick < ROV_ESC_ARMING_TIME_MS:
                    if not monitor.last.neutral or monitor.last.brake:
                        raise SoakFailure(f"Unexpected output during arming: {monitor.last}")
                    read()

            drive_start = time.monotonic()
            until = drive_start + seconds
            while True:
                with connection(server, monitor) as (send, read):
                    monitor.counts["reconnections"] += 1
                    if not monitor.last.neutral or monitor.last.brake:
                        raise SoakFailure(f"Expected a neutral reconnect: {monitor.last}")
                    for _ in range(50):
                        target = [ROV_PWM_STOP_US + rng.choice((-1, 1)) * rng.randint(18, 120)
                                  for _ in range(ROV_NUM_THRUSTERS)]
                        watchdog_cycle(send, read, target, rng.randrange(ROV_NUM_SOLENOID_CHANNELS))
                        monitor.counts["watchdog_stops"] += 1
                        now = time.monotonic()
                        if now >= report_at:
                            progress = dict(
                                monitor.statistics(), event="soak_progress",
                                drive_seconds=round(now - drive_start, 6), elapsed_seconds=round(now - start, 3),
                            )
                            print(json.dumps(progress, sort_keys=True), file=sys.stderr, flush=True)
                            report_at = now + REPORT_INTERVAL_S
                        if now >= until:
                            break
                    if now >= until:
                        drive_seconds = now - drive_start
                        drive(send, read, target, 1)
                        send(can.pack_sil_can_frame(can.CAN_ID_EMERGENCY_BREAK, can.EMERGENCY_FRAME))
                        if not any(read().brake for _ in range(10)):
                            raise SoakFailure("Emergency stop did not latch")
                        break
            with connection(server, monitor) as (send, read):
                monitor.counts["reconnections"] += 1
                send(thrusters(target) + coils(1))
                for _ in range(30):
                    read()  # The monitor enforces neutral outputs and a persistent latch.
            if not monitor.counts["power_ready"] or not monitor.counts["power_stopped"]:
                raise SoakFailure("Missing Node 3 load evidence before or after the simulated stop")
            if not server.is_running:
                raise SoakFailure("Simulator exited before the final output checks completed")
    except (OSError, RuntimeError, ValueError) as exc:
        failure = dict(monitor.statistics(), **launch, event="soak_failed", error=str(exc),
                       elapsed_seconds=round(time.monotonic() - start, 3))
        print(json.dumps(failure, sort_keys=True), file=sys.stderr, flush=True)
        raise SoakFailure(f"{exc}\nserver={selected} sha256={digest}\nseed={seed} counts={monitor.counts}\n"
                          f"{server.server_output()[-1200:]}") from exc
    return dict(monitor.statistics(), **launch, drive_seconds=round(drive_seconds, 6),
                elapsed_seconds=round(time.monotonic() - start, 3), brake_latched=monitor.last.brake)


def print_report(seconds: float, seed: int, *, executable: Path | None = None) -> int:
    """Reserve stdout for the completed JSON result, including the exact server build."""
    try:
        result = run(seconds, seed=seed, executable=executable)
    except (OSError, SoakFailure, ValueError, unittest.SkipTest) as exc:
        print(f"Simulation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=30, help="Minimum drive time, excluding arming and final stop")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    return print_report(args.seconds, args.seed)


if __name__ == "__main__":
    sys.exit(main())
