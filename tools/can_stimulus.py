#!/usr/bin/env python3
"""Inject CAN stimuli and verify the vehicle response."""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Optional, Sequence

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.can_stimulus_pkg.backends import ForeignEngineError, _BaseBackend, build_backend
from tools.can_stimulus_pkg.cli import (
    ACTION_FLAGS,
    build_parser,
    print_report,
    run_selected_action,
    selected_action_flags,
    target_label,
)
from tools.can_stimulus_pkg.models import format_result
from tools.can_stimulus_pkg.protocol import describe_can_id, raw_send_error, validate_can_id
from tools.can_stimulus_pkg.tester import VehicleStimulusTester
from tools.rov_can.protocol import CAN_ID_SIL_OUTPUT_STATUS, checked_payload, require_can_fd_length


def main(
    argv: Optional[Sequence[str]] = None,
    backend_factory=None,
) -> int:
    """
    Canonical CLI entry point. Returns 0 only when every requested check passed.
    """
    backend_factory = backend_factory or build_backend
    args = build_parser().parse_args(argv)
    selected = selected_action_flags(args)
    if args.auto and selected:
        # --auto runs the whole sequence; a flag alongside it would be dropped in
        # silence, which is how an operator ends up believing a check ran.
        print(
            f"[WARN] --auto runs the full sequence, so these flags are ignored: "
            f"{', '.join(selected)}. Drop --auto to run only the flags you listed."
        )
        selected = []
    if not args.auto and not selected:
        print(
            "[FAIL] no action was selected, so nothing was verified. Pass --auto for the whole "
            f"vehicle, or one of: {', '.join(ACTION_FLAGS)}."
        )
        return 2
    if args.auto and args.mode != "sil":
        print(
            f"[FAIL] --auto needs the {describe_can_id(CAN_ID_SIL_OUTPUT_STATUS)} output-status "
            f"readback, which is a SIL-only channel, so it cannot run in --mode {args.mode}. "
            "--auto drives thrusters and a pneumatic valve; running it where the result cannot be "
            "read back would be a blind actuation. Use --mode sil, or select the receive-only "
            "checks individually."
        )
        return 2
    if args.auto and args.attach_existing:
        # Refused in the pre-flight, before a transport is even built, for the same
        # reason the ownership check is: --auto drives all eight thrusters, actuates
        # a valve, and latches the brake, so there is no harmless version of it
        # against an engine this run did not start. The operator names the checks
        # they want instead, and the refusal names the way out.
        print(
            "[FAIL] refused: --auto cannot be combined with --attach-existing. --auto drives all "
            "eight thrusters, actuates a valve, and latches the emergency brake, so running it "
            "against an engine this run did not start commandeers somebody else's vehicle. Drop "
            "--auto and name the checks you want to run against it."
        )
        return 2

    # A malformed last request must not leave a partially submitted batch.
    if not args.auto:
        try:
            for can_id, payload in args.raw_send or []:
                if args.mode == "sil":
                    checked_payload(can_id, payload, physical=False)
                else:
                    validate_can_id(can_id)
                    if args.mode == "can":
                        require_can_fd_length(payload)
                if error := raw_send_error(can_id, payload):
                    raise ValueError(error)
        except ValueError as exc:
            print(f"[FAIL] --raw-send {exc}")
            return 2

    target = target_label(args)
    print(
        f"X19 CAN stimulus: mode={args.mode} target={target} "
        f"({'full smoke' if args.auto else 'selected checks'})"
    )
    backend: Optional[_BaseBackend] = None
    try:
        backend = backend_factory(args)
        backend.connect()
    except ForeignEngineError as exc:
        # Its own branch, not the generic one below: the generic wording ("could
        # not open the transport") describes a fault, and this is a decision. A
        # refusal dressed as a connection failure is how the precondition becomes
        # invisible to the operator reading the log.
        print(f"[FAIL] refused: {exc}")
        if backend is not None:
            with contextlib.suppress(Exception):
                backend.close()
        return 2
    except Exception as exc:  # noqa: BLE001 - a failed connect is a failed run
        print(
            f"[FAIL] could not open the {args.mode} transport at {target}: "
            f"{type(exc).__name__}: {exc}"
        )
        if backend is not None:
            with contextlib.suppress(Exception):
                backend.close()
        return 1

    # Streamed as each check completes: a 30 s run must not print nothing until
    # the end, or a killed process leaves no evidence of what had already run.
    tester = VehicleStimulusTester(backend, on_result=lambda result: print(format_result(result)))
    try:
        if args.auto:
            report = tester.run_full_smoke()
        else:
            report = run_selected_action(tester, args)
    except Exception as exc:  # noqa: BLE001 - never report a crash as success
        print(f"[FAIL] the stimulus run aborted: {type(exc).__name__}: {exc}")
        return 1
    finally:
        with contextlib.suppress(Exception):
            backend.close()

    # One implementation of the operator-facing text, not a second copy of it:
    # every per-check line was already streamed above, so this is exactly
    # format(include_checks=False). Spelling the summary out again here is how
    # the copy the operator reads and the one the tests exercise drift apart.
    print_report(report, include_checks=False)
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
