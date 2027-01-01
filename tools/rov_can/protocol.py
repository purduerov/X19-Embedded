"""
CAN payload codecs for the vehicle tools and the SIL TCP bridge.
Matches the C framing used in rov_can_protocol.h and sil_bridge_server.c.
"""

import math
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from typing import List, Optional, Tuple

from tools.rov_params import (
    ROV_NUM_SOLENOIDS,
    ROV_NUM_SOLENOID_CHANNELS,
    ROV_NUM_THRUSTERS,
    ROV_PWM_MAX_US,
    ROV_PWM_MIN_US,
    ROV_PWM_STOP_US,
    ROV_THROTTLE_MAX,
    ROV_THROTTLE_MIN,
)

# Node 2 recognizes the two-byte prefixes. Host stop requests carry a reason byte.
EMERGENCY_SIGNATURE = b"\xAA\x55"
EMERGENCY_FRAME = EMERGENCY_SIGNATURE + b"\x01"
EFUSE_SIGNATURE = b"\xEF\x01"

# Arbitration CAN IDs
STANDARD_ID_MAX = 0x7FF
MAX_FD_PAYLOAD = 64
CAN_ID_EMERGENCY_BREAK   = 0x001
CAN_ID_EFUSE_FAULT_ALERT = 0x005
CAN_ID_TIME_SYNC_MASTER  = 0x010
CAN_ID_TIME_SYNC_REQ     = 0x011
CAN_ID_TIME_SYNC_RESP    = 0x012
CAN_ID_THRUSTER_CMD      = 0x100
CAN_ID_SOLENOID_CMD      = 0x110
CAN_ID_NAV_TELEMETRY     = 0x200
CAN_ID_ENV_TELEMETRY     = 0x210
CAN_ID_POWER_TELEMETRY   = 0x300
CAN_ID_USB_HUB_TELEMETRY = 0x310
CAN_ID_SIL_OUTPUT_STATUS = 0x7FE  # SIL-only mock BSP output snapshot, not a vehicle CAN message

SAFETY_SIGNATURES = {
    CAN_ID_EMERGENCY_BREAK: EMERGENCY_SIGNATURE,
    CAN_ID_EFUSE_FAULT_ALERT: EFUSE_SIGNATURE,
}


def is_stop_request(can_id: int, payload: bytes) -> bool:
    """Mirror Node 2's prefix checks. Only output readback can confirm a brake."""
    prefix = SAFETY_SIGNATURES.get(can_id)
    return prefix is not None and payload.startswith(prefix)


def non_vehicle_frame(msg) -> str | None:
    """Classify python-can frames before losing the identifier and frame type flags."""
    if msg.is_error_frame:
        return "error frame"
    if msg.is_remote_frame:
        return "remote request"
    if msg.is_extended_id:
        return "extended frame"
    if not 0 <= msg.arbitration_id <= STANDARD_ID_MAX:
        return "invalid standard ID"
    return None


SIL_MAGIC_HEADER = 0x524F5643  # "ROVC"
SIL_MAGIC_HEADER_LEGACY = 0x58313943  # "X19C"
SIL_PACKET_FMT = "<IIB64s"
SIL_PACKET_SIZE = struct.calcsize(SIL_PACKET_FMT)

# A physical CAN FD sender must never round a short command up to a valid
# one. SIL has its own explicit length byte and can inject malformed frames.
CAN_FD_LENGTHS = (*range(9), 12, 16, 20, 24, 32, 48, 64)


def require_can_fd_length(payload: bytes) -> None:
    if len(payload) not in CAN_FD_LENGTHS:
        raise ValueError(
            f"CAN FD cannot send exactly {len(payload)} bytes. "
            "Use 0-8, 12, 16, 20, 24, 32, 48 or 64 bytes."
        )


def checked_payload(can_id: int, payload: bytes, *, physical: bool) -> bytes:
    """Validate a standard X19 data frame before opening or writing to a transport."""
    if not isinstance(can_id, int) or isinstance(can_id, bool):
        raise TypeError("CAN id must be an integer")
    if not 0 <= can_id <= STANDARD_ID_MAX:
        raise ValueError(f"CAN id 0x{can_id:X} outside 11-bit range")
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TypeError("CAN payload must be bytes")
    payload = bytes(payload)
    if len(payload) > MAX_FD_PAYLOAD:
        raise ValueError(f"payload {len(payload)} B exceeds CAN FD max {MAX_FD_PAYLOAD} B")
    if physical:
        require_can_fd_length(payload)
    return payload


