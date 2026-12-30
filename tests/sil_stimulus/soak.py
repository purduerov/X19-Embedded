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
    ROV_HEARTBEAT_TIMEOUT_MS, ROV_NUM_SOLENOID_CHANNELS, ROV_NUM_THRUSTERS,
    ROV_PWM_STOP_US,
    ROV_THRUSTER_SLEW_UNITS_PER_SEC,
)

DEFAULT_SEED = 341
TICK_MS = 10
ARMING_MS = 3000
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
        self.elapsed_ms = 0
        self.counts = dict(snapshots=0, nav=0, environment=0, power=0, watchdog_stops=0, reconnections=0)
        self.last_seen = dict(nav=0, environment=0, power=0)

    def _telemetry(self, frame_id, payload):
        if frame_id == can.CAN_ID_NAV_TELEMETRY:
            channel = "nav"
            nav = can.NavTelemetry.unpack(payload)
            values = (nav.q_w, nav.q_x, nav.q_y, nav.q_z, nav.gyro_x_rad_s,
                      nav.gyro_y_rad_s, nav.gyro_z_rad_s, nav.depth_meters)
            if not all(map(math.isfinite, values)):
                raise SoakFailure(f"Non-finite navigation data: {nav}")
        elif frame_id == can.CAN_ID_ENV_TELEMETRY:
            channel = "environment"
            env = can.EnvTelemetry.unpack(payload)
            if not env.measurement_available or env.leak_flags:
                raise SoakFailure(f"Unexpected enclosure reading: {env}")
        elif frame_id == can.CAN_ID_POWER_TELEMETRY:
            channel = "power"
            can.PowerTelemetry.unpack(payload)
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
            self._telemetry(frame_id, payload)
        else:
            raise SoakFailure("Missing SIL output snapshots")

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
    started_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
    start = time.monotonic()
    report_at = start + 300
    try:
        with server:
            if listener_banner(server.port) not in server.server_output():
                raise SoakFailure("Cannot confirm ownership of the loopback listener")
            if _server_digest(selected) != digest:
                raise SoakFailure("Simulator binary changed during startup")
            with connection(server, monitor) as (send, read):
                if monitor.last.tick >= ARMING_MS:
                    raise SoakFailure("First snapshot arrived after the arming window")
                while monitor.last.tick < ARMING_MS:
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
                            print(f"{now-start:.0f}s  {monitor.counts}", file=sys.stderr, flush=True)
                            report_at = now + 300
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
            if not server.is_running:
                raise SoakFailure("Simulator exited before the final output checks completed")
    except (OSError, RuntimeError, ValueError) as exc:
        raise SoakFailure(f"{exc}\nserver={selected} sha256={digest}\nseed={seed} counts={monitor.counts}\n"
                          f"{server.server_output()[-1200:]}") from exc
    return dict(monitor.counts, seed=seed, server=str(selected), server_sha256=digest,
                started_utc=started_utc, requested_seconds=seconds, drive_seconds=round(drive_seconds, 6),
                simulated_ms=monitor.elapsed_ms,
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
