"""Compatibility imports for existing companion and dashboard scripts."""

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.rov_can.protocol import (  # noqa: E402,F401
    CAN_ID_EMERGENCY_BREAK,
    CAN_ID_EFUSE_FAULT_ALERT,
    CAN_ID_TIME_SYNC_MASTER,
    CAN_ID_TIME_SYNC_REQ,
    CAN_ID_TIME_SYNC_RESP,
    CAN_ID_THRUSTER_CMD,
    CAN_ID_SOLENOID_CMD,
    CAN_ID_NAV_TELEMETRY,
    CAN_ID_ENV_TELEMETRY,
    CAN_ID_POWER_TELEMETRY,
    CAN_ID_USB_HUB_TELEMETRY,
    CAN_ID_SIL_OUTPUT_STATUS,
    SIL_MAGIC_HEADER,
    SIL_MAGIC_HEADER_LEGACY,
    SIL_PACKET_FMT,
    SIL_PACKET_SIZE,
    SIL_OUTPUT_STATUS_STRUCT,
    unpack_sil_output_status,
    TimeSyncMaster,
    TimeSyncReq,
    TimeSyncResp,
    ThrusterCommand,
    SolenoidCommand,
    NavTelemetry,
    EnvTelemetry,
    PowerTelemetry,
    pack_sil_can_frame,
    unpack_sil_can_frame,
    read_sil_frames,
)