_STRUCT_TIME_SYNC_MASTER = struct.Struct("<QIB3x")
_STRUCT_TIME_SYNC_REQ = struct.Struct("<BBHIQ")
_STRUCT_TIME_SYNC_RESP = struct.Struct("<BBHIQQQ")
_STRUCT_8h = struct.Struct("<8h")
_STRUCT_H = struct.Struct("<H")
_STRUCT_NAV_TS = struct.Struct("<Q8fB")
_STRUCT_NAV_LEGACY = struct.Struct("<8fB")
_STRUCT_ENV = struct.Struct("<3fBHH")
_STRUCT_POWER = struct.Struct("<HHHH4HhH")
_STRUCT_SIL_PACKET = struct.Struct(SIL_PACKET_FMT)
_SIL_HEADERS = tuple(struct.pack('<I', magic) for magic in (SIL_MAGIC_HEADER, SIL_MAGIC_HEADER_LEGACY))
SIL_OUTPUT_STATUS_STRUCT = struct.Struct("<8HBHI")

def unpack_sil_output_status(data: bytes, *, validate: bool = False) -> Tuple[List[int], bool, int, int]:
    """Decode a raw capture. Control clients require a consistent snapshot."""
    if len(data) < SIL_OUTPUT_STATUS_STRUCT.size:
        raise ValueError(f"SIL output status requires {SIL_OUTPUT_STATUS_STRUCT.size} bytes, got {len(data)}")
    *pwms, brake_active, solenoids, sim_time_ms = SIL_OUTPUT_STATUS_STRUCT.unpack(
        data[:SIL_OUTPUT_STATUS_STRUCT.size]
    )
    if validate:
        if len(data) != SIL_OUTPUT_STATUS_STRUCT.size or brake_active not in (0, 1):
            raise ValueError("Invalid SIL output size or brake flag")
        if any(not ROV_PWM_MIN_US <= value <= ROV_PWM_MAX_US for value in pwms):
            raise ValueError("Invalid SIL output pulse width")
        if not valid_solenoid_mask(solenoids) or conflicting_solenoid_valve(solenoids) is not None:
            raise ValueError("Invalid SIL output solenoid mask")
        if brake_active and (solenoids or any(value != ROV_PWM_STOP_US for value in pwms)):
            raise ValueError("SIL outputs remain active with the simulated brake engaged")
    return list(pwms), bool(brake_active), solenoids, sim_time_ms


def sil_tick_advanced(previous: int, current: int) -> bool:
    """Accept 32-bit clock wrap. A duplicate cannot renew feedback freshness."""
    delta = (current - previous) & 0xFFFFFFFF
    if delta >= 0x80000000:
        raise ValueError("SIL output clock moved backwards")
    return delta != 0


@dataclass
class TimeSyncMaster:
    master_time_us: int
    sync_seq: int
    flags: int = 1

    def pack(self) -> bytes:
        return _STRUCT_TIME_SYNC_MASTER.pack(self.master_time_us, self.sync_seq, self.flags)

    @classmethod
    def unpack(cls, data: bytes) -> "TimeSyncMaster":
        if len(data) < 16:
            raise ValueError(f"TimeSyncMaster requires at least 16 bytes, got {len(data)}")
        master_us, seq, flags = _STRUCT_TIME_SYNC_MASTER.unpack(data[:16])
        return cls(master_time_us=master_us, sync_seq=seq, flags=flags)

@dataclass
class TimeSyncReq:
    target_node_id: int
    seq: int
    flags: int
    t1_us: int

    def pack(self) -> bytes:
        return _STRUCT_TIME_SYNC_REQ.pack(self.target_node_id, self.seq, 0, self.flags, self.t1_us)

    @classmethod
    def unpack(cls, data: bytes) -> "TimeSyncReq":
        if len(data) < 16:
            raise ValueError(f"TimeSyncReq requires at least 16 bytes, got {len(data)}")
        target, seq, _, flags, t1 = _STRUCT_TIME_SYNC_REQ.unpack(data[:16])
        return cls(target_node_id=target, seq=seq, flags=flags, t1_us=t1)

@dataclass
class TimeSyncResp:
    responder_node_id: int
    seq: int
    status: int
    t1_us: int
    t2_us: int
    t3_us: int

    def pack(self) -> bytes:
        return _STRUCT_TIME_SYNC_RESP.pack(self.responder_node_id, self.seq, 0, self.status, self.t1_us, self.t2_us, self.t3_us)

    @classmethod
    def unpack(cls, data: bytes) -> "TimeSyncResp":
        if len(data) < 32:
            raise ValueError(f"TimeSyncResp requires at least 32 bytes, got {len(data)}")
        node_id, seq, _, status, t1, t2, t3 = _STRUCT_TIME_SYNC_RESP.unpack(data[:32])
        return cls(responder_node_id=node_id, seq=seq, status=status, t1_us=t1, t2_us=t2, t3_us=t3)

