/**
 * @file rov_can_protocol.h
 * @brief CAN FD Message Arbitration IDs, Frame Serialization, and Deserialization.
 * @organization Purdue ROV
 */

#ifndef ROV_CAN_PROTOCOL_H
#define ROV_CAN_PROTOCOL_H

#include "rov_types.h"
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ========================================================================== */
/* CAN ARBITRATION ID ALLOCATION (11-bit Standard IDs)                        */
/* ========================================================================== */
#define ROV_CAN_ID_EMERGENCY_BREAK   (0x001) /**< Priority 0: Leak/E-Stop Cutoff */
#define ROV_CAN_ID_EFUSE_FAULT_ALERT (0x005) /**< Priority 0: Power Slab Fault */
#define ROV_CAN_ID_TIME_SYNC_MASTER  (0x010) /**< Priority 0: 10 Hz Master Time Broadcast */
#define ROV_CAN_ID_TIME_SYNC_REQ     (0x011) /**< Priority 0: Delay / Latency Request */
#define ROV_CAN_ID_TIME_SYNC_RESP    (0x012) /**< Priority 0: Delay / Latency Response */
#define ROV_CAN_ID_THRUSTER_CMD      (0x100) /**< Priority 1: 8 signed throttle values, zero stops */
#define ROV_CAN_ID_SOLENOID_CMD      (0x110) /**< Priority 1: Pneumatic Solenoids */
#define ROV_CAN_ID_NAV_TELEMETRY     (0x200) /**< Priority 2: 100 Hz Nav (IMU+Depth) */
#define ROV_CAN_ID_ENV_TELEMETRY     (0x210) /**< Priority 2: 10 Hz Leak & Temp */
#define ROV_CAN_ID_POWER_TELEMETRY   (0x300) /**< Priority 3: 20 Hz Power Slab */
#define ROV_CAN_ID_USB_HUB_TELEMETRY (0x310) /**< Priority 3: 5 Hz USB Hub */
#define ROV_CAN_ID_BOOTLOADER_CMD    (0x700) /**< Priority 7: Bootloader Control */
#define ROV_CAN_ID_BOOTLOADER_DATA   (0x701) /**< Priority 7: Bootloader Data Chunk */

/* Two exact standard IDs per FDCAN dual filter. Both Node 2 targets
 * and the simulated controller use this list before queueing a frame. */
#define ROV_SAFETY_FILTER_INDEX  0U
#define ROV_CONTROL_FILTER_COUNT 4U
extern const uint16_t rov_control_filters[ROV_CONTROL_FILTER_COUNT][2];

/* ========================================================================== */
/* SERIALIZATION & DESERIALIZATION API                                       */
/* ========================================================================== */

rov_status_t rov_can_pack_time_sync_master(const rov_time_sync_master_t *sync, uint8_t *buffer, size_t max_len,
                                           size_t *packed_len);
rov_status_t rov_can_unpack_time_sync_master(const uint8_t *buffer, size_t len, rov_time_sync_master_t *sync);

rov_status_t rov_can_pack_time_sync_req(const rov_time_sync_req_t *req, uint8_t *buffer, size_t max_len,
                                        size_t *packed_len);
rov_status_t rov_can_unpack_time_sync_req(const uint8_t *buffer, size_t len, rov_time_sync_req_t *req);

rov_status_t rov_can_pack_time_sync_resp(const rov_time_sync_resp_t *resp, uint8_t *buffer, size_t max_len,
                                         size_t *packed_len);
rov_status_t rov_can_unpack_time_sync_resp(const uint8_t *buffer, size_t len, rov_time_sync_resp_t *resp);

/* Both command packers validate the entire command before writing. On
 * failure they leave the buffer untouched and zero a supplied packed_len.
 * Thruster values are signed throttle units, with zero for stop.
 * Pass the actual received length to the command decoders. They require
 * exactly 16 bytes for thrust and 2 for valves and clear the result on error. */
rov_status_t rov_can_pack_thruster_cmd(const rov_thruster_cmd_t *cmd, uint8_t *buffer, size_t max_len,
                                       size_t *packed_len);
rov_status_t rov_can_unpack_thruster_cmd(const uint8_t *buffer, size_t len, rov_thruster_cmd_t *cmd);

/* Transmit only the ten defined bits. Legacy receivers ignore reserved
 * bits. Both directions reject two active coils on the same valve. */
rov_status_t rov_can_pack_solenoid_cmd(const rov_solenoid_cmd_t *cmd, uint8_t *buffer, size_t max_len,
                                       size_t *packed_len);
rov_status_t rov_can_unpack_solenoid_cmd(const uint8_t *buffer, size_t len, rov_solenoid_cmd_t *cmd);

rov_status_t rov_can_pack_nav_telemetry(const rov_nav_telemetry_t *nav, uint8_t *buffer, size_t max_len,
                                        size_t *packed_len);
rov_status_t rov_can_unpack_nav_telemetry(const uint8_t *buffer, size_t len, rov_nav_telemetry_t *nav);

rov_status_t rov_can_pack_env_telemetry(const rov_env_telemetry_t *env, uint8_t *buffer, size_t max_len,
                                        size_t *packed_len);
rov_status_t rov_can_unpack_env_telemetry(const uint8_t *buffer, size_t len, rov_env_telemetry_t *env);

rov_status_t rov_can_pack_power_telemetry(const rov_power_telemetry_t *power, uint8_t *buffer, size_t max_len,
                                          size_t *packed_len);
rov_status_t rov_can_unpack_power_telemetry(const uint8_t *buffer, size_t len, rov_power_telemetry_t *power);

#ifdef __cplusplus
}
#endif

#endif /* ROV_CAN_PROTOCOL_H */
