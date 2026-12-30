"""Purdue ROV X19 CAN Stimulus - Constants & Parameter Mirrors."""

from __future__ import annotations

from typing import Tuple

from tools.rov_params import (
    ROV_NUM_THRUSTERS,
    ROV_PWM_MAX_US,
    ROV_PWM_MIN_US,
    ROV_PWM_STOP_US,
    ROV_THRUSTER_SLEW_UNITS_PER_SEC,
)

from tools.rov_can.protocol import (
    SAFETY_SIGNATURES,
    EFUSE_SIGNATURE,
    EMERGENCY_FRAME,
    EMERGENCY_SIGNATURE,
    ThrusterCommand,
)

NUM_THRUSTERS = ROV_NUM_THRUSTERS
NEUTRAL_US = ROV_PWM_STOP_US
PWM_MIN_US = ROV_PWM_MIN_US
PWM_MAX_US = ROV_PWM_MAX_US
NEUTRAL_PWMS: Tuple[int, ...] = (NEUTRAL_US,) * NUM_THRUSTERS
COMMAND_PERIOD_S = 0.050
ESC_ARMING_SIM_MS = 3000
MIN_ARMING_SAMPLES = 3
SIM_MS_PER_WALL_S = 0.8
SIM_WALL_SLACK_S = 6.0
UNAUTHORIZED_FRAME = b"\xAA\x56\x01"


def ramp_seconds(pulse_us: int) -> float:
    """Time from neutral to the wire command, before rounding up to a simulator tick."""
    command = ThrusterCommand(pwm_us=[pulse_us] * NUM_THRUSTERS)
    return abs(command.throttle[0]) / ROV_THRUSTER_SLEW_UNITS_PER_SEC


MAX_SIL_PAYLOAD = 64

DEFAULT_SIL_HOST = "127.0.0.1"
DEFAULT_SIL_PORT = 8765
DEFAULT_RECV_TIMEOUT_S = 0.5
SOCKET_TIMEOUT_S = 2.0

FIRST_OUTPUT_TIMEOUT_S = 3.0
READ_POLL_S = 0.02
RAMP_TIMEOUT_S = max(ramp_seconds(PWM_MIN_US), ramp_seconds(PWM_MAX_US)) / SIM_MS_PER_WALL_S + SIM_WALL_SLACK_S
NEUTRAL_TIMEOUT_S = RAMP_TIMEOUT_S
SOLENOID_OBSERVE_TIMEOUT_S = 1.5
UNAUTHORIZED_FRAME_WINDOW_S = 0.40
ESTOP_LATCH_WINDOW_S = 0.50
EMERGENCY_TIMEOUT_S = 3.0
MIN_TELEMETRY_HZ = 20.0
# sil_bridge_server.c gates both enclosure (unless leaking) and power at 1 Hz.
SLOW_TELEMETRY_SIM_PERIOD_MS = 1000
POWER_TELEMETRY_SIM_PERIOD_MS = SLOW_TELEMETRY_SIM_PERIOD_MS

SMOKE_SINGLE_PWM_US = 1700
SMOKE_ALL_PWM_US = 1650
SMOKE_SOLENOID_MASK = 0x0001
POST_ESTOP_PROBE_PWM_US = 1800