def _channels(values, name: str) -> List[int]:
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray)):
        raise TypeError(f"{name} requires an ordered sequence of channel values")
    if len(values) != ROV_NUM_THRUSTERS:
        raise ValueError(f"{name} requires exactly {ROV_NUM_THRUSTERS} values")
    return list(values)


def _validated_pwms(pwms) -> List[int]:
    """Accept whole microseconds from the dashboard without saturating bad commands."""
    values = _channels(pwms, "PWM command")
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"PWM values must be numbers, got {value!r}")
        if isinstance(value, float) and not value.is_integer():
            raise ValueError(f"PWM values must be finite whole microseconds, got {value!r}")
        if not ROV_PWM_MIN_US <= value <= ROV_PWM_MAX_US:
            raise ValueError(f"PWM values must stay within {ROV_PWM_MIN_US}-{ROV_PWM_MAX_US} us")
    return [int(value) for value in values]


def _pwm_view(throttles: List[int]) -> List[int]:
    """Mirror mock BSP DShot readback. Odd magnitudes round toward zero."""
    for value in throttles:
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Signed throttle must use integer units")
        if not ROV_THROTTLE_MIN <= value <= ROV_THROTTLE_MAX:
            raise ValueError(f"Signed throttle must be in {ROV_THROTTLE_MIN}..{ROV_THROTTLE_MAX}, with zero for stop")
    return [ROV_PWM_STOP_US + int(t / 2) for t in throttles]


@dataclass
class ThrusterCommand:
    """Supply either the signed wire command or its legacy pulse-width equivalent."""

    pwm_us: Optional[List[int]] = None  # Legacy 1000 - 2000 us view (mapped to -1000..+1000)
    throttle: Optional[List[int]] = None  # Wire format: 8 channels signed (-1000..+1000, 0 = stop)

    def __post_init__(self) -> None:
        if self.throttle is None:
            self.pwm_us = _validated_pwms(self.pwm_us)
            self.throttle = [(us - ROV_PWM_STOP_US) * 2 for us in self.pwm_us]
        elif self.pwm_us is None:
            self.throttle = _channels(self.throttle, "Signed throttle")
            self.pwm_us = _pwm_view(self.throttle)
        else:
            raise ValueError("Supply exactly one of pwm_us or throttle")

    def pack(self) -> bytes:
        values = _channels(self.throttle, "Signed throttle")
        if self.pwm_us != _pwm_view(values):
            raise ValueError("Throttle and PWM views disagree. Construct a new command for changed values.")
        return _STRUCT_8h.pack(*values)

    @classmethod
    def unpack(cls, data: bytes) -> "ThrusterCommand":
        if len(data) != _STRUCT_8h.size:
            raise ValueError(f"ThrusterCommand requires exactly {_STRUCT_8h.size} bytes, got {len(data)}")
        throttles = list(_STRUCT_8h.unpack(data))
        return cls(throttle=throttles)

SOLENOID_VALVES = ROV_NUM_SOLENOIDS
SOLENOID_MASK_BITS = ROV_NUM_SOLENOID_CHANNELS
SOLENOID_MASK_MAX = (1 << SOLENOID_MASK_BITS) - 1


def valid_solenoid_mask(mask: int) -> bool:
    return isinstance(mask, int) and not isinstance(mask, bool) and 0 <= mask <= SOLENOID_MASK_MAX


def solenoid_channel_label(channel: int) -> str:
    """DBC valve numbers start at one. The corresponding CAN bit starts at zero."""
    if not 0 <= channel < SOLENOID_MASK_BITS:
        raise ValueError(f"Unknown solenoid channel {channel}")
    direction = "Retract" if channel % 2 else "Extend"
    return f"V{channel // 2 + 1} {direction} (Ch {channel})"


def solenoid_labels(mask: int) -> List[str]:
    return [solenoid_channel_label(i) for i in range(SOLENOID_MASK_BITS) if mask & (1 << i)]


def conflicting_solenoid_valve(mask: int) -> Optional[int]:
    """
    Return the zero-based index of the first conflicting valve, else None.

    Node 2 clears all solenoid outputs if it receives a conflicting mask.
    The dashboard and stimulus tool use this check to refuse it before sending.
    """
    for valve in range(SOLENOID_VALVES):
        pair_mask = 0x3 << (2 * valve)
        if (mask & pair_mask) == pair_mask:
            return valve
    return None


