"""Read numeric limits from the firmware's parameter and safety headers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Union

_INCLUDE = Path(__file__).resolve().parents[1] / "shared" / "include"
# Accept a complete literal definition, never the leading term of an expression.
_DEFINE_RE = re.compile(r"\s*#define\s+(ROV_[A-Z0-9_]+)\s+\(([^)]+)\)\s*(?://.*|/\*.*\*/\s*)?")
_REQUIRED_KEYS = (
    "ROV_ESC_ARMING_TIME_MS",
    "ROV_HEARTBEAT_TIMEOUT_MS",
    "ROV_NUM_SOLENOID_CHANNELS",
    "ROV_THRUSTER_SLEW_UNITS_PER_SEC",
    "ROV_THROTTLE_MIN",
    "ROV_THROTTLE_MAX",
    "ROV_THROTTLE_STOP",
    "ROV_NUM_THRUSTERS",
    "ROV_PWM_MIN_US",
    "ROV_PWM_MAX_US",
    "ROV_PWM_STOP_US",
    "ROV_TETHER_MAX_CURRENT_A",
    "ROV_TETHER_MAX_POWER_W",
    "ROV_LOGIC_RAIL_MAX_CURRENT_A",
    "ROV_LOGIC_RAIL_MAX_POWER_W",
    "ROV_NUM_12V_BRICKS",
    "ROV_BRICK_MAX_CURRENT_A",
)


def _parse_literal(raw: str) -> Union[int, float, None]:
    token = raw.strip()
    if re.fullmatch(r"[+-]?0[xX][0-9a-fA-F]+[uUlL]*", token):
        return int(token.rstrip("uUlL"), 16)
    if re.fullmatch(r"[+-]?\d+[uUlL]*", token):
        return int(token.rstrip("uUlL"), 10)
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?[fF]?", token):
        return float(token.rstrip("fF"))
    return None


def _load_params(header: Path, required: tuple[str, ...]) -> Dict[str, Union[int, float]]:
    if not header.is_file():
        raise RuntimeError(f"Authoritative header not found: {header}")
    params: Dict[str, Union[int, float]] = {}
    for line in header.read_text(encoding="utf-8").splitlines():
        match = _DEFINE_RE.fullmatch(line)
        if not match:
            continue
        name, raw_val = match.groups()
        parsed = _parse_literal(raw_val)
        if parsed is not None:
            params[name] = parsed
    missing = [k for k in required if k not in params]
    if missing:
        raise RuntimeError(f"Missing required numeric constants in {header}: {', '.join(missing)}")
    return params


PARAMS = _load_params(_INCLUDE / "rov_parameters.h", _REQUIRED_KEYS)
PARAMS.update(_load_params(_INCLUDE / "rov_safety.h", ("ROV_PCB_MAX_SAFE_TEMP_C", "ROV_BRICK_MAX_SAFE_TEMP_C")))
globals().update(PARAMS)
HEARTBEAT_TIMEOUT_S: float = float(PARAMS["ROV_HEARTBEAT_TIMEOUT_MS"]) / 1000.0
