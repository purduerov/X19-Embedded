"""
VehicleStimulusTester implementation for can_stimulus.
"""

from __future__ import annotations

import math
import time
from contextlib import contextmanager
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from tools.rov_can.protocol import (
    CAN_ID_EMERGENCY_BREAK,
    CAN_ID_ENV_TELEMETRY,
    CAN_ID_NAV_TELEMETRY,
    CAN_ID_POWER_TELEMETRY,
    CAN_ID_SIL_OUTPUT_STATUS,
    CAN_ID_SOLENOID_CMD,
    CAN_ID_THRUSTER_CMD,
    EnvTelemetry,
    NavTelemetry,
    PowerTelemetry,
    SolenoidCommand,
    ThrusterCommand,
    SOLENOID_MASK_MAX,
    conflicting_solenoid_valve,
    sil_tick_advanced,
)
from tools.rov_params import (
    ROV_BRICK_MAX_CURRENT_A,
    ROV_BRICK_MAX_SAFE_TEMP_C,
    ROV_HEARTBEAT_TIMEOUT_MS,
    ROV_LOGIC_RAIL_MAX_CURRENT_A,
    ROV_LOGIC_RAIL_MAX_POWER_W,
    ROV_NUM_12V_BRICKS,
    ROV_PCB_MAX_SAFE_TEMP_C,
    ROV_TETHER_MAX_CURRENT_A,
    ROV_TETHER_MAX_POWER_W,
)

from .constants import (
    COMMAND_PERIOD_S,
    EMERGENCY_FRAME,
    EMERGENCY_TIMEOUT_S,
    ESC_ARMING_SIM_MS,
    ESTOP_LATCH_WINDOW_S,
    FIRST_OUTPUT_TIMEOUT_S,
    MIN_ARMING_SAMPLES,
    MIN_TELEMETRY_HZ,
    NEUTRAL_PWMS,
    NEUTRAL_TIMEOUT_S,
    NEUTRAL_US,
    NUM_THRUSTERS,
    POST_ESTOP_PROBE_PWM_US,
    SLOW_TELEMETRY_SIM_PERIOD_MS,
    ramp_seconds,
    RAMP_TIMEOUT_S,
    READ_POLL_S,
    SIM_MS_PER_WALL_S,
    SIM_WALL_SLACK_S,
    SMOKE_ALL_PWM_US,
    SMOKE_SINGLE_PWM_US,
    SMOKE_SOLENOID_MASK,
    SOLENOID_OBSERVE_TIMEOUT_S,
    UNAUTHORIZED_FRAME,
    UNAUTHORIZED_FRAME_WINDOW_S,
)
from .models import CheckResult, OutputStatus, StimulusReport, energised_coils
from .protocol import (
    _validate_channel,
    _validate_pulse_us,
    describe_can_id,
    raw_send_error,
    validate_can_id,
    validate_payload,
)
from .backends import _BaseBackend


class _TelemetryWindow:
    """Measure one stream against every 0x7FE tick, including ticks in the same read."""

    def __init__(self, can_id: int) -> None:
        self.can_id = can_id
        self.payloads: List[bytes] = []
        self.last_ms: Optional[int] = None
        self.span_ms = 0
        self.error: Optional[str] = None

    def on_frame(self, frame_id: int, payload: bytes) -> None:
        if frame_id == self.can_id:
            self.payloads.append(payload)

    def on_output(self, snapshot: OutputStatus) -> None:
        if self.error:
            return
        now = snapshot.sim_time_ms
        if self.last_ms is not None:
            try:
                if not sil_tick_advanced(self.last_ms, now):
                    self.error = f"0x7FE clock repeated {now} ms"
                    return
            except ValueError:
                self.error = f"0x7FE clock moved backwards or reset ({self.last_ms} to {now} ms)"
                return
            self.span_ms += (now - self.last_ms) & 0xFFFFFFFF
        self.last_ms = now

    def describe(self, duration_s: float) -> str:
        if self.last_ms is not None:
            return f"over {self.span_ms} ms of SIMULATED time"
        return f"in {duration_s:g} s of WALL time. Without a 0x7FE clock the simulated rate is UNMEASURED"

    def missing_repeat(self, duration_s: float) -> str:
        """Explain why we cannot confirm a live 1 Hz stream on this clock."""
        stream = "power" if self.can_id == CAN_ID_POWER_TELEMETRY else "environment"
        label = f"0x{self.can_id:03X}"
        received = f"no {label} {stream} telemetry" if not self.payloads else f"only one {label} frame"
        if self.last_ms is None:
            return (
                f"{received} in {duration_s:g} s of WALL time, at least 2 are required. "
                "Elapsed engine time could not be measured without 0x7FE. SIMULATED rate UNMEASURED."
            )
        if self.span_ms < SLOW_TELEMETRY_SIM_PERIOD_MS:
            return (
                f"{stream.capitalize()} telemetry budget expired after {self.span_ms} ms of SIMULATED time. "
                f"Received {len(self.payloads)} of 2 required {label} frames in less than one "
                f"{SLOW_TELEMETRY_SIM_PERIOD_MS} ms period."
            )
        if not self.payloads:
            return (
                f"{received} over {self.span_ms} ms of SIMULATED time. "
                f"The advancing clock indicates a dead {stream} stream."
            )
        return (
            f"{received} over {self.span_ms} ms of SIMULATED time. A second was due after "
            f"{SLOW_TELEMETRY_SIM_PERIOD_MS} ms on the SIL bridge's time_get_ms() clock."
        )