@dataclass
class SolenoidCommand:
    solenoid_mask: int  # 10 bits

    def pack(self) -> bytes:
        if not valid_solenoid_mask(self.solenoid_mask):
            raise ValueError(f"Solenoid mask must be an integer in 0..{SOLENOID_MASK_MAX}")
        if conflicting_solenoid_valve(self.solenoid_mask) is not None:
            raise ValueError("Opposing coils requested on the same valve")
        return _STRUCT_H.pack(self.solenoid_mask)

    @classmethod
    def unpack(cls, data: bytes) -> "SolenoidCommand":
        if len(data) != _STRUCT_H.size:
            raise ValueError(f"SolenoidCommand requires exactly {_STRUCT_H.size} bytes, got {len(data)}")
        (mask,) = _STRUCT_H.unpack(data)
        # Preserve the receive policy in rov_can_unpack_solenoid_cmd().
        mask &= SOLENOID_MASK_MAX
        if conflicting_solenoid_valve(mask) is not None:
            raise ValueError("Opposing coils requested on the same valve")
        return cls(solenoid_mask=mask)

@dataclass
class NavTelemetry:
    q_w: float
    q_x: float
    q_y: float
    q_z: float
    gyro_x_rad_s: float
    gyro_y_rad_s: float
    gyro_z_rad_s: float
    depth_meters: float
    imu_status: int
    timestamp_us: int = 0
    depth_status: int = 0  # legacy (0), valid (1), pending (2), unavailable (3)

    @property
    def imu_available(self) -> bool:
        """Node 2 sends status zero with an identity pose if acquisition fails."""
        quat = (self.q_w, self.q_x, self.q_y, self.q_z)
        rates = (self.gyro_x_rad_s, self.gyro_y_rad_s, self.gyro_z_rad_s)
        # Match imu_state_valid in drivers/src/imu_attitude.c. A zero rate
        # is valid while stationary, but a zero quaternion has no orientation.
        return (self.imu_status != 0 and all(map(math.isfinite, (*quat, *rates)))
                and math.hypot(*quat) > 1e-5)

    @property
    def depth_available(self) -> bool:
        return self.depth_status in (0, 1) and math.isfinite(self.depth_meters) and self.depth_meters >= 0.0

    @property
    def depth_label(self) -> str:
        if self.depth_available:
            return f"{self.depth_meters:.2f} m"
        return "Pending" if self.depth_status == 2 else "Unavailable"

    @classmethod
    def unpack(cls, data: bytes) -> "NavTelemetry":
        if len(data) in (41, 48):
            ts_us, qw, qx, qy, qz, gx, gy, gz, depth, status = _STRUCT_NAV_TS.unpack(data[:41])
            return cls(
                q_w=qw, q_x=qx, q_y=qy, q_z=qz,
                gyro_x_rad_s=gx, gyro_y_rad_s=gy, gyro_z_rad_s=gz,
                depth_meters=depth, imu_status=status, timestamp_us=ts_us,
                depth_status=data[41] if len(data) >= 48 else 0,
            )
        elif len(data) == 33:
            qw, qx, qy, qz, gx, gy, gz, depth, status = _STRUCT_NAV_LEGACY.unpack(data[:33])
            return cls(
                q_w=qw, q_x=qx, q_y=qy, q_z=qz,
                gyro_x_rad_s=gx, gyro_y_rad_s=gy, gyro_z_rad_s=gz,
                depth_meters=depth, imu_status=status, timestamp_us=0
            )
        else:
            raise ValueError(f"NavTelemetry requires 33, 41 or 48 bytes, got {len(data)}")

