#!/usr/bin/env python3
"""
Purdue ROV CAN FD Telemetry Sniffer & Live Dashboard.
Decodes navigation, environment, power, and signed thruster command streams.
Purdue ROV 2026-2027.
"""

import sys
import time
import argparse
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.rov_can.protocol import (
    CAN_ID_EMERGENCY_BREAK,
    CAN_ID_EFUSE_FAULT_ALERT,
    is_stop_request,
    non_vehicle_frame,
    CAN_ID_TIME_SYNC_MASTER,
    CAN_ID_TIME_SYNC_REQ,
    CAN_ID_TIME_SYNC_RESP,
    CAN_ID_THRUSTER_CMD,
    CAN_ID_SOLENOID_CMD,
    CAN_ID_NAV_TELEMETRY,
    CAN_ID_ENV_TELEMETRY,
    CAN_ID_POWER_TELEMETRY,
    CAN_ID_USB_HUB_TELEMETRY,
    EnvTelemetry,
    NavTelemetry,
    PowerTelemetry,
    SOLENOID_MASK_MAX,
    solenoid_labels,
    SolenoidCommand,
    ThrusterCommand,
    TimeSyncMaster,
    TimeSyncReq,
    TimeSyncResp,
)

_last_sec = None
_last_ts_str = ""


def _format_timestamp(timestamp: float) -> str:
    """Formats CAN message timestamp into HH:MM:SS string, caching results by integer second."""
    global _last_sec, _last_ts_str
    sec = int(timestamp)
    if sec != _last_sec:
        _last_sec = sec
        _last_ts_str = time.strftime("%H:%M:%S", time.localtime(sec))
    return _last_ts_str


def decode_msg(msg):
    if reason := non_vehicle_frame(msg):
        print(f"[{_format_timestamp(msg.timestamp)}] CAN {reason} 0x{msg.arbitration_id:X} {msg.data.hex(' ')}")
        return
    decode_frame(msg.arbitration_id, msg.data, msg.timestamp)


