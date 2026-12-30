/**
 * @file rov_can_protocol.c
 * @brief CAN FD serialization and deserialization implementations.
 * @organization Purdue ROV
 */

#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include "rov_safety.h"
#include <string.h>

const uint16_t rov_control_filters[ROV_CONTROL_FILTER_COUNT][2] = {
    [ROV_SAFETY_FILTER_INDEX] = {ROV_CAN_ID_EMERGENCY_BREAK, ROV_CAN_ID_EFUSE_FAULT_ALERT},
    {ROV_CAN_ID_TIME_SYNC_MASTER, ROV_CAN_ID_TIME_SYNC_REQ},
    {ROV_CAN_ID_THRUSTER_CMD, ROV_CAN_ID_SOLENOID_CMD},
    {ROV_CAN_ID_BOOTLOADER_CMD, ROV_CAN_ID_BOOTLOADER_DATA},
};

rov_status_t rov_can_pack_time_sync_master(const rov_time_sync_master_t *sync, uint8_t *buffer, size_t max_len,
                                           size_t *packed_len) {
    if (!sync || !buffer || !packed_len)
        return ROV_ERR_INVALID_ARG;
    if (max_len < sizeof(rov_time_sync_master_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(buffer, sync, sizeof(rov_time_sync_master_t));
    *packed_len = sizeof(rov_time_sync_master_t);
    return ROV_OK;
}

rov_status_t rov_can_unpack_time_sync_master(const uint8_t *buffer, size_t len, rov_time_sync_master_t *sync) {
    if (!buffer || !sync)
        return ROV_ERR_INVALID_ARG;
    if (len < sizeof(rov_time_sync_master_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(sync, buffer, sizeof(rov_time_sync_master_t));
    return ROV_OK;
}

rov_status_t rov_can_pack_time_sync_req(const rov_time_sync_req_t *req, uint8_t *buffer, size_t max_len,
                                        size_t *packed_len) {
    if (!req || !buffer || !packed_len)
        return ROV_ERR_INVALID_ARG;
    if (max_len < sizeof(rov_time_sync_req_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(buffer, req, sizeof(rov_time_sync_req_t));
    *packed_len = sizeof(rov_time_sync_req_t);
    return ROV_OK;
}

rov_status_t rov_can_unpack_time_sync_req(const uint8_t *buffer, size_t len, rov_time_sync_req_t *req) {
    if (!buffer || !req)
        return ROV_ERR_INVALID_ARG;
    if (len < sizeof(rov_time_sync_req_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(req, buffer, sizeof(rov_time_sync_req_t));
    return ROV_OK;
}

rov_status_t rov_can_pack_time_sync_resp(const rov_time_sync_resp_t *resp, uint8_t *buffer, size_t max_len,
                                         size_t *packed_len) {
    if (!resp || !buffer || !packed_len)
        return ROV_ERR_INVALID_ARG;
    if (max_len < sizeof(rov_time_sync_resp_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(buffer, resp, sizeof(rov_time_sync_resp_t));
    *packed_len = sizeof(rov_time_sync_resp_t);
    return ROV_OK;
}

rov_status_t rov_can_unpack_time_sync_resp(const uint8_t *buffer, size_t len, rov_time_sync_resp_t *resp) {
    if (!buffer || !resp)
        return ROV_ERR_INVALID_ARG;
    if (len < sizeof(rov_time_sync_resp_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(resp, buffer, sizeof(rov_time_sync_resp_t));
    return ROV_OK;
}

static bool valid_throttles(const rov_thruster_cmd_t *cmd) {
    ROV_STATIC_ASSERT(sizeof(cmd->throttle) == ROV_NUM_THRUSTERS * sizeof(cmd->throttle[0]),
                      "Thruster count must match the CAN command");
    for (size_t i = 0; i < ROV_NUM_THRUSTERS; ++i) {
        if (cmd->throttle[i] < ROV_THROTTLE_MIN || cmd->throttle[i] > ROV_THROTTLE_MAX)
            return false;
    }
    return true;
}

rov_status_t rov_can_pack_thruster_cmd(const rov_thruster_cmd_t *cmd, uint8_t *buffer, size_t max_len,
                                       size_t *packed_len) {
    if (!packed_len)
        return ROV_ERR_INVALID_ARG;
    *packed_len = 0;
    if (!cmd || !buffer || max_len < sizeof(*cmd) || !valid_throttles(cmd))
        return ROV_ERR_INVALID_ARG;
    memcpy(buffer, cmd, sizeof(rov_thruster_cmd_t));
    *packed_len = sizeof(rov_thruster_cmd_t);
    return ROV_OK;
}

rov_status_t rov_can_unpack_thruster_cmd(const uint8_t *buffer, size_t len, rov_thruster_cmd_t *cmd) {
    if (!buffer || !cmd)
        return ROV_ERR_INVALID_ARG;
    if (len < sizeof(rov_thruster_cmd_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(cmd, buffer, sizeof(rov_thruster_cmd_t));

    if (!valid_throttles(cmd)) {
        memset(cmd, 0, sizeof(*cmd));
        return ROV_ERR_INVALID_ARG;
    }

    return ROV_OK;
}

rov_status_t rov_can_pack_solenoid_cmd(const rov_solenoid_cmd_t *cmd, uint8_t *buffer, size_t max_len,
                                       size_t *packed_len) {
    if (!packed_len)
        return ROV_ERR_INVALID_ARG;
    *packed_len = 0;
    if (!cmd || !buffer || max_len < sizeof(*cmd) || cmd->solenoid_mask > ROV_SOLENOID_MASK ||
        rov_solenoid_has_conflict(cmd->solenoid_mask))
        return ROV_ERR_INVALID_ARG;
    memcpy(buffer, cmd, sizeof(rov_solenoid_cmd_t));
    *packed_len = sizeof(rov_solenoid_cmd_t);
    return ROV_OK;
}

rov_status_t rov_can_unpack_solenoid_cmd(const uint8_t *buffer, size_t len, rov_solenoid_cmd_t *cmd) {
    if (!buffer || !cmd)
        return ROV_ERR_INVALID_ARG;
    if (len < sizeof(rov_solenoid_cmd_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(cmd, buffer, sizeof(rov_solenoid_cmd_t));
    cmd->solenoid_mask = (uint16_t)((uint32_t)cmd->solenoid_mask & ROV_SOLENOID_MASK);
    if (rov_solenoid_has_conflict(cmd->solenoid_mask)) {
        cmd->solenoid_mask = 0U;
        return ROV_ERR_INVALID_ARG;
    }
    return ROV_OK;
}

rov_status_t rov_can_pack_nav_telemetry(const rov_nav_telemetry_t *nav, uint8_t *buffer, size_t max_len,
                                        size_t *packed_len) {
    if (!nav || !buffer || !packed_len)
        return ROV_ERR_INVALID_ARG;
    if (max_len < sizeof(rov_nav_telemetry_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(buffer, nav, sizeof(rov_nav_telemetry_t));
    *packed_len = sizeof(rov_nav_telemetry_t);
    return ROV_OK;
}

rov_status_t rov_can_unpack_nav_telemetry(const uint8_t *buffer, size_t len, rov_nav_telemetry_t *nav) {
    if (!buffer || !nav)
        return ROV_ERR_INVALID_ARG;
    if (len < sizeof(rov_nav_telemetry_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(nav, buffer, sizeof(rov_nav_telemetry_t));
    return ROV_OK;
}

rov_status_t rov_can_pack_env_telemetry(const rov_env_telemetry_t *env, uint8_t *buffer, size_t max_len,
                                        size_t *packed_len) {
    if (!env || !buffer || !packed_len)
        return ROV_ERR_INVALID_ARG;
    if (max_len < sizeof(rov_env_telemetry_t))
        return ROV_ERR_INVALID_ARG;
    /* Keep the original pressure, leak and rail offsets. */
    memcpy(buffer, env, 12U);
    buffer[12] = env->leak_flags;
    buffer[13] = (uint8_t)env->rail_voltage_mv;
    buffer[14] = (uint8_t)(env->rail_voltage_mv >> 8U);
    buffer[15] = (uint8_t)env->rail_current_ma;
    buffer[16] = (uint8_t)(env->rail_current_ma >> 8U);
    buffer[17] = env->vacuum_state;
    memset(buffer + 18, 0, 2U);
    *packed_len = sizeof(rov_env_telemetry_t);
    return ROV_OK;
}

rov_status_t rov_can_unpack_env_telemetry(const uint8_t *buffer, size_t len, rov_env_telemetry_t *env) {
    if (!buffer || !env)
        return ROV_ERR_INVALID_ARG;
    if (len < sizeof(rov_env_telemetry_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(env, buffer, 12U);
    env->leak_flags = buffer[12];
    env->rail_voltage_mv = (uint16_t)((uint32_t)buffer[13] | ((uint32_t)buffer[14] << 8U));
    env->rail_current_ma = (uint16_t)((uint32_t)buffer[15] | ((uint32_t)buffer[16] << 8U));
    env->vacuum_state = buffer[17];
    memset(env->reserved, 0, sizeof(env->reserved));
    return ROV_OK;
}

rov_status_t rov_can_pack_power_telemetry(const rov_power_telemetry_t *power, uint8_t *buffer, size_t max_len,
                                          size_t *packed_len) {
    if (!power || !buffer || !packed_len)
        return ROV_ERR_INVALID_ARG;
    if (max_len < sizeof(rov_power_telemetry_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(buffer, power, sizeof(rov_power_telemetry_t));
    *packed_len = sizeof(rov_power_telemetry_t);
    return ROV_OK;
}

rov_status_t rov_can_unpack_power_telemetry(const uint8_t *buffer, size_t len, rov_power_telemetry_t *power) {
    if (!buffer || !power)
        return ROV_ERR_INVALID_ARG;
    if (len < sizeof(rov_power_telemetry_t))
        return ROV_ERR_INVALID_ARG;
    memcpy(power, buffer, sizeof(rov_power_telemetry_t));
    return ROV_OK;
}