@dataclass
class EnvTelemetry:
    pressure_hpa: float
    humidity_pct: float
    temperature_c: float
    leak_flags: int
    rail_voltage_mv: int
    rail_current_ma: int
    vacuum_state: int = 0

    @property
    def vacuum_label(self) -> str:
        states = ("Idle or legacy", "Pumping", "Testing", "Passed", "Failed", "Unavailable")
        return states[self.vacuum_state] if 0 <= self.vacuum_state < len(states) else "Unknown"

    @property
    def measurement_available(self) -> bool:
        # Node 1 sends zero pressure on failure. Zero humidity or temperature
        # can be real, so those fields cannot identify missing samples alone.
        return (
            self.vacuum_state != 5 and math.isfinite(self.pressure_hpa) and self.pressure_hpa > 0
            and 0 <= self.humidity_pct <= 100 and math.isfinite(self.temperature_c)
        )

    @property
    def enclosure_status(self) -> str:
        if self.leak_flags:
            return "LEAK ALERT!"
        if not self.measurement_available:
            return "BME280 unavailable"
        if self.vacuum_state == 4:
            return "Vacuum test failed"
        return "OK" if self.vacuum_state in (0, 1, 2, 3) else "Unknown vacuum state"

    @classmethod
    def unpack(cls, data: bytes) -> "EnvTelemetry":
        if len(data) not in (17, 20):
            raise ValueError(f"EnvTelemetry requires 17 or 20 bytes, got {len(data)}")
        p, h, t, flags, rail_mv, rail_ma = _STRUCT_ENV.unpack(data[:17])
        return cls(
            pressure_hpa=p,
            humidity_pct=h,
            temperature_c=t,
            leak_flags=flags,
            rail_voltage_mv=rail_mv,
            rail_current_ma=rail_ma,
            vacuum_state=data[17] if len(data) == 20 else 0,
        )

@dataclass
class PowerTelemetry:
    """Node 3 sample. The legacy PCB field holds the highest valid
    converter or board temperature. A zero on a fault can mean no reading.
    """
    tether_voltage_mv: int
    tether_current_ma: int
    v5_voltage_mv: int
    v5_current_ma: int
    v12_current_ma: List[int]
    pcb_temp_c_tenths: int
    status_flags: int

    @property
    def faulted(self) -> bool:
        return bool(self.status_flags & 0x0001)

    @classmethod
    def unpack(cls, data: bytes) -> "PowerTelemetry":
        if len(data) < 20:
            raise ValueError(f"PowerTelemetry requires at least 20 bytes, got {len(data)}")
        tv, ti, v5v, v5i, b1, b2, b3, b4, temp, flags = _STRUCT_POWER.unpack(data[:20])
        return cls(
            tether_voltage_mv=tv, tether_current_ma=ti,
            v5_voltage_mv=v5v, v5_current_ma=v5i,
            v12_current_ma=[b1, b2, b3, b4],
            pcb_temp_c_tenths=temp, status_flags=flags
        )

def pack_sil_can_frame(can_id: int, payload: bytes) -> bytes:
    """Wraps a CAN FD frame into the SIL TCP stream format."""
    payload = checked_payload(can_id, payload, physical=False)
    padded = payload.ljust(MAX_FD_PAYLOAD, b"\x00")
    return _STRUCT_SIL_PACKET.pack(SIL_MAGIC_HEADER, can_id, len(payload), padded)

def unpack_sil_can_frame(chunk: bytes) -> Tuple[int, bytes]:
    """Unpacks a SIL TCP frame into (can_id, payload_bytes)."""
    if len(chunk) < SIL_PACKET_SIZE:
        raise ValueError(f"SIL CAN frame requires at least {SIL_PACKET_SIZE} bytes, got {len(chunk)}")
    magic, can_id, length, data = _STRUCT_SIL_PACKET.unpack(chunk[:SIL_PACKET_SIZE])
    if magic != SIL_MAGIC_HEADER and magic != SIL_MAGIC_HEADER_LEGACY:
        raise ValueError(f"Invalid magic header: {hex(magic)}")
    if length > MAX_FD_PAYLOAD:
        raise ValueError(f"Invalid payload length: {length} (exceeds 64)")
    if can_id > STANDARD_ID_MAX:
        raise ValueError(f"CAN id 0x{can_id:X} outside 11-bit range")
    return can_id, data[:length]


def read_sil_frames(buffer: bytearray, chunk: bytes) -> List[Tuple[int, bytes]]:
    """Consume complete frames and retain at most one incomplete packet."""
    limit = 65536
    buffer.extend(chunk[-limit:])
    if len(buffer) > limit:
        del buffer[:-limit]
    frames = []
    offset = 0
    # Discard noise immediately so a reader requesting one packet at a
    # time can read more than a single byte on its next recv().
    while len(buffer) - offset >= 4:
        if not buffer.startswith(_SIL_HEADERS, offset):
            offset += 1
            continue
        if len(buffer) - offset < SIL_PACKET_SIZE:
            break
        _, can_id, length, payload = _STRUCT_SIL_PACKET.unpack_from(buffer, offset)
        if length > MAX_FD_PAYLOAD:
            offset += 1
            continue
        if can_id <= STANDARD_ID_MAX:
            frames.append((can_id, payload[:length]))
        offset += SIL_PACKET_SIZE
    del buffer[:offset]
    return frames
