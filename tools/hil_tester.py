#!/usr/bin/env python3
"""
Purdue ROV Hardware-In-the-Loop (HIL) Automated CAN FD Test Bench.
Executes physical bus timing and telemetry checks against live STM32 nodes.
Purdue ROV 2026-2027.
"""

import argparse
import struct
import sys
import time

try:
    import can
except ImportError:
    can = None

CAN_ID_THRUSTER_CMD = 0x100
CAN_ID_NAV_TELEMETRY = 0x200


def _sample_nav(bus, deadline: float, *, exclusive: bool) -> tuple[int, float]:
    """Count complete navigation frames and abort on a bus fault or emergency."""
    count = 0
    last_nav = float("-inf")
    while (remaining := deadline - time.monotonic()) > 0:
        msg = bus.recv(timeout=min(0.05, remaining))
        if msg is None:
            continue
        if msg.is_error_frame:
            raise RuntimeError("CAN error frame received")
        if msg.is_extended_id or msg.is_remote_frame:
            continue
        if msg.arbitration_id in (0x001, 0x005):
            raise RuntimeError("emergency or power fault on the bus")
        if exclusive and msg.arbitration_id == CAN_ID_THRUSTER_CMD:
            raise RuntimeError("another controller is sending thrust commands")
        if msg.arbitration_id == CAN_ID_NAV_TELEMETRY and msg.is_fd and len(msg.data) == 48:
            count += 1
            last_nav = time.monotonic()
    return count, last_nav


def _thrust_frame(magnitude: int):
    if not 0 <= magnitude <= 100:
        raise ValueError("bench command must be between 0 and 100")
    return can.Message(
        arbitration_id=CAN_ID_THRUSTER_CMD,
        data=struct.pack("<8h", *([magnitude] * 4 + [-magnitude] * 4)),
        is_extended_id=False,
        is_fd=True,
        bitrate_switch=True,
    )


def _exercise_thrust(bus, last_nav: float) -> None:
    # No background task can keep sending if this process stalls or exits.
    command, neutral = _thrust_frame(100), _thrust_frame(0)
    end = time.monotonic() + 0.5
    sent = 0
    try:
        while sent < 50 and (now := time.monotonic()) < end:
            if now - last_nav > 0.1:
                raise RuntimeError("navigation telemetry stopped")
            bus.send(command, timeout=0.01)
            sent += 1
            _, newest = _sample_nav(bus, min(end, now + 0.01), exclusive=True)
            last_nav = max(last_nav, newest)
    finally:
        bus.send(neutral, timeout=0.01)
    if sent < 40:
        raise RuntimeError(f"only {sent} command frames submitted in the 0.5 s trial")
    print(f"  [PASS] Submitted {sent} thrust frames and a final neutral command.")


def run_hil_test(interface: str, *, actuate: bool = False, require_watchdog: bool = False) -> bool:
    print("[UNSUPPORTED] The vehicle protocol has no physical actuator readback for the watchdog.")
    if require_watchdog:
        print("[FAIL] Watchdog evidence was required. No commands were sent.")
        return False
    if can is None:
        print("[FAIL] python-can is missing. Install the can extra.")
        return False

    print(f"[TEST] Sampling navigation telemetry on {interface} for 2 seconds.")
    try:
        bus = can.Bus(channel=interface, interface="socketcan", fd=True)
    except Exception as exc:
        print(f"[FAIL] Could not connect to CAN interface {interface}: {exc}")
        return False

    try:
        count, last_nav = _sample_nav(bus, time.monotonic() + 2.0, exclusive=actuate)
        if count < 160 or time.monotonic() - last_nav > 0.1:
            print(f"[FAIL] Need a live navigation stream at 80 Hz or faster. Received {count} frames.")
            return False
        print(f"[PASS] Received {count} navigation frames ({count / 2:.1f} Hz).")
        if actuate:
            _exercise_thrust(bus, last_nav)
        else:
            print("[SKIP] Thruster transmission disabled. Listening only.")
        return True
    except Exception as exc:
        print(f"[FAIL] CAN bench check failed: {exc}")
        return False
    finally:
        try:
            bus.shutdown()
        except Exception as exc:
            print(f"[WARN] Failed to close CAN interface {interface}: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check navigation telemetry on a configured CAN FD bus.")
    parser.add_argument("--interface", default="can0", help="CAN interface (default: can0)")
    parser.add_argument(
        "--actuate", action="store_true",
        help="Drive eight thrusters at +/-100 for up to 0.5 s. Only for an isolated, secured bench.",
    )
    parser.add_argument(
        "--require-watchdog", action="store_true",
        help="Fail without transmitting if no physical watchdog readback is available.",
    )
    args = parser.parse_args()
    passed = run_hil_test(args.interface, actuate=args.actuate, require_watchdog=args.require_watchdog)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
