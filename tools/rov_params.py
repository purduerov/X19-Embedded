"""Centralized ROV parameters parsed directly from shared/include/rov_parameters.h."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Union

_HEADER_PATH = Path(__file__).resolve().parents[1] / "shared" / "include" / "rov_parameters.h"
_DEFINE_RE = re.compile(r"^\s*#define\s+(ROV_[A-Z0-9_]+)\s+\(([^)]+)\)")
_REQUIRED_KEYS = (
    "ROV_HEARTBEAT_TIMEOUT_MS",
    "ROV_THROTTLE_MIN",
    "ROV_THROTTLE_MAX",
    "ROV_THROTTLE_STOP",
    "ROV_NUM_THRUSTERS",
    "ROV_PWM_MIN_US",
    "ROV_PWM_MAX_US",
    "ROV_PWM_STOP_US",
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


def _load_params() -> Dict[str, Union[int, float]]:
    if not _HEADER_PATH.is_file():
        raise RuntimeError(f"Authoritative header not found: {_HEADER_PATH}")
    params: Dict[str, Union[int, float]] = {}
    for line in _HEADER_PATH.read_text(encoding="utf-8").splitlines():
        match = _DEFINE_RE.match(line)
        if not match:
            continue
        name, raw_val = match.groups()
        parsed = _parse_literal(raw_val)
        if parsed is not None:
            params[name] = parsed
    missing = [k for k in _REQUIRED_KEYS if k not in params]
    if missing:
        raise RuntimeError(f"Missing required constants in {_HEADER_PATH}: {', '.join(missing)}")
    return params


PARAMS: Dict[str, Union[int, float]] = _load_params()
globals().update(PARAMS)
HEARTBEAT_TIMEOUT_S: float = float(PARAMS["ROV_HEARTBEAT_TIMEOUT_MS"]) / 1000.0
