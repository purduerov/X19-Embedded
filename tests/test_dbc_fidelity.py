"""
Unit & Integration Test: X19 CAN FD DBC Fidelity Test.
Verifies that encoding and decoding messages using shared/can/x19_rov.dbc
matches the exact binary layout of the C structs in rov_can_protocol.h.
"""

import math
import struct
import sys
from pathlib import Path
import cantools

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.rov_can.protocol import SolenoidCommand, ThrusterCommand, solenoid_labels

DBC_PATH = ROOT / "shared" / "can" / "x19_rov.dbc"


def test_dbc_loads():
    assert DBC_PATH.exists(), f"DBC file not found at {DBC_PATH}"
    db = cantools.database.load_file(str(DBC_PATH))
    assert len(db.messages) == 13


def test_thruster_cmd_fidelity():
    db = cantools.database.load_file(str(DBC_PATH))
    msg = db.get_message_by_name("THRUSTER_CMD")
    throttles = [0, 200, -200, 100, -100, 800, -800, 1000]

    # C struct layout: 8x int16_t (<8h)
    c_raw = struct.pack("<8h", *throttles)

    signals = {f"thruster_{i+1}_throttle": throttles[i] for i in range(8)}
    dbc_encoded = msg.encode(signals)
    assert dbc_encoded == c_raw
    assert ThrusterCommand(throttle=throttles).pack() == dbc_encoded

    dbc_decoded = msg.decode(c_raw)
    for i in range(8):
        assert dbc_decoded[f"thruster_{i+1}_throttle"] == throttles[i]


def test_solenoid_fidelity():
    msg = cantools.database.load_file(str(DBC_PATH)).get_message_by_name("SOLENOID_CMD")
    assert msg.decode(b"\x00\xfc")["solenoid_unused"] == 63
    for bit in range(10):
        raw = SolenoidCommand(1 << bit).pack()
        active = [name for name, selected in msg.decode(raw).items() if selected]
        valve = bit // 2 + 1
        direction = "retract" if bit % 2 else "extend"
        assert active == [f"valve_{valve}_{direction}"]
        assert solenoid_labels(1 << bit) == [f"V{valve} {direction.title()} (Ch {bit})"]


def test_emergency_break_fidelity():
    db = cantools.database.load_file(str(DBC_PATH))
    msg = db.get_message_by_name("EMERGENCY_BREAK")

    # Byte 0: 0xAA, Byte 1: 0x55, Byte 2: 0x06 (probe 0 & probe 1 active)
    c_raw = bytes([0xAA, 0x55, 0x06, 0x00, 0x00, 0x00, 0x00, 0x00])
    decoded = msg.decode(c_raw)
    assert decoded["magic_byte_0"] == 0xAA
    assert decoded["magic_byte_1"] == 0x55
    assert decoded["leak_bme280"] == 0
    assert decoded["leak_floor_probe_0"] == 1
    assert decoded["leak_floor_probe_1"] == 1


def test_nav_telemetry_fidelity():
    db = cantools.database.load_file(str(DBC_PATH))
    msg = db.get_message_by_name("NAV_TELEMETRY")

    # C struct: uint64_t ts, 4x float quat, 3x float gyro, 1x float depth, uint8_t IMU + depth status, 6B pad (<Q8fBB6x)
    ts_us = 123456789
    qw, qx, qy, qz = 1.0, 0.0, 0.0, 0.0
    gx, gy, gz = 0.05, -0.02, 0.15
    depth = 2.45
    status = 3

    c_raw = struct.pack("<Q8fBB6x", ts_us, qw, qx, qy, qz, gx, gy, gz, depth, status, 1)
    decoded = msg.decode(c_raw)

    assert decoded["timestamp_us"] == ts_us
    assert math.isclose(decoded["q_w"], qw, abs_tol=1e-5)
    assert math.isclose(decoded["gyro_x_rad_s"], gx, abs_tol=1e-5)
    assert math.isclose(decoded["depth_meters"], depth, abs_tol=1e-3)
    assert decoded["imu_status"] == status
    assert decoded["depth_status"] == 1
    assert msg.decode(c_raw[:41] + bytes(7))["depth_status"] == 0