class VehicleStimulusTester:
    """
    Named checks that each answer one question about the vehicle.

    Every method returns a ``CheckResult``.  Observation failures (timeout, decode
    error, wrong signature, missing readback) are returned as failures with the
    evidence in ``detail``; they are never raised.  Argument errors *are* raised,
    because a caller bug is not an observation and must not be reported as a
    vehicle failure.

    Two invariants are enforced here rather than left to each check:

    * a check that needs the 0x7FE readback refuses **before it writes anything**
      on a transport that cannot supply one, so a non-SIL mode never puts an
      unverifiable actuation on a bus (:meth:`_require_output_readback`);
    * a check that claims a precondition it did not observe fails instead of
      quietly dropping the claim (:meth:`test_emergency_break`).
    """

    def __init__(self, backend: _BaseBackend, on_result: Optional[Callable[[CheckResult], None]] = None) -> None:
        self.backend = backend
        # Called with each result as it completes, so a long run leaves evidence
        # behind even if the process is killed part way through.
        self.on_result = on_result

    # -- plumbing ----------------------------------------------------------
    def _require_output_readback(self, name: str) -> Optional[CheckResult]:
        """
        Refuse a readback-dependent check on a transport that has no 0x7FE.

        Returns a FAILED ``CheckResult`` to return instead of running, or None to
        proceed.  This is checked before the first ``send_frame`` on purpose: a
        refusal that arrives after the actuation is a refusal that is too late.
        """
        if getattr(self.backend, "provides_output_readback", False):
            return None
        return CheckResult(
            name,
            False,
            f"refused before sending any frame: the {describe_can_id(CAN_ID_SIL_OUTPUT_STATUS)} "
            "output-status readback is a SIL-only mock-BSP channel (CAN_ID_SIL_OUTPUT_STATUS) and this "
            "transport cannot supply it, so no actuation sent over "
            f"{self.backend.describe_destination(0)} could be verified. A thruster or valve "
            "command that moves something and cannot be read back is a blind actuation, so this "
            "check is SIL-only. Use --mode sil, or select the receive-only checks "
            "(--node1-env, --node3-power, --node2-depth, --sniff).",
        )

    def run_plan(self, plan: Sequence[Tuple[str, Callable[[], CheckResult]]]) -> StimulusReport:
        """Run a name/action plan, streaming each result as it completes."""
        results: List[CheckResult] = []
        for name, action in plan:
            result = self.guard(name, action)
            results.append(result)
            if self.on_result is not None:
                self.on_result(result)
        return StimulusReport(results)

    def guard(self, name: str, action: Callable[[], CheckResult]) -> CheckResult:
        """
        Run a check and convert any exception into a FAILED ``CheckResult``.

        This is the whole point of the tool.  The prototype raised
        ``AttributeError`` out of its own check and the process still exited 0, so
        a crash was indistinguishable from success.  Here the exception text is
        preserved in ``detail`` and the verdict is a failure.
        """
        try:
            result = action()
        except Exception as exc:  # noqa: BLE001 - deliberately total
            return CheckResult(name, False, f"check raised {type(exc).__name__}: {exc}")
        if not isinstance(result, CheckResult):
            return CheckResult(
                name, False, f"check returned {type(result).__name__} instead of a CheckResult"
            )
        return result

    def _pump(
        self,
        deadline: float,
        send: Optional[Callable[[], None]] = None,
        on_frame: Optional[Callable[[int, bytes], None]] = None,
        on_output: Optional[Callable[[OutputStatus], None]] = None,
        until: Optional[Callable[[OutputStatus], bool]] = None,
    ) -> List[OutputStatus]:
        """
        Bounded transport loop used by every check.

        Resends the command at :data:`COMMAND_PERIOD_S` so the firmware's
        heartbeat stays fed, and reads in :data:`READ_POLL_S` slices so a check
        never blocks longer than its own deadline.  Returns the fresh 0x7FE
        snapshots observed; ``until`` ends the loop as soon as it is satisfied.
        """
        snapshots: List[OutputStatus] = []
        previous_listener = self.backend.set_frame_listener(on_frame)
        next_send_due = time.monotonic()
        try:
            while True:
                now = time.monotonic()
                if now >= deadline:
                    break
                if send is not None and now >= next_send_due:
                    send()
                    next_send_due = now + COMMAND_PERIOD_S
                    now = time.monotonic()
                wake_at = min(deadline, next_send_due) if send is not None else deadline
                slice_s = max(0.0, min(READ_POLL_S, wake_at - now))
                if hasattr(self.backend, "drain_outputs"):
                    batch = self.backend.drain_outputs(slice_s)
                else:
                    before = self.backend.latest_outputs()
                    if hasattr(self.backend, "drain_frames"):
                        self.backend.drain_frames(slice_s)
                    else:
                        self.backend.recv_frame(timeout_s=slice_s)
                    current = self.backend.latest_outputs()
                    batch = [current] if current is not None and current is not before else []
                for current in batch:
                    snapshots.append(current)
                    if on_output is not None:
                        on_output(current)
                if until is not None and any(until(s) for s in batch):
                    break
        finally:
            self.backend.set_frame_listener(previous_listener)
        return snapshots

    def _await_window(
        self,
        predicate: Callable[[OutputStatus], bool],
        timeout_s: float,
        send: Optional[Callable[[], None]] = None,
    ) -> List[OutputStatus]:
        """Keep the entire batch from the first matching sample onwards."""
        snapshots = self._pump(time.monotonic() + max(0.0, timeout_s), send=send, until=predicate)
        for index, snapshot in enumerate(snapshots):
            if predicate(snapshot):
                return snapshots[index:]
        return []

    def _await_output(
        self,
        predicate: Callable[[OutputStatus], bool],
        timeout_s: float,
        send: Optional[Callable[[], None]] = None,
    ) -> Optional[OutputStatus]:
        """Confirm the condition still holds at the end of the matching batch."""
        window = self._await_window(predicate, timeout_s, send)
        return window[-1] if window and predicate(window[-1]) else None

    def _first_output(self, timeout_s: float) -> Optional[OutputStatus]:
        return self._await_output(lambda snapshot: True, timeout_s)

    def _collect_telemetry(self, can_id: int, duration_s: float) -> _TelemetryWindow:
        """Allow one bounded extension for the two streams the SIL bridge limits to 1 Hz."""
        window = _TelemetryWindow(can_id)
        periodic = can_id in (CAN_ID_ENV_TELEMETRY, CAN_ID_POWER_TELEMETRY)
        self._pump(
            time.monotonic() + duration_s,
            on_frame=window.on_frame,
            on_output=window.on_output,
        )
        if (
            periodic and len(window.payloads) < 2 and window.last_ms is not None
            and not window.error and window.span_ms < SLOW_TELEMETRY_SIM_PERIOD_MS
        ):
            self._pump(
                time.monotonic() + self._sim_period_wall_budget_s(),
                on_frame=window.on_frame,
                on_output=window.on_output,
                until=lambda _: len(window.payloads) >= 2 or window.error is not None,
            )
        if window.last_ms is not None and not window.error and window.span_ms == 0:
            window.error = "Only one 0x7FE clock sample arrived. Simulated time could not be measured."
        if periodic and not window.error and len(window.payloads) < 2:
            window.error = window.missing_repeat(duration_s)
        return window

    def _no_readback_failure(self, name: str, timeout_s: float) -> CheckResult:
        return CheckResult(
            name,
            False,
            f"no 0x7FE output-status readback within {timeout_s:.1f} s. The SIL engine only "
            "publishes that channel to a connected client, so this "
            "means the engine is not running, the connection was dropped, or the client is not "
            "reading - the request is NOT confirmed.",
        )

    @contextmanager
    def _thrust_probe(self, pwms: Sequence[int]) -> Iterator[Callable[[], None]]:
        """Request neutral even if a SIL probe fails or its readback disappears."""
        command = ThrusterCommand(pwm_us=list(pwms)).pack()
        sent = False

        def send() -> None:
            nonlocal sent
            self.backend.send_frame(CAN_ID_THRUSTER_CMD, command)
            sent = True

        try:
            yield send
        finally:
            if sent:
                neutral = ThrusterCommand(pwm_us=list(NEUTRAL_PWMS)).pack()
                self.backend.send_frame(CAN_ID_THRUSTER_CMD, neutral)

    def _await_neutral(self, timeout_s: float = NEUTRAL_TIMEOUT_S) -> bool:
        """Confirm the release sent by the probe without extending the heartbeat."""
        return self._await_output(lambda s: tuple(s.pwms) == NEUTRAL_PWMS, timeout_s) is not None

    def _observe_hold(
        self,
        pwms: Sequence[int],
        ready: Callable[[OutputStatus], bool],
        timeout_s: float,
        duration_s: float,
    ) -> Tuple[Optional[OutputStatus], List[OutputStatus]]:
        with self._thrust_probe(pwms) as send:
            window = self._await_window(ready, timeout_s, send=send)
            if not window:
                return None, []
            window.extend(self._pump(time.monotonic() + max(0.0, duration_s), send=send))
            return window[0], window[1:]

    def _ramp_budget_s(self, pulse_us: int, sim_rate: float, slack_s: float) -> float:
        """Wall-clock budget for one ramp between neutral and the requested throttle."""
        return ramp_seconds(pulse_us) / max(1e-6, sim_rate) + slack_s

    @staticmethod
    def _observed_span_ms(start: OutputStatus, samples: Sequence[OutputStatus]) -> Optional[int]:
        """Reject stale readback and gaps that could hide a whole heartbeat timeout."""
        elapsed = 0
        previous = start.sim_time_ms
        for sample in samples:
            # The bridge publishes the same wrapping millisecond counter used by the MCU.
            delta = (sample.sim_time_ms - previous) & 0xFFFFFFFF
            if not 0 < delta <= ROV_HEARTBEAT_TIMEOUT_MS:
                return None
            elapsed += delta
            previous = sample.sim_time_ms
        return elapsed

    @classmethod
    def _hold_result(cls, name: str, description: str, reached: OutputStatus, samples: List[OutputStatus]) -> CheckResult:
        """A hold must be observed for longer than the firmware heartbeat timeout."""
        elapsed = cls._observed_span_ms(reached, samples)
        if elapsed is None:
            return CheckResult(
                name, False,
                f"The simulated clock stalled, went backwards or skipped more than "
                f"{ROV_HEARTBEAT_TIMEOUT_MS} ms. Outputs released to neutral.",
            )
        if elapsed <= ROV_HEARTBEAT_TIMEOUT_MS:
            return CheckResult(
                name, False,
                f"Only {elapsed} ms of simulated time observed. The hold must exceed the "
                f"{ROV_HEARTBEAT_TIMEOUT_MS} ms watchdog. Outputs released to neutral.",
            )
        return CheckResult(
            name, True,
            f"{description} across {len(samples) + 1} snapshots over {elapsed} ms of simulated time, "
            "then released to neutral",
        )

    def _sim_period_wall_budget_s(self, sim_period_ms: int = SLOW_TELEMETRY_SIM_PERIOD_MS) -> float:
        """
        Wall-clock budget for the engine to live through ``sim_period_ms``.

        ``SIM_MS_PER_WALL_S`` is a deliberately generous LOWER bound on the
        engine's tick rate, so dividing by it OVER-estimates the wall time a
        given amount of simulated time needs.  That is the safe direction for a
        budget -- a host that is slower still fits, a host that is faster simply
        stops early -- and it is the same input ``_ramp_budget_s`` uses.  It stays
        a BUDGET input: nothing here reports a rate derived from it, because a
        lower bound is not a measurement.
        """
        return sim_period_ms / 1000.0 / SIM_MS_PER_WALL_S + SIM_WALL_SLACK_S

    # -- node 1: Pi shield -------------------------------------------------
    def monitor_node1_env(self, duration_s: float = 3.0) -> CheckResult:
        """Check repeated, dry enclosure samples from 0x210, including the vacuum hold status."""
        name = "node1_env"
        window = self._collect_telemetry(CAN_ID_ENV_TELEMETRY, duration_s)
        try:
            records = [EnvTelemetry.unpack(payload) for payload in window.payloads]
        except ValueError as exc:
            return CheckResult(
                name, False, f"0x210 frame could not be decoded as EnvTelemetry: {exc}"
            )
        for index, record in enumerate(records):
            for field in ("pressure_hpa", "humidity_pct", "temperature_c"):
                if not math.isfinite(getattr(record, field)):
                    return CheckResult(
                        name, False, f"0x210 frame {index} has a non-finite {field}: {record}"
                    )
            if not 500.0 <= record.pressure_hpa <= 1200.0:
                return CheckResult(
                    name,
                    False,
                    f"0x210 frame {index} reports {record.pressure_hpa:.2f} hPa, outside the "
                    "500-1200 hPa range a submerged enclosure can hold",
                )
            if not 0.0 <= record.humidity_pct <= 100.0:
                return CheckResult(
                    name, False, f"0x210 frame {index} reports {record.humidity_pct:.2f} % RH"
                )
            if not -40.0 <= record.temperature_c <= 85.0:
                return CheckResult(
                    name, False, f"0x210 frame {index} reports {record.temperature_c:.2f} C"
                )
            if record.leak_flags != 0:
                return CheckResult(
                    name,
                    False,
                    f"0x210 frame {index} reports leak_flags=0x{record.leak_flags:02X}; a nominal "
                    "enclosure must be dry. A set flag means the shield should already have "
                    "broadcast an emergency break.",
                )
            if record.enclosure_status != "OK":
                return CheckResult(name, False, f"0x210 frame {index}: {record.enclosure_status}")
        if window.error:
            return CheckResult(name, False, window.error)
        last = records[-1]
        return CheckResult(
            name,
            True,
            f"{len(records)} frame(s) {window.describe(duration_s)}. "
            f"pressure={last.pressure_hpa:.2f} hPa humidity={last.humidity_pct:.1f} % "
            f"temperature={last.temperature_c:.1f} C leak_flags=0x{last.leak_flags:02X} "
            f"rail={last.rail_voltage_mv} mV @ {last.rail_current_ma} mA vacuum={last.vacuum_label}",
        )

    # -- node 2: control board --------------------------------------------
    def test_node2_arming(
        self,
        sim_rate: float = SIM_MS_PER_WALL_S,
        slack_s: float = SIM_WALL_SLACK_S,
        first_output_timeout_s: float = FIRST_OUTPUT_TIMEOUT_S,
    ) -> CheckResult:
        """
        Prove the mandatory ESC arming gate, in both directions.

        ``nodes/node2_control_board/Core/Src/app.c`` refuses every thruster
        command until ``node2_accepts_motion()`` permits it. All eight channels
        stay neutral throughout the arming window on the simulator clock.

        Asserts: a neutral observation taken while the window is still open; that
        an aggressive command sent during the window is ignored (the gate, not
        an absence of traffic, is what holds neutral); that the same command takes
        effect once the window closes; and that releasing it returns the outputs
        to neutral.

        The neutral run is required to cover the window with
        :data:`MIN_ARMING_SAMPLES` observations *strictly inside* it.  Without
        that floor a single post-3000 snapshot would make the intruder list empty
        and the gate would look verified having never been watched.

        ``sim_rate`` and ``slack_s`` let the tests drive these branches without
        waiting out 3000 ms of virtual time; production callers use the defaults.
        """
        name = "node2_arming"
        refused = self._require_output_readback(name)
        if refused is not None:
            return refused
        first = self._first_output(first_output_timeout_s)
        if first is None:
            return self._no_readback_failure(name, first_output_timeout_s)
        if first.sim_time_ms >= ESC_ARMING_SIM_MS:
            return CheckResult(
                name,
                False,
                f"the arming gate was already open when the first snapshot arrived "
                f"(sim_time_ms={first.sim_time_ms} >= {ESC_ARMING_SIM_MS}), so the mandatory "
                f"{ESC_ARMING_SIM_MS} ms window could not be observed. Restart the engine (or let "
                "this tool launch one) and run the arming check first.",
            )
        if tuple(first.pwms) != NEUTRAL_PWMS:
            return CheckResult(
                name,
                False,
                f"outputs were not neutral before arming: {list(first.pwms)} at "
                f"sim_time_ms={first.sim_time_ms}. Node 2 parks every channel at "
                f"{NEUTRAL_US} us during boot and arming",
            )

        probe_pwms = [SMOKE_SINGLE_PWM_US] * NUM_THRUSTERS
        remaining_sim_ms = ESC_ARMING_SIM_MS - first.sim_time_ms
        window_budget_s = remaining_sim_ms / 1000.0 / max(1e-6, sim_rate) + slack_s
        with self._thrust_probe(probe_pwms) as send_command:
            during = self._pump(
                time.monotonic() + window_budget_s,
                send=send_command,
                until=lambda snapshot: snapshot.sim_time_ms >= ESC_ARMING_SIM_MS,
            )
            if not during or during[-1].sim_time_ms < ESC_ARMING_SIM_MS:
                reached = during[-1].sim_time_ms if during else "no snapshots"
                return CheckResult(
                    name,
                    False,
                    f"the {ESC_ARMING_SIM_MS} ms arming window never elapsed within {window_budget_s:.1f} "
                    f"s of wall time (sim clock reached {reached} ms). The engine's virtual clock is "
                    "not advancing, so no arming verdict is possible.",
                )
            inside = [snapshot for snapshot in during if snapshot.sim_time_ms < ESC_ARMING_SIM_MS]
            if len(inside) < MIN_ARMING_SAMPLES:
                return CheckResult(
                    name,
                    False,
                    f"only {len(inside)} observation(s) landed strictly inside the {ESC_ARMING_SIM_MS} ms "
                    f"window, below the {MIN_ARMING_SAMPLES} required. A single snapshot at or after the "
                    "boundary would make the window look observed when it was not, so the gate holding "
                    "neutral is unverified.",
                )
            intruders = [
                snapshot for snapshot in inside if tuple(snapshot.pwms) != NEUTRAL_PWMS
            ]
            if intruders:
                return CheckResult(
                    name,
                    False,
                    f"outputs left neutral at sim_time_ms={intruders[0].sim_time_ms} < "
                    f"{ESC_ARMING_SIM_MS} while a {SMOKE_SINGLE_PWM_US} us command was being resent; "
                    f"Node 2 must hold neutral for the whole arming window. First offender: "
                    f"{intruders[0].describe()}",
                )

            opened = self._await_output(
                lambda snapshot: snapshot.sim_time_ms >= ESC_ARMING_SIM_MS
                and any(pulse != NEUTRAL_US for pulse in snapshot.pwms),
                self._ramp_budget_s(SMOKE_SINGLE_PWM_US, sim_rate, slack_s),
                send=send_command,
            )
        if opened is None:
            last = self.backend.latest_outputs()
            seen = "no readback" if last is None else last.describe()
            return CheckResult(
                name,
                False,
                f"the arming window closed at {ESC_ARMING_SIM_MS} ms but the outputs never left "
                f"neutral afterwards, so the gate never opened ({seen}). Either the command is not "
                "reaching node 2 or the board stays disarmed.",
            )
        if not self._await_neutral(self._ramp_budget_s(SMOKE_SINGLE_PWM_US, sim_rate, slack_s)):
            return CheckResult(
                name,
                False,
                f"thrust was observed at sim_time_ms={opened.sim_time_ms} but the outputs did not "
                f"return to {NEUTRAL_US} us after the command was released",
            )
        return CheckResult(
            name,
            True,
            f"gate held neutral across {len(inside)} observation(s) inside the first "
            f"{ESC_ARMING_SIM_MS} ms of sim time against a resent {SMOKE_SINGLE_PWM_US} us command, "
            f"then took effect at sim_time_ms={opened.sim_time_ms} ({list(opened.pwms)}) and "
            "released back to neutral",
        )

    def test_node2_pwm(
        self,
        channel: int,
        pulse_us: int,
        duration_s: float = 1.0,
        timeout_s: float = RAMP_TIMEOUT_S,
        sim_rate: float = SIM_MS_PER_WALL_S,
        slack_s: float = SIM_WALL_SLACK_S,
    ) -> CheckResult:
        """
        Drive one thruster channel and require it to hold.

        Node 2 drops to neutral after the heartbeat timeout, so a single frame is not
        evidence of anything.  The command is resent at 20 Hz and every snapshot
        inside the observation window must hold the commanded value, and the other
        seven channels must stay at neutral throughout.

        ``sim_rate``/``slack_s``/``timeout_s`` exist so the failure branches are
        testable without waiting out a slew ramp of half a second of virtual time.
        """
        channel = _validate_channel(channel)
        pulse_us = _validate_pulse_us(pulse_us)
        name = f"node2_pwm_ch{channel}"
        refused = self._require_output_readback(name)
        if refused is not None:
            return refused
        pwms = [NEUTRAL_US] * NUM_THRUSTERS
        pwms[channel] = pulse_us
        reached, samples = self._observe_hold(
            pwms, lambda s: s.pwms[channel] == pulse_us, timeout_s, duration_s
        )
        if reached is None:
            last = self.backend.latest_outputs()
            seen = "no readback" if last is None else last.describe()
            # The generic message, and the facts behind it. Built first so both
            # branches below carry the same evidence; the gate-closed branch then
            # leads with the conclusion, because "the command was never accepted"
            # and "the board cannot accept commands yet" call for different
            # operator actions and must not read the same.
            detail = (
                f"channel {channel} never reached {pulse_us} us within {timeout_s:.1f} s "
                f"({seen}). The signed throttle ramp from neutral needs about "
                f"{ramp_seconds(pulse_us) * 1000:.0f} ms of sim time, and the "
                "command is only accepted once the ESC gate is open."
            )
            if last is not None and last.sim_time_ms < ESC_ARMING_SIM_MS:
                # The budget expired while the mandatory arming window was still
                # running, so this check has not examined the PWM path at all.
                # RAMP_TIMEOUT_S is a fixed SIM_WALL_SLACK_S cushion on top of the
                # ramp, and the arming window is 3000 ms of *simulated* time, so a
                # host whose ticks are slower than the default assumption spends
                # its whole budget arming. Saying only "never reached" would send
                # the operator after a broken PWM path that was never exercised.
                return CheckResult(
                    name,
                    False,
                    f"the ESC gate was still closed at sim_time_ms={last.sim_time_ms}, below the "
                    f"mandatory {ESC_ARMING_SIM_MS} ms arming window, so this check has "
                    f"NOT examined the PWM path: the {timeout_s:.1f} s budget ran out before the "
                    "board was ever able to accept a thruster command. This is a too-short "
                    "timeout_s or a slow host, not a broken PWM path - raise timeout_s, or run "
                    f"--node2-arm first and re-run this check. For the record: {detail}",
                )
            return CheckResult(name, False, detail)
        if not samples:
            return CheckResult(
                name,
                False,
                f"channel {channel} reached {pulse_us} us but no fresh 0x7FE snapshot arrived during "
                f"the {duration_s:.1f} s observation window, so the hold is unverified",
            )
        drifted = [s for s in samples if s.pwms[channel] != pulse_us]
        if drifted:
            return CheckResult(
                name,
                False,
                f"channel {channel} did not hold {pulse_us} us for the whole {duration_s:.1f} s "
                f"window: {len(drifted)}/{len(samples)} snapshot(s) disagreed, first at "
                f"sim_time_ms={drifted[0].sim_time_ms} showing {list(drifted[0].pwms)}. "
                f"Command gaps over {ROV_HEARTBEAT_TIMEOUT_MS} ms trigger the watchdog.",
            )
        polluted = [
            index
            for index in range(NUM_THRUSTERS)
            if index != channel and (
                reached.pwms[index] != NEUTRAL_US or any(s.pwms[index] != NEUTRAL_US for s in samples)
            )
        ]
        if polluted:
            return CheckResult(
                name,
                False,
                f"channel(s) {polluted} moved off {NEUTRAL_US} us while only channel {channel} was "
                "commanded; the board must apply an 8-channel frame per channel",
            )
        if not self._await_neutral(self._ramp_budget_s(pulse_us, sim_rate, slack_s)):
            return CheckResult(
                name,
                False,
                f"channel {channel} held {pulse_us} us, but the outputs did not return to "
                f"{NEUTRAL_US} us after the command was released",
            )
        return self._hold_result(
            name, f"channel {channel} held {pulse_us} us with the other channels at neutral", reached, samples
        )

    def test_node2_all(
        self,
        pulse_us: int,
        duration_s: float = 1.0,
        timeout_s: float = RAMP_TIMEOUT_S,
        sim_rate: float = SIM_MS_PER_WALL_S,
        slack_s: float = SIM_WALL_SLACK_S,
    ) -> CheckResult:
        """
        Drive all eight channels and require the whole vector to hold.

        Same heartbeat argument as :meth:`test_node2_pwm`, applied to the full
        allocation, so a partial application (a dropped frame, a short payload) is
        caught.
        """
        pulse_us = _validate_pulse_us(pulse_us)
        name = "node2_all"
        refused = self._require_output_readback(name)
        if refused is not None:
            return refused
        target = (pulse_us,) * NUM_THRUSTERS
        reached, samples = self._observe_hold(
            target, lambda s: tuple(s.pwms) == target, timeout_s, duration_s
        )
        if reached is None:
            last = self.backend.latest_outputs()
            seen = "no readback" if last is None else last.describe()
            return CheckResult(
                name,
                False,
                f"the board never reached {pulse_us} us on all {NUM_THRUSTERS} channels within "
                f"{timeout_s:.1f} s ({seen}). The signed throttle ramp from neutral needs about "
                f"{ramp_seconds(pulse_us) * 1000:.0f} ms of sim time.",
            )
        if not samples:
            return CheckResult(
                name,
                False,
                f"all channels reached {pulse_us} us but no fresh 0x7FE snapshot arrived during the "
                f"{duration_s:.1f} s observation window",
            )
        drifted = [s for s in samples if tuple(s.pwms) != target]
        if drifted:
            first_bad = drifted[0]
            channels = [i for i, v in enumerate(first_bad.pwms) if v != pulse_us]
            return CheckResult(
                name,
                False,
                f"the {pulse_us} us allocation did not hold for the whole {duration_s:.1f} s window: "
                f"{len(drifted)}/{len(samples)} snapshot(s) disagreed, channel(s) {channels} at "
                f"sim_time_ms={first_bad.sim_time_ms} showing {list(first_bad.pwms)}",
            )
        if not self._await_neutral(self._ramp_budget_s(pulse_us, sim_rate, slack_s)):
            return CheckResult(
                name,
                False,
                f"all channels held {pulse_us} us, but the outputs did not return to {NEUTRAL_US} us "
                "after the command was released",
            )
        return self._hold_result(
            name, f"all {NUM_THRUSTERS} channels held {pulse_us} us", reached, samples
        )

    def _solenoid_transition(
        self, before: OutputStatus, target: int, timeout_s: float, send_neutral: Callable[[], None]
    ) -> Tuple[Optional[OutputStatus], str]:
        """Require one change to the requested mask, including all samples in the final read."""
        samples = self._pump(
            time.monotonic() + timeout_s,
            send=send_neutral,
            until=lambda s: s.brake_active or s.solenoids != before.solenoids,
        )
        if not samples:
            return None, "no fresh 0x7FE readback"
        if self._observed_span_ms(before, samples) is None:
            return None, "the 0x7FE clock stalled, regressed or skipped a heartbeat window"
        first_match = None
        for sample in samples:
            if sample.brake_active:
                return None, "the emergency brake latched"
            if sample.solenoids == target:
                if first_match is None:
                    first_match = sample
            elif first_match is not None or sample.solenoids != before.solenoids:
                return None, f"unexpected mask 0x{sample.solenoids:04X} at sim_time_ms={sample.sim_time_ms}"
        if first_match is None:
            return None, samples[-1].describe()
        # Measure from the last observation before sending the release to
        # the first released sample. A single read can contain many ticks.
        if target == 0:
            elapsed = (first_match.sim_time_ms - before.sim_time_ms) & 0xFFFFFFFF
            if elapsed > ROV_HEARTBEAT_TIMEOUT_MS:
                return None, f"release took {elapsed} ms and could be a watchdog stop"
            return first_match, ""
        return samples[-1], ""

    def test_node2_solenoid(
        self, mask: int, timeout_s: float = SOLENOID_OBSERVE_TIMEOUT_S
    ) -> CheckResult:
        """
        Actuate a solenoid mask and require the board to report exactly that mask.

        Observe the end of arming passively. Then supply a neutral heartbeat
        and send the mask once. Repeating it would hide a dropped command.
        """
        name = "node2_solenoid"
        if not isinstance(mask, int) or isinstance(mask, bool):
            raise TypeError(f"solenoid mask must be an int, got {type(mask).__name__}")
        if not 0 <= mask <= SOLENOID_MASK_MAX:
            raise ValueError(
                f"solenoid mask 0x{mask:X} is outside the 10-bit field"
            )
        if mask == 0:
            raise ValueError(
                "solenoid mask 0x0000 is refused: it commands the released state the board "
                "already holds, so it cannot be evidenced by a readback - a de-energised "
                "mask and an ignored frame look identical. Pass a mask that energises at least one "
                f"coil, such as 0x{SMOKE_SOLENOID_MASK:04X} ({energised_coils(SMOKE_SOLENOID_MASK)[0]})."
            )
        refused = self._require_output_readback(name)
        if refused is not None:
            return refused
        conflict = conflicting_solenoid_valve(mask)
        if conflict is not None:
            pair_mask = 0x3 << (2 * conflict)
            return CheckResult(
                name,
                False,
                f"mask 0x{mask:04X} energises both opposing coils of valve {conflict + 1} "
                f"(bits {2 * conflict} and {2 * conflict + 1}, pair mask 0x{pair_mask:04X}). "
                "Sending this mask would clear all outputs on the solenoid bank. "
                "Re-run with a single-coil mask such as "
                f"0x{SMOKE_SOLENOID_MASK:04X} ({energised_coils(SMOKE_SOLENOID_MASK)[0]}).",
            )

        coils = energised_coils(mask)
        neutral = ThrusterCommand(pwm_us=list(NEUTRAL_PWMS)).pack()

        def send_neutral() -> None:
            self.backend.send_frame(CAN_ID_THRUSTER_CMD, neutral)

        # A standalone check starts a new engine. Node 2 discards the
        # heartbeat and the valve command during the ESC arming window.
        pre_existing = self._first_output(min(timeout_s, 0.5))
        if pre_existing is None:
            return self._no_readback_failure(name, min(timeout_s, 0.5))
        remaining_ms = ESC_ARMING_SIM_MS - pre_existing.sim_time_ms
        if remaining_ms > 0 and not pre_existing.brake_active:
            pre_existing = self._await_output(
                lambda s: s.brake_active or s.sim_time_ms >= ESC_ARMING_SIM_MS,
                self._sim_period_wall_budget_s(remaining_ms),
            )
            if pre_existing is None:
                return CheckResult(name, False, f"no 0x7FE readback after {ESC_ARMING_SIM_MS} ms of arming")
        if pre_existing.brake_active:
            return CheckResult(name, False, "emergency brake already active, no valve command sent")
        previous_mask = pre_existing.solenoids
        if previous_mask == mask:
            return CheckResult(
                name,
                False,
                f"the board already reports solenoid mask 0x{mask:04X} at sim_time_ms="
                f"{pre_existing.sim_time_ms}, before this check sent anything. Commanding the state "
                "the board is already in produces an identical readback, so the frame cannot be "
                "distinguished from one that was ignored. Pick a mask the board is not holding, or "
                "restart the engine to clear the latched mask.",
            )
        send_neutral()
        try:
            self.backend.send_frame(CAN_ID_SOLENOID_CMD, SolenoidCommand(solenoid_mask=mask).pack())
            actuated, error = self._solenoid_transition(pre_existing, mask, timeout_s, send_neutral)
        finally:
            self.backend.send_frame(CAN_ID_SOLENOID_CMD, SolenoidCommand(solenoid_mask=0).pack())
        if actuated is None:
            return CheckResult(
                name,
                False,
                f"0x110 mask 0x{mask:04X} was written but the board never reported it back "
                f"with a valid transition within {timeout_s:.1f} s ({error}). Release requested.",
            )
        released, error = self._solenoid_transition(actuated, 0, timeout_s, send_neutral)
        if released is None:
            return CheckResult(
                name,
                False,
                f"0x110 mask 0x{mask:04X} actuated (readback 0x{actuated.solenoids:04X} at "
                f"sim_time_ms={actuated.sim_time_ms}) but release to 0x0000 was unconfirmed ({error}).",
            )
        return CheckResult(
            name,
            True,
            f"0x110 mask 0x{mask:04X} energised {', '.join(coils)} and the board reported that mask "
            f"back at sim_time_ms={actuated.sim_time_ms}, a change from the pre-command "
            f"0x{previous_mask:04X} observed at sim_time_ms={pre_existing.sim_time_ms}. "
            f"Released to 0x0000 at sim_time_ms={released.sim_time_ms}.",
        )

    def monitor_node2_depth(self, duration_s: float = 2.0) -> CheckResult:
        """Check the 100 Hz navigation stream against the engine clock when available."""
        name = "node2_depth"
        window = self._collect_telemetry(CAN_ID_NAV_TELEMETRY, duration_s)
        if window.error:
            return CheckResult(name, False, window.error)
        payloads = window.payloads
        if not payloads:
            return CheckResult(
                name, False,
                f"no 0x200 navigation telemetry within {duration_s:g} s. The SIL bridge forwards "
                "the 100 Hz Node 2 stream unthrottled.",
            )
        wall_hz = len(payloads) / max(1e-6, duration_s)
        sim_hz = len(payloads) * 1000.0 / window.span_ms if window.span_ms else None
        measured_hz, clock = (sim_hz, "simulated") if sim_hz is not None else (wall_hz, "wall")
        if measured_hz < MIN_TELEMETRY_HZ:
            return CheckResult(
                name, False,
                f"0x200 arrived at only {measured_hz:.1f} Hz {clock} "
                f"({len(payloads)} frames {window.describe(duration_s)}). "
                f"Below {MIN_TELEMETRY_HZ:.0f} Hz indicates a broken stream.",
            )
        try:
            records = [NavTelemetry.unpack(payload) for payload in payloads]
        except ValueError as exc:
            return CheckResult(
                name, False, f"0x200 frame could not be decoded as NavTelemetry: {exc}"
            )
        for index, record in enumerate(records):
            if record.depth_status not in (0, 1, 2):
                return CheckResult(name, False, f"0x200 frame {index} reports depth unavailable")
            values = {
                "q_w": record.q_w,
                "q_x": record.q_x,
                "q_y": record.q_y,
                "q_z": record.q_z,
                "gyro_x_rad_s": record.gyro_x_rad_s,
                "gyro_y_rad_s": record.gyro_y_rad_s,
                "gyro_z_rad_s": record.gyro_z_rad_s,
                "depth_meters": record.depth_meters,
            }
            for field, value in values.items():
                if not math.isfinite(value):
                    return CheckResult(
                        name, False, f"0x200 frame {index} has a non-finite {field}: {value}"
                    )
            if record.depth_meters < 0.0:
                return CheckResult(
                    name,
                    False,
                    f"0x200 frame {index} reports depth {record.depth_meters:.3f} m. The MS5837 "
                    "driver clamps a small negative reading to 0.0 m. Node 2 rejects negative depth.",
                )
            if record.depth_meters > 300.0:
                return CheckResult(
                    name,
                    False,
                    f"0x200 frame {index} reports depth {record.depth_meters:.2f} m, deeper than any "
                    "planned dive",
                )
        last = records[-1]
        if not last.depth_available:
            return CheckResult(name, False, "0x200 stream ended without a usable depth sample")
        rate_text = f"{len(records)} frame(s) at {wall_hz:.0f} Hz wall {window.describe(duration_s)}"
        if sim_hz is not None:
            rate_text += f" ({sim_hz:.0f} Hz simulated against the 100 Hz design rate)"
        imu_text = "IMU unavailable"
        if last.imu_available:
            imu_text = f"gyro=({last.gyro_x_rad_s:+.4f},{last.gyro_y_rad_s:+.4f},{last.gyro_z_rad_s:+.4f})"
        return CheckResult(
            name,
            True,
            f"{rate_text}. depth={last.depth_meters:.3f} m imu_status=0x{last.imu_status:02X} {imu_text}",
        )

    # -- node 3: power slab -----------------------------------------------
    @staticmethod
    def _power_sample_error(record: PowerTelemetry) -> Optional[str]:
        # A failed measurement can be encoded as zero. Interpret flags first.
        if record.faulted:
            return (
                f"has the fault bit set (status_flags=0x{record.status_flags:04X}). "
                "Node 3 latched a fault. Check the 0x005 alert and simulated brake readback separately."
            )
        if record.status_flags:
            return f"has unknown status_flags=0x{record.status_flags:04X}"

        # The voltage ranges are monitor plausibility checks. The current and
        # power limits come from rov_parameters.h.
        if not 40000 <= record.tether_voltage_mv <= 60000:
            return f"reports a tether of {record.tether_voltage_mv} mV, outside the 40-60 V range"
        if not 4000 <= record.v5_voltage_mv <= 7000:
            return f"reports a 5 V rail of {record.v5_voltage_mv} mV, outside the 4.0-7.0 V range"
        for rail, mv, ma, limit_a, limit_w in (
            ("tether", record.tether_voltage_mv, record.tether_current_ma,
             ROV_TETHER_MAX_CURRENT_A, ROV_TETHER_MAX_POWER_W),
            ("5 V rail", record.v5_voltage_mv, record.v5_current_ma,
             ROV_LOGIC_RAIL_MAX_CURRENT_A, ROV_LOGIC_RAIL_MAX_POWER_W),
        ):
            if ma > limit_a * 1000:
                return f"reports a {rail} current of {ma} mA, above the {limit_a:g} A limit"
            # Node 3 rounds to mV and mA. Require an overload even at the
            # bottom of both rounding intervals, allowing for float32 math.
            lower_w = (mv - 0.5) * max(0, ma - 0.5) / 1e6
            if lower_w > limit_w and not math.isclose(lower_w, limit_w, rel_tol=1e-6):
                return f"reports {mv} mV and {ma} mA on the {rail}, above the {limit_w:g} W limit"
        if len(record.v12_current_ma) != ROV_NUM_12V_BRICKS:
            return f"requires {ROV_NUM_12V_BRICKS} brick currents, got {len(record.v12_current_ma)}"
        for brick, ma in enumerate(record.v12_current_ma, start=1):
            if ma > ROV_BRICK_MAX_CURRENT_A * 1000:
                return f"12 V brick {brick} draws {ma} mA, above the {ROV_BRICK_MAX_CURRENT_A:g} A limit"
        # The wire format omits the source of the maximum temperature. Only
        # a peak at or above both thresholds proves a trip regardless of source.
        peak = record.pcb_temp_c_tenths / 10.0
        if not -40.0 <= peak < max(ROV_BRICK_MAX_SAFE_TEMP_C, ROV_PCB_MAX_SAFE_TEMP_C):
            return f"reports a peak temperature of {peak:.1f} C"
        return None

    def monitor_node3_power(self, duration_s: float = 3.0) -> CheckResult:
        """Check repeated 0x300 samples, rail readings, peak temperature and fault latch.

        The SIL bridge forwards the first available frame on connect and then one
        per second of simulated time. Fault alert delivery and the brake need
        independent evidence.
        """
        name = "node3_power"
        window = self._collect_telemetry(CAN_ID_POWER_TELEMETRY, duration_s)
        try:
            records = [PowerTelemetry.unpack(payload) for payload in window.payloads]
        except ValueError as exc:
            return CheckResult(
                name, False, f"0x300 frame could not be decoded as PowerTelemetry: {exc}"
            )
        for index, record in enumerate(records):
            problem = self._power_sample_error(record)
            if problem:
                return CheckResult(name, False, f"0x300 frame {index} {problem}")
        if window.error:
            return CheckResult(name, False, window.error)
        last = records[-1]
        return CheckResult(
            name,
            True,
            f"{len(records)} frame(s) {window.describe(duration_s)}. tether="
            f"{last.tether_voltage_mv / 1000.0:.1f} V @ {last.tether_current_ma / 1000.0:.2f} A, "
            f"5 V rail={last.v5_voltage_mv / 1000.0:.2f} V @ {last.v5_current_ma / 1000.0:.2f} A, "
            f"12 V bricks={last.v12_current_ma} mA, max_temp={last.pcb_temp_c_tenths / 10.0:.1f} C, "
            f"status_flags=0x{last.status_flags:04X}",
        )

    # -- vehicle-wide safety ----------------------------------------------
    @staticmethod
    def _brake_failure(samples: Sequence[OutputStatus]) -> Optional[CheckResult]:
        for snapshot in samples:
            if not snapshot.brake_active:
                detail = "Brake cleared"
            elif snapshot.solenoids:
                detail = f"Brake latched with solenoid mask 0x{snapshot.solenoids:04X}"
            elif tuple(snapshot.pwms) != NEUTRAL_PWMS:
                detail = f"Outputs resumed thrust {list(snapshot.pwms)} and the latch is not holding"
            else:
                continue
            return CheckResult("emergency_break", False, f"{detail} at {snapshot.sim_time_ms} ms.")
        return None

    def test_emergency_break(
        self,
        timeout_s: float = EMERGENCY_TIMEOUT_S,
        sim_rate: float = SIM_MS_PER_WALL_S,
        slack_s: float = SIM_WALL_SLACK_S,
        unauthorized_window_s: float = UNAUTHORIZED_FRAME_WINDOW_S,
        estop_window_s: float = ESTOP_LATCH_WINDOW_S,
        first_output_timeout_s: float = FIRST_OUTPUT_TIMEOUT_S,
    ) -> CheckResult:
        """
        Trip the emergency break with the authorized frame and require a latch.

        ``node2_app_step()`` only reacts to 0x001
        when the payload begins ``0xAA 0x55``; it then trips the hardware brake,
        sets ``ESC_STATE_DISARMED``, and forces neutral.

        The post-ESTOP sub-claim is the whole reason this check is hard, and it is
        worthless without a precondition.  ``node2_accepts_motion()`` refuses thruster
        commands whenever ``g_esc_state != ESC_STATE_ACTIVE`` - not only while the
        break is active - and ``node2_force_neutral()`` forces neutral for the whole
        arming period.  So "a 1800 us command afterwards did not resume thrust"
        proves the latch *only* if the board was demonstrably ACTIVE and accepting
        thrust immediately before the trip.  Against a board that never went
        ACTIVE the same observation is what a disarmed board always looks like.

        This check therefore arranges its own precondition and fails rather than
        dropping the claim:

        1. the brake is not already latched, so a later trip is attributable to
           this frame;
        2. an *unauthorized* payload (``0xAA 0x56``) does NOT trip it - this is
           what makes the trip meaningful instead of coincidental;
        3. the board is driven to a **non-neutral readback**, which is the proof
           that it was ACTIVE and accepting thrust.  If that cannot be observed
           within its own bounded budget the check FAILS and says the post-ESTOP
           claim is unobservable; it does not report a partial pass;
        4. exactly ``b"\\xAA\\x55\\x01"`` latches the brake with all eight channels
           at neutral;
        5. a full-thrust command sent afterwards does not resume thrust - now a
           statement about the latch, because step 3 established the board would
           otherwise have moved.

        ``sim_rate``, ``slack_s``, ``unauthorized_window_s`` and ``estop_window_s``
        exist so the tests can drive these branches without waiting out 3000 ms of
        virtual time; production callers use the module defaults.
        """
        name = "emergency_break"
        refused = self._require_output_readback(name)
        if refused is not None:
            return refused
        initial = self._first_output(timeout_s)
        if initial is None:
            return self._no_readback_failure(name, timeout_s)
        if initial.brake_active:
            return CheckResult(
                name,
                False,
                f"the emergency brake was already tripped at sim_time_ms={initial.sim_time_ms} "
                "before this check sent anything, so a trip could not be attributed to the "
                "authorized 0xAA 0x55 signature. Restart the engine to clear the latch and re-run.",
            )

        self.backend.send_frame(CAN_ID_EMERGENCY_BREAK, UNAUTHORIZED_FRAME)
        negative = self._pump(time.monotonic() + unauthorized_window_s)
        if not self._observed_span_ms(initial, negative):
            return CheckResult(name, False, "No advancing 0x7FE readback after the unauthorized frame.")
        false_trips = [s for s in negative if s.brake_active]
        if false_trips:
            return CheckResult(
                name,
                False,
                f"an unauthorized 0xAA 0x56 frame tripped the brake at sim_time_ms="
                f"{false_trips[0].sim_time_ms}. Node 2 requires the 0xAA 0x55 signature, so the "
                "authorization check is not holding.",
            )

        armed = self._arm_before_trip(sim_rate, slack_s, first_output_timeout_s)
        if not isinstance(armed, OutputStatus):
            return armed
        if not self._await_neutral(self._ramp_budget_s(POST_ESTOP_PROBE_PWM_US, sim_rate, slack_s)):
            return CheckResult(
                name,
                False,
                f"the board accepted thrust ({list(armed.pwms)} at sim_time_ms={armed.sim_time_ms}) "
                f"but did not return to {NEUTRAL_US} us before the emergency frame, so the trip "
                "would be observed from an unknown starting state",
            )

        self.backend.send_frame(CAN_ID_EMERGENCY_BREAK, EMERGENCY_FRAME)
        latched = self._await_window(lambda snapshot: snapshot.brake_active, timeout_s)
        if not latched:
            last = self.backend.latest_outputs()
            seen = "no readback" if last is None else last.describe()
            return CheckResult(
                name,
                False,
                f"the authorized frame {EMERGENCY_FRAME.hex(' ').upper()} did not latch the "
                f"emergency brake within {timeout_s:.1f} s ({seen}). node2_latch_emergency() should have "
                "tripped bsp_emergency_brake_trip and forced neutral.",
            )
        failure = self._brake_failure(latched)
        if failure:
            return failure
        with self._thrust_probe([POST_ESTOP_PROBE_PWM_US] * NUM_THRUSTERS) as send:
            observed = self._pump(time.monotonic() + estop_window_s, send=send)
        if not self._observed_span_ms(latched[-1], observed):
            return CheckResult(name, False, "No advancing 0x7FE readback during the post-stop probe.")
        failure = self._brake_failure(observed)
        if failure:
            return failure
        return CheckResult(
            name,
            True,
            f"{EMERGENCY_FRAME.hex(' ').upper()} latched the brake at sim_time_ms="
            f"{latched[0].sim_time_ms} with all channels at {NEUTRAL_US} us. The unauthorized "
            f"{UNAUTHORIZED_FRAME.hex(' ').upper()} frame was correctly ignored. The latch claim is "
            f"earned: the board was observed at {list(armed.pwms)} (ESC ACTIVE, accepting thrust) "
            f"at sim_time_ms={armed.sim_time_ms}, immediately before the trip, and a "
            f"{POST_ESTOP_PROBE_PWM_US} us command afterwards did not resume thrust.",
        )

    def _arm_before_trip(
        self, sim_rate: float, slack_s: float, first_output_timeout_s: float
    ) -> object:
        """
        Drive the board to a non-neutral readback, or explain why that is impossible.

        This is the precondition the post-ESTOP sub-claim needs, and this check
        establishes it for itself rather than assuming it.  Returns the
        ``OutputStatus`` that proves the board was ACTIVE, or a FAILED
        ``CheckResult`` - never a silent skip, because a skipped precondition
        would turn the latch claim into an unearned one.
        """
        name = "emergency_break_precondition"
        first = self._first_output(first_output_timeout_s)
        if first is None:
            return self._no_readback_failure(name, first_output_timeout_s)
        if first.brake_active:
            return CheckResult(
                name,
                False,
                f"the brake is tripped at sim_time_ms={first.sim_time_ms}, so the board is "
                "permanently DISARMED and cannot accept thrust. Restart the "
                "engine to clear the latch.",
            )
        remaining_sim_ms = max(0, ESC_ARMING_SIM_MS - first.sim_time_ms)
        # Budget covers the rest of the arming window plus the slew ramp, both
        # converted from virtual time to wall time.
        budget_s = (
            remaining_sim_ms / 1000.0
            + ramp_seconds(POST_ESTOP_PROBE_PWM_US)
        ) / max(1e-6, sim_rate) + slack_s
        with self._thrust_probe([POST_ESTOP_PROBE_PWM_US] * NUM_THRUSTERS) as send:
            armed = self._await_output(
                lambda snapshot: any(pulse != NEUTRAL_US for pulse in snapshot.pwms),
                budget_s,
                send=send,
            )
        if armed is None:
            last = self.backend.latest_outputs()
            seen = "no 0x7FE readback" if last is None else last.describe()
            return CheckResult(
                name,
                False,
                f"the board never accepted a {POST_ESTOP_PROBE_PWM_US} us command within "
                f"{budget_s:.1f} s of wall time, starting from sim_time_ms={first.sim_time_ms} "
                f"({seen}). The post-ESTOP latch claim is therefore UNOBSERVABLE against a board "
                "that never reached ESC_STATE_ACTIVE. Node 2 also holds neutral throughout "
                "arming, so this check needs evidence of thrust before the trip. This check is "
                "reported as FAILED rather than as a partial pass.",
            )
        return armed

    # -- ad hoc ------------------------------------------------------------
    def raw_send(self, can_id: int, payload: bytes) -> CheckResult:
        """
        Write one operator-supplied raw frame and report only that it was written.

        No readback is claimed: asserting "the frame went out" is a statement
        about the transport, so that is exactly what is asserted, and the text
        names the real destination - a UART port, which carries no arbitration id,
        is described as such rather than being reported as "CAN 0xNNN".

        ``raw_send`` is the one place a non-SIL transport may still write.  That
        is deliberate: the operator typed the exact id and bytes, and the tool is a
        pipe for them.  Every *check* refuses to actuate without a readback; this
        does not second-guess an explicit frame, it just refuses to misdescribe it.

        The two safety-critical IDs are gated on their authorization signature,
        because ``node2_app_step()`` ignores frames with the wrong prefix.
        Writing one and reporting success
        would be the same defect as a check that reports a pass it did not earn.
        """
        # Validated FIRST, so the name is never built from a value the function is
        # about to reject: a negative id used to report itself as raw_send_-1 and
        # then raise.
        payload = validate_payload(payload)
        can_id = validate_can_id(can_id)
        name = f"raw_send_0x{can_id:03X}"
        shown = payload.hex(" ").upper() or "<empty>"
        if error := raw_send_error(can_id, payload):
            return CheckResult(name, False, error)
        self.backend.send_frame(can_id, payload)
        return CheckResult(
            name,
            True,
            f"wrote {len(payload)} byte(s) {shown} to {self.backend.describe_destination(can_id)} "
            "with no transport error; this asserts the write only, not any vehicle response",
        )

    def sniff(self, duration_s: float = 1.0) -> CheckResult:
        """Decode and print every frame seen in the window; pass iff there was one."""
        name = "sniff"
        counts: Dict[int, int] = {}
        printed: Dict[int, int] = {}

        def on_frame(can_id: int, payload: bytes) -> None:
            counts[can_id] = counts.get(can_id, 0) + 1
            if printed.get(can_id, 0) < 5:
                printed[can_id] = printed.get(can_id, 0) + 1
                print(f"  [0x{can_id:03X}] {len(payload):2d} B {payload[:16].hex(' ').upper()}")

        self._pump(time.monotonic() + max(0.0, duration_s), on_frame=on_frame)
        if not counts:
            return CheckResult(
                name,
                False,
                f"no frames decoded in {duration_s:.1f} s; a live SIL engine publishes 0x7FE at "
                "100 Hz plus telemetry, so silence means the engine "
                "is not running or the connection is dead",
            )
        summary = ", ".join(f"0x{can_id:03X} x{count}" for can_id, count in sorted(counts.items()))
        return CheckResult(
            name, True, f"decoded {sum(counts.values())} frame(s) in {duration_s:.1f} s: {summary}"
        )

    # -- aggregate ---------------------------------------------------------
    def run_full_smoke(
        self,
        pwm_us: int = SMOKE_SINGLE_PWM_US,
        all_pwm_us: int = SMOKE_ALL_PWM_US,
        solenoid_mask: int = SMOKE_SOLENOID_MASK,
    ) -> StimulusReport:
        """
        Run the whole vehicle in one report, in the only order that is meaningful.

        * The arming gate is first, and nothing before it may send a thruster
          command.  The arming window is measured on the engine's
          virtual clock, so it closes whether or not anyone is watching; once it
          closes the gate can no longer be observed and the check would be
          reporting on something it never saw.
        * The emergency break is last.  It latches for the life of the engine
          (``rov_safety.c`` has no clear path and ``node2_latch_emergency()`` sets
          ``ESC_STATE_DISARMED``), so every check after it would only be observing
          a permanently disarmed board.
        """
        sequence: List[Tuple[str, Callable[[], CheckResult]]] = [
            ("node2_arming", self.test_node2_arming),
            ("node1_env", self.monitor_node1_env),
            ("node3_power", self.monitor_node3_power),
            ("node2_depth", self.monitor_node2_depth),
            ("node2_pwm", lambda: self.test_node2_pwm(0, pwm_us)),
            ("node2_all", lambda: self.test_node2_all(all_pwm_us)),
            ("node2_solenoid", lambda: self.test_node2_solenoid(solenoid_mask)),
            ("emergency_break", self.test_emergency_break),
        ]
        return self.run_plan(sequence)


