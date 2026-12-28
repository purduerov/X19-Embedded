/**
 * @brief G474 CAN FD bench telemetry. Build with NODE_ROLE=1, 2 or 3.
 * Use an isolated CAN FD bench with one sender per role.
 */
#include "app.h"
#include "bsp.h"
#include "can_interface.h"
#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include <stdio.h>

#if !defined(STM32G474xx) && !defined(ROV_UNIT_TEST)
#error "This CAN FD diagnostic requires the G474 bench target."
#endif
#ifndef NODE_ROLE
#define NODE_ROLE 2
#endif

#if NODE_ROLE == 1
#define ROLE_ID ROV_CAN_ID_ENV_TELEMETRY
#define RATE_HZ ROV_ENV_TELEMETRY_FREQ_HZ
#elif NODE_ROLE == 2
#define ROLE_ID ROV_CAN_ID_NAV_TELEMETRY
#define RATE_HZ ROV_NAV_TELEMETRY_FREQ_HZ
#elif NODE_ROLE == 3
#define ROLE_ID ROV_CAN_ID_POWER_TELEMETRY
#define RATE_HZ ROV_POWER_TELEMETRY_FREQ_HZ
#else
#error "NODE_ROLE must be 1, 2 or 3"
#endif

static bool send_sample(void) {
    uint8_t data[64];
    size_t length;
#if NODE_ROLE == 1
    rov_env_telemetry_t sample = {
        .pressure_hpa = 1013.25f,
        .humidity_pct = 35.0f,
        .temperature_c = 24.5f,
        .rail_voltage_mv = 5200,
        .rail_current_ma = 480,
    };
    rov_status_t status = rov_can_pack_env_telemetry(&sample, data, sizeof(data), &length);
#elif NODE_ROLE == 2
    rov_nav_telemetry_t sample = {
        .timestamp_us = time_get_us(),
        .q_w = 1.0f,
        .gyro_x_rad_s = 0.01f,
        .gyro_y_rad_s = -0.02f,
        .depth_meters = 1.25f,
        .imu_status = 1U,
        .depth_status = ROV_DEPTH_VALID,
    };
    rov_status_t status = rov_can_pack_nav_telemetry(&sample, data, sizeof(data), &length);
#else
    rov_power_telemetry_t sample = {
        .tether_voltage_mv = 48200,
        .tether_current_ma = 12500,
        .v5_voltage_mv = 5200,
        .v5_current_ma = 480,
        .v12_current_ma = {100, 200, 300, 400},
        .pcb_temp_c = 250,
    };
    rov_status_t status = rov_can_pack_power_telemetry(&sample, data, sizeof(data), &length);
#endif
    return status == ROV_OK && can_send(ROLE_ID, data, (uint8_t)length);
}

void app_main(void) {
    bsp_init();
    printf("CAN FD bench | Node %d | TX 0x%03X at %d Hz\r\n", NODE_ROLE, ROLE_ID, RATE_HZ);
    if (!can_init(CAN_RX_ALL_STANDARD)) {
        printf("CAN init failed\r\n");
        return;
    }

    can_recovery_t recovery = {0};
    uint32_t last_tx = 0, last_report = 0;
    unsigned sent = 0, received = 0, stops = 0;
    for (;;) {
        bsp_watchdog_kick();
        uint32_t now = time_get_ms();
        can_service_bus_off(&recovery, now);
        if (!recovery.offline && now - last_tx >= 1000U / RATE_HZ) {
            last_tx = now;
            if (send_sample())
                ++sent;
        }

        uint32_t id;
        uint8_t data[64], length;
        if (can_receive(&id, data, &length)) {
            ++received;
            if (id == ROV_CAN_ID_EMERGENCY_BREAK && length >= 2U && data[0] == 0xAA && data[1] == 0x55) {
                ++stops;
                printf("Emergency break received\r\n");
            } else if (id == ROV_CAN_ID_THRUSTER_CMD) {
                rov_thruster_cmd_t cmd;
                if (rov_can_unpack_thruster_cmd(data, length, &cmd) == ROV_OK)
                    printf("Throttle CH0=%d CH1=%d\r\n", cmd.throttle[0], cmd.throttle[1]);
            }
        }

        if (now - last_report >= 1000U) {
            last_report = now;
            led_toggle();
            printf("TX=%u RX=%u stops=%u offline=%d\r\n", sent, received, stops, recovery.offline);
            can_diagnostics_t diag;
            if (can_get_diagnostics(&diag))
                printf("TEC=%u REC=%u LEC=%u DLEC=%u FIFO free=%u passive=%d\r\n", diag.tx_error_count,
                       diag.rx_error_count, diag.last_error_code, diag.data_last_error_code, diag.tx_fifo_free_level,
                       diag.error_passive);
        }
    }
}
