"""`rov can ...` - sniff and stimulate the vehicle CAN bus (real or simulated)."""

from __future__ import annotations

import argparse
import math
import sys
import time
from typing import List, Optional

from . import protocol as P
from .pacing import command_sleep
from .transport import SocketCanTransport, checked_payload, open_transport
from tools.rov_params import (
    ROV_NUM_THRUSTERS,
    ROV_THROTTLE_MAX,
    ROV_THROTTLE_MIN,
    ROV_THROTTLE_STOP,
)

THROTTLE_MIN, THROTTLE_STOP, THROTTLE_MAX = ROV_THROTTLE_MIN, ROV_THROTTLE_STOP, ROV_THROTTLE_MAX
ESTOP_FRAME = P.EMERGENCY_FRAME


def _seconds_error(seconds: float) -> str | None:
    if not math.isfinite(seconds) or seconds < 0:
        return "--seconds must be finite and non-negative"
    return None


def _pwm_error(values: List[int], hz: float, seconds: float) -> str | None:
    if len(values) not in (1, ROV_NUM_THRUSTERS):
        return f"give 1 value (all channels) or {ROV_NUM_THRUSTERS} values"
    if any(not isinstance(v, int) or isinstance(v, bool) for v in values):
        return "throttle values must be signed integers"
    bad = [v for v in values if not THROTTLE_MIN <= v <= THROTTLE_MAX]
    if bad:
        return f"{bad} outside {THROTTLE_MIN}..{THROTTLE_MAX} (stop is {THROTTLE_STOP})"
    if not math.isfinite(hz) or hz <= 0:
        return "--hz must be finite and greater than zero"
    return _seconds_error(seconds)


def _error(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 2


def cmd_sniff(t, seconds: float) -> int:
    from tools.can_sniffer import decode_frame, decode_msg

    if error := _seconds_error(seconds):
        return _error(error)
    end = time.monotonic() + seconds if seconds > 0 else None
    n = 0
    print("sniffing" + (f" for {seconds:g}s" if end else " (Ctrl+C to stop)"))
    try:
        while True:
            timeout = 0.5 if end is None else min(0.5, end - time.monotonic())
            if timeout <= 0:
                break
            if isinstance(t, SocketCanTransport):
                frame = t.receive_message(timeout, on_filtered=decode_msg)
            else:
                frame = t.receive_message(timeout)
            if frame is None:
                continue
            n += 1
            can_id, data = frame
            decode_frame(can_id, data, time.time())
    except KeyboardInterrupt:
        pass
    print(f"{n} frame(s) seen")
    return 0 if n else 1


def cmd_estop(t) -> int:
    t.send_message(P.CAN_ID_EMERGENCY_BREAK, ESTOP_FRAME)
    print(f"sent emergency break 0x{P.CAN_ID_EMERGENCY_BREAK:03X} {ESTOP_FRAME.hex(' ')}")
    return 0


def cmd_pwm(t, values: List[int], hz: float, seconds: float) -> int:
    if error := _pwm_error(values, hz, seconds):
        return _error(error)
    if len(values) == 1:
        values = values * ROV_NUM_THRUSTERS
    payload = P.ThrusterCommand(throttle=values).pack()
    period = 1.0 / hz
    end = time.monotonic() + seconds
    sent = 0
    try:
        while (iter_start := time.monotonic()) < end:
            t.send_message(P.CAN_ID_THRUSTER_CMD, payload)
            sent += 1
            remaining = min(end, iter_start + period) - time.monotonic()
            if remaining > 0:
                command_sleep(remaining)
    finally:
        t.send_message(P.CAN_ID_THRUSTER_CMD, P.ThrusterCommand(throttle=[THROTTLE_STOP] * ROV_NUM_THRUSTERS).pack())
    print(f"sent {sent} thruster frame(s) {values}, then sent {THROTTLE_STOP} on all channels")
    return 0


def build_parser(p: Optional[argparse.ArgumentParser] = None) -> argparse.ArgumentParser:
    p = p or argparse.ArgumentParser(prog="rov can")
    target = p.add_mutually_exclusive_group()
    # Older argparse can treat an explicit value identical to the default
    # as omitted for mutual exclusion. Apply the default after parsing.
    target.add_argument("-i", "--interface", help="SocketCAN interface (default can0)")
    target.add_argument("--sil", metavar="HOST[:PORT]", help="use the SIL bridge, with :PORT for loopback")
    sub = p.add_subparsers(dest="can_action", required=True)
    timing = sub.add_parser("timing", help="check CAN clock and bit timing offline")
    timing.add_argument("--shared-bus", action="store_true", help="require matching C542 and G474 FD rates")
    s = sub.add_parser("sniff", help="decode live traffic")
    s.add_argument("-t", "--seconds", type=float, default=0, help="stop after N seconds (default: until Ctrl+C)")
    sub.add_parser("estop", help="broadcast emergency break (0x001)")
    w = sub.add_parser("pwm", help="send signed throttle (0x100, -1000..1000) and a final zero command")
    w.add_argument("values", type=int, nargs="+", help="one value for all 8 channels, or 8 values (-1000..1000)")
    w.add_argument("--hz", type=float, default=50.0)
    w.add_argument("-t", "--seconds", type=float, default=1.0)
    r = sub.add_parser("send", help="send one raw frame")
    r.add_argument("can_id", type=lambda x: int(x, 0))
    r.add_argument("hexdata")
    return p


def run(args: argparse.Namespace) -> int:
    if args.can_action == "timing":
        from .timing import check_timing

        return check_timing(args.shared_bus)
    # Validate before opening either connection, including requests that would
    # otherwise claim an existing simulation's only client slot.
    if args.can_action == "pwm" and (error := _pwm_error(args.values, args.hz, args.seconds)):
        return _error(error)
    if args.can_action == "sniff" and (error := _seconds_error(args.seconds)):
        return _error(error)
    try:
        if args.can_action == "send":
            data = checked_payload(args.can_id, bytes.fromhex(args.hexdata), physical=args.sil is None)
        interface = "can0" if args.interface is None else args.interface
        with open_transport(interface, args.sil) as t:
            if args.can_action == "sniff":
                return cmd_sniff(t, args.seconds)
            if args.can_action == "estop":
                return cmd_estop(t)
            if args.can_action == "pwm":
                return cmd_pwm(t, args.values, args.hz, args.seconds)
            if args.can_action == "send":
                t.send_message(args.can_id, data)
                print(f"sent 0x{args.can_id:03X} {data.hex(' ')}")
                return 0
            return _error(f"unknown command {args.can_action}")
    except (OSError, RuntimeError, ValueError) as exc:
        return _error(str(exc))


if __name__ == "__main__":
    sys.exit(run(build_parser().parse_args()))