def decode_frame(msg_id: int, data: bytes, timestamp: float) -> None:
    """Decode SocketCAN and SIL frames without requiring a physical bus."""
    ts = _format_timestamp(timestamp)

    if msg_id == CAN_ID_EMERGENCY_BREAK:
        if is_stop_request(msg_id, data):
            print(f"[{ts}] [CAN 0x001] *** EMERGENCY BREAK REQUEST ***")
        else:
            print(f"[{ts}] [CAN 0x001] WARNING: Malformed EMERGENCY BREAK packet (len={len(data)})")

    elif msg_id == CAN_ID_EFUSE_FAULT_ALERT:
        if is_stop_request(msg_id, data):
            flags = f"flags 0x{data[2]:02X}" if len(data) >= 3 else "flags unavailable"
            print(f"[{ts}] [CAN 0x005] *** POWER SLAB EFUSE FAULT ALERT ({flags}) ***")
        elif len(data) == 1:
            print(f"[{ts}] [CAN 0x005] Legacy Code 0x{data[0]:02X} (unverified signature)")
        else:
            print(f"[{ts}] [CAN 0x005] WARNING: Malformed EFUSE FAULT ALERT packet (len={len(data)})")

    elif msg_id == CAN_ID_TIME_SYNC_MASTER:
        if len(data) >= 16:
            master = TimeSyncMaster.unpack(data)
            print(f"[{ts}] [CAN 0x010] TimeSync Master -> MasterTime={master.master_time_us}us | Seq={master.sync_seq} | Flags=0x{master.flags:02X}")
        else:
            print(f"[{ts}] [CAN 0x010] WARNING: Malformed TimeSync Master packet (len={len(data)}, expected 16)")

    elif msg_id == CAN_ID_TIME_SYNC_REQ:
        if len(data) >= 16:
            req = TimeSyncReq.unpack(data)
            print(f"[{ts}] [CAN 0x011] TimeSync Req -> Target Node {req.target_node_id} | Seq={req.seq} | t1={req.t1_us}us")
        else:
            print(f"[{ts}] [CAN 0x011] WARNING: Malformed TimeSync Req packet (len={len(data)}, expected 16)")

    elif msg_id == CAN_ID_TIME_SYNC_RESP:
        if len(data) >= 32:
            reply = TimeSyncResp.unpack(data)
            print(f"[{ts}] [CAN 0x012] TimeSync Resp -> Node {reply.responder_node_id} | Seq={reply.seq} | t1={reply.t1_us}us | t2={reply.t2_us}us | t3={reply.t3_us}us")
        else:
            print(f"[{ts}] [CAN 0x012] WARNING: Malformed TimeSync Resp packet (len={len(data)}, expected 32)")

    elif msg_id == CAN_ID_THRUSTER_CMD:
        if len(data) == 16:
            try:
                throttles = ThrusterCommand.unpack(data).throttle
            except ValueError as exc:
                print(f"[{ts}] [CAN 0x100] WARNING: Invalid thruster command: {exc}")
                return
            thr_str = " ".join(f"T{i+1}:{value:+d}" for i, value in enumerate(throttles))
            print(f"[{ts}] [CAN 0x100] Requested throttle -> {thr_str}")
        else:
            print(f"[{ts}] [CAN 0x100] WARNING: Malformed Thruster CMD packet (len={len(data)}, expected 16)")

    elif msg_id == CAN_ID_SOLENOID_CMD:
        if len(data) == 2:
            if int.from_bytes(data, "little") & ~SOLENOID_MASK_MAX:
                print(f"[{ts}] [CAN 0x110] WARNING: Ignoring reserved solenoid bits")
            try:
                mask = SolenoidCommand.unpack(data).solenoid_mask
            except ValueError as exc:
                print(f"[{ts}] [CAN 0x110] WARNING: Invalid solenoid command: {exc}")
                return
            coils = ", ".join(solenoid_labels(mask))
            print(f"[{ts}] [CAN 0x110] Requested solenoid coils: {coils or 'None'}")
        else:
            print(f"[{ts}] [CAN 0x110] WARNING: Malformed Solenoid CMD packet (len={len(data)}, expected 2)")

    elif msg_id == CAN_ID_NAV_TELEMETRY:
        if len(data) in (33, 41, 48):
            nav = NavTelemetry.unpack(data)
            label = " (Legacy 33B)" if len(data) == 33 else f" [ts={nav.timestamp_us}us]"
            depth = f"{nav.depth_meters:.2f}m" if nav.depth_available else nav.depth_label.lower()
            imu = "IMU unavailable"
            if nav.imu_available:
                imu = (f"Gyro=({nav.gyro_x_rad_s:+.2f}, {nav.gyro_y_rad_s:+.2f}, {nav.gyro_z_rad_s:+.2f}) | "
                       f"Quat=({nav.q_w:.2f}, {nav.q_x:.2f}, {nav.q_y:.2f}, {nav.q_z:.2f})")
            print(f"[{ts}] [CAN 0x200] Nav{label}: Depth={depth} | {imu} | Cal={nav.imu_status}")
        else:
            print(f"[{ts}] [CAN 0x200] WARNING: Malformed Nav Telemetry packet (len={len(data)}, expected 48, 41 or 33)")

    elif msg_id == CAN_ID_ENV_TELEMETRY:
        if len(data) in (17, 20):
            env = EnvTelemetry.unpack(data)
            measurements = "BME280 unavailable"
            if env.measurement_available:
                measurements = (f"P={env.pressure_hpa:6.1f}hPa | Hum={env.humidity_pct:4.1f}% | "
                                f"Temp={env.temperature_c:4.1f}C")
            print(
                f"[{ts}] [CAN 0x210] Env: {measurements} | Leak=0x{env.leak_flags:02X} | "
                f"Rail={env.rail_voltage_mv/1000.0:4.2f}V "
                f"@ {env.rail_current_ma}mA | Vacuum={env.vacuum_label} | Status={env.enclosure_status}"
            )
        else:
            print(f"[{ts}] [CAN 0x210] WARNING: Malformed Env Telemetry packet (len={len(data)}, expected 20 or 17)")

    elif msg_id == CAN_ID_POWER_TELEMETRY:
        if len(data) == 20:
            power = PowerTelemetry.unpack(data)
            bricks = ", ".join(f"{current}mA" for current in power.v12_current_ma)
            warning = " | Node 3 fault, zero values may be missing readings" if power.faulted else ""
            print(
                f"[{ts}] [CAN 0x300] Power: Tether={power.tether_voltage_mv/1000.0:4.1f}V "
                f"@ {power.tether_current_ma/1000.0:4.1f}A | 5V Rail={power.v5_voltage_mv/1000.0:4.2f}V | "
                f"Bricks=[{bricks}] | MaxTemp={power.pcb_temp_c_tenths/10.0:.1f}C | Flags=0x{power.status_flags:04X}{warning}"
            )
        else:
            print(f"[{ts}] [CAN 0x300] WARNING: Malformed Power Telemetry packet (len={len(data)}, expected 20)")

    else:
        print(f"[{ts}] [CAN 0x{msg_id:03X}] {len(data)}B {data.hex(' ')}")


def main() -> int:
    try:
        import can
    except ImportError:
        print("Install python-can to listen on SocketCAN.", file=sys.stderr)
        return 1

    parser = argparse.ArgumentParser(description="Purdue ROV CAN FD Telemetry Sniffer")
    parser.add_argument("--interface", default="can0", help="CAN interface (default: can0 or vcan0)")
    args = parser.parse_args()

    print(f"Connecting to {args.interface} (CAN FD)...")
    try:
        bus = can.Bus(channel=args.interface, interface="socketcan", fd=True)
    except Exception as e:
        print(f"Error opening interface {args.interface}: {e}", file=sys.stderr)
        return 1

    print("Sniffer running. Press Ctrl+C to exit.\n")
    try:
        for msg in bus:
            decode_msg(msg)
    except KeyboardInterrupt:
        print("\nSniffer stopped.")
    finally:
        bus.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