def test_env_telemetry_fidelity():
    db = cantools.database.load_file(str(DBC_PATH))
    msg = db.get_message_by_name("ENV_TELEMETRY")

    # Preserve the legacy offsets as the status bytes replace trailing padding.
    press = 1013.25
    hum = 45.5
    temp = 24.2
    leak = 0x01  # BME280 leak bit
    rail_mv = 5120
    rail_ma = 1450

    c_raw = struct.pack("<3fBHHB2x", press, hum, temp, leak, rail_mv, rail_ma, 3)
    decoded = msg.decode(c_raw)

    assert math.isclose(decoded["pressure_hpa"], press, abs_tol=1e-2)
    assert math.isclose(decoded["humidity_pct"], hum, abs_tol=1e-2)
    assert math.isclose(decoded["temperature_c"], temp, abs_tol=1e-2)
    assert decoded["leak_bme280"] == 1
    assert decoded["leak_floor_probe_0"] == 0
    assert decoded["rail_voltage_mv"] == rail_mv
    assert decoded["rail_current_ma"] == rail_ma
    assert decoded["vacuum_state"] == 3
    assert msg.decode(c_raw[:17] + bytes(3))["vacuum_state"] == 0


def test_power_telemetry_fidelity():
    db = cantools.database.load_file(str(DBC_PATH))
    msg = db.get_message_by_name("POWER_TELEMETRY")

    # C struct: <HHHH4HhH (tether_v, tether_i, v5, i5, b1, b2, b3, b4, pcb_temp_tenths, status)
    tether_v = 48000
    tether_i = 12500
    v5_v = 5200
    v5_i = 3200
    b1, b2, b3, b4 = 1500, 1600, 1400, 1550
    pcb_temp = 325  # 32.5 deg C
    status = 0x0001

    c_raw = struct.pack("<HHHH4HhH", tether_v, tether_i, v5_v, v5_i, b1, b2, b3, b4, pcb_temp, status)
    decoded = msg.decode(c_raw)

    assert decoded["tether_voltage_mv"] == tether_v
    assert decoded["tether_current_ma"] == tether_i
    assert decoded["v5_voltage_mv"] == v5_v
    assert decoded["v12_brick1_current_ma"] == b1
    assert math.isclose(decoded["pcb_temp_c"], 32.5, abs_tol=1e-2)
    assert decoded["status_flags"] == status


def test_bootloader_fidelity():
    db = cantools.database.load_file(str(DBC_PATH))
    cmd = db.get_message_by_name("BOOTLOADER_CMD")
    wire = struct.pack("<BBBBIII", 6, 2, 2, 8, 0x01234567, 123, 0xABCD)
    fields = cmd.decode(wire, decode_choices=False)
    assert fields == dict(boot_cmd=6, target_node_id=2, protocol_version=2, reply_to=8,
                          transfer_id=0x01234567, argument_0=123, argument_1=0xABCD)
    data = db.get_message_by_name("BOOTLOADER_DATA")
    wire = struct.pack("<BBHI48s6xH", 2, 48, 123, 0x01234567, bytes(range(48)), 0xABCD)
    assert data.decode(wire) == dict(target_node_id=2, chunk_length=48, chunk_index=123,
                                     transfer_id=0x01234567, chunk_crc16=0xABCD)


if __name__ == "__main__":
    test_dbc_loads()
    test_thruster_cmd_fidelity()
    test_solenoid_fidelity()
    test_emergency_break_fidelity()
    test_nav_telemetry_fidelity()
    test_env_telemetry_fidelity()
    test_power_telemetry_fidelity()
    test_bootloader_fidelity()
    print("All DBC fidelity tests passed successfully!")
