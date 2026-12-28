/**
 * @file app.c
 * @brief Node 1 (Pi Shield) Application Layer Logic.
 *
 * Handles BME280 sealed enclosure vacuum/humidity leak testing, INA226 5V monitor,
 * GPIO floor leak traces, 9-clock I2C recovery, 10 Hz Leak Telemetry CAN stream,
 * and immediate broadcast of Emergency Break (0x001) upon leak detection.
 * Pure application logic with zero vendor ST HAL calls.
 * @organization Purdue ROV
 */

#include "app.h"
#include "bsp.h"
#include "can_interface.h"
#include "env_service.h"
#include "power_service.h"
#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include "rov_safety.h"
#include "safety_service.h"
#include <math.h>
#include <stdatomic.h>
#include <stdio.h>

static rov_env_telemetry_t g_env_telemetry;

static uint32_t g_last_telemetry_time = 0;
static float g_baseline_pressure_hpa = 0.0f;
static bool g_bme280_valid = false;
static bool g_can_ready = false;
static can_recovery_t g_can_recovery;

/*
 * Once an emergency has been transmitted, latch the state so that the
 * 10 Hz backup polling path does not continuously flood CAN ID 0x001.
 */
static bool g_emergency_latched = false;
/* Sticky EXTI snapshot. Only the main loop owns CAN and retry state. */
static atomic_uchar g_irq_leak_bits;
static uint8_t g_pending_leak_bits;

/*
 * Convert a non-negative engineering value to an unsigned 16-bit field,
 * rounding to nearest and saturating instead of wrapping. NaN and negatives
 * map to 0.
 */
static uint16_t node1_saturate_u16(float value) {
    if (!(value > 0.0f)) {
        return 0u;
    }

    if (value >= 65535.0f) {
        return 65535u;
    }

    return (uint16_t)(value + 0.5f);
}

/**
 * @brief Read both physical floor leak probes and construct the protocol
 *        leak bitmask.
 *
 * Bit 1 (0x02): floor leak probe 0
 * Bit 2 (0x04): floor leak probe 1
 *
 * leak_probe_is_wet() returns true when water is detected, so the
 * application layer does not need to know the electrical polarity of
 * the physical GPIO.
 *
 * @return Floor leak bitmask.
 */
static uint8_t node1_get_floor_leak_bits(void) {
    uint8_t leak_bits = 0;

    if (leak_probe_is_wet(0)) {
        leak_bits |= 0x02;
    }

    if (leak_probe_is_wet(1)) {
        leak_bits |= 0x04;
    }

    return leak_bits;
}

/**
 * @brief Execute the Node 1 emergency leak response.
 *
 * The local hardware emergency brake is tripped first so that the local
 * safety action does not depend on CAN bus availability.
 *
 * The Emergency Break frame must use CAN ID 0x001 and contain the
 * authorization signature 0xAA, 0x55 expected by the Control Board.
 *
 * @param leak_bits Leak source bitmask.
 */
static void node1_trigger_emergency(uint8_t leak_bits) {
    if (!g_pending_leak_bits) {
        safety_emergency_trip();
    }
    g_pending_leak_bits |= leak_bits;
    uint8_t alert_payload[8] = {0xAA, 0x55, g_pending_leak_bits};
    /* Keep the cause after a transient TX failure, even if the probe dries. */
    g_emergency_latched =
        !g_can_recovery.offline && can_send_emergency(ROV_CAN_ID_EMERGENCY_BREAK, alert_payload, sizeof(alert_payload));
}

/**
 * @brief Immediate physical floor-leak interrupt entry point.
 *
 * The STM32 BSP/EXTI layer calls this function when PA4 or PA5 generates
 * the configured leak-detection edge.
 *
 * No debounce delay is intentionally used here. A detected water event
 * must immediately trigger the emergency path.
 */
void node1_leak_irq_handler(void) {
    bsp_emergency_brake_trip();
    uint8_t bits = node1_get_floor_leak_bits();
    atomic_fetch_or(&g_irq_leak_bits, bits ? bits : 0x01U);
}

uint8_t node1_i2c_scan(void) {
    uint8_t count = 0;
    printf("\r\n========================================\r\n");
    printf("   Node 1 Pi Shield I2C Bus Scanner\r\n");
    printf("========================================\r\n");
    printf("     0  1  2  3  4  5  6  7  8  9  A  B  C  D  E  F\r\n");

    for (uint8_t row = 0; row < 128; row += 16) {
        printf("%02X: ", row);
        for (uint8_t col = 0; col < 16; col++) {
            uint8_t addr = row + col;
            if (addr < 0x08 || addr > 0x77) {
                printf("   ");
            } else if (env_probe_i2c(addr)) {
                printf("%02X ", addr);
                count++;
            } else {
                printf("-- ");
            }
        }
        printf("\r\n");
    }

    printf("----------------------------------------\r\n");
    printf("Scan complete: found %u device(s).\r\n", count);

    for (uint8_t addr = 0x08; addr <= 0x77; addr++) {
        if (env_probe_i2c(addr)) {
            const char *desc = "Unknown device";
            if (addr == 0x76 || addr == 0x77) {
                desc = "Bosch BME280 (Pressure / Humidity / Temp)";
            } else if (addr >= 0x40 && addr <= 0x47) {
                desc = "TI INA237 / INA226 (Current / Voltage / Power Monitor)";
            } else if (addr >= 0x48 && addr <= 0x4F) {
                desc = "TI TMP1075 / BNO086 (Temperature / IMU Sensor)";
            }
            printf("  -> [0x%02X] %s\r\n", addr, desc);
        }
    }
    printf("========================================\r\n\r\n");
    return count;
}

void node1_app_init(void) {
    g_pending_leak_bits = 0U;
    bsp_init();
    safety_service_init();

#if defined(X19_DIAGNOSTIC_I2C_SCAN) && (X19_DIAGNOSTIC_I2C_SCAN != 0)
    /* Run I2C bus scan at startup to verify all sensors are reachable */
    node1_i2c_scan();
    bsp_watchdog_kick();
#endif

    g_emergency_latched = false;
    g_can_recovery = (can_recovery_t){0};
    g_can_ready = can_init(CAN_RX_ALL_STANDARD);
    if (!g_can_ready) {
        /* A node without a verified CAN transport must not report healthy. */
        safety_emergency_trip();
        g_emergency_latched = true;
    }

    env_service_init();
    power_service_init();
    g_bme280_valid = false;

    g_last_telemetry_time = 0;
    g_baseline_pressure_hpa = 0.0f;

    g_env_telemetry.pressure_hpa = 1013.25f;
    g_env_telemetry.humidity_pct = 30.0f;
    g_env_telemetry.temperature_c = 25.0f;
    g_env_telemetry.leak_flags = 0;
    g_env_telemetry.rail_voltage_mv = 0;
    g_env_telemetry.rail_current_ma = 0;
}

void node1_app_step(void) {
    bsp_watchdog_kick();
    uint32_t current_time = time_get_ms();

    if (!g_can_ready) {
        safety_emergency_trip();
        return;
    }

    can_service_bus_off(&g_can_recovery, current_time);

    uint8_t irq_bits = atomic_exchange(&g_irq_leak_bits, 0U);
    if (!g_emergency_latched && (irq_bits || g_pending_leak_bits)) {
        node1_trigger_emergency(irq_bits);
    }

    /* Sample sensors and evaluate leak state at 10 Hz */
    if (current_time - g_last_telemetry_time >= (1000 / ROV_ENV_TELEMETRY_FREQ_HZ)) {
        float temp_c = 0.0f;
        float press_hpa = 0.0f;
        float hum_pct = 0.0f;
        float rail_v = 0.0f;
        float rail_i = 0.0f;

        g_last_telemetry_time = current_time;

        g_bme280_valid = (env_read_all(&temp_c, &press_hpa, &hum_pct) == ROV_OK) && isfinite(press_hpa) &&
                         isfinite(hum_pct) && isfinite(temp_c);
        bool rail_valid = (power_read_rail(&rail_v, &rail_i) == ROV_OK) && isfinite(rail_v) && isfinite(rail_i);

        /* Track the lowest valid pressure so a vacuum applied after startup is detectable. */
        if (g_bme280_valid && press_hpa > 0.0f &&
            (g_baseline_pressure_hpa <= 0.0f || press_hpa < g_baseline_pressure_hpa)) {
            g_baseline_pressure_hpa = press_hpa;
        }

        uint8_t leak_bits = 0;

        /*
         * Check BME280 humidity threshold (> 80%).
         *
         * Environmental leak detection uses bit 0.
         */
        if (g_bme280_valid && hum_pct >= ROV_LEAK_HUMIDITY_MAX_PCT) {
            leak_bits |= 0x01;
        }

        /*
         * Check vacuum decay.
         *
         * If the enclosure was pulled to vacuum and pressure rises by
         * more than the configured threshold, report an environmental
         * leak using bit 0.
         */
        if (g_bme280_valid && g_baseline_pressure_hpa > 0.0f &&
            (press_hpa - g_baseline_pressure_hpa) >= ROV_LEAK_PRESSURE_DROP_THRESHOLD_HPA) {
            leak_bits |= 0x01;
        }

        /*
         * Redundant polling backup for physical floor leak probes.
         *
         * The EXTI interrupt is the primary fast path. This 10 Hz read
         * ensures a physical leak is still detected if an interrupt is
         * missed or disabled.
         */
        leak_bits |= node1_get_floor_leak_bits();

        g_env_telemetry.pressure_hpa = g_bme280_valid ? press_hpa : 0.0f;

        g_env_telemetry.humidity_pct = g_bme280_valid ? hum_pct : 0.0f;

        g_env_telemetry.temperature_c = g_bme280_valid ? temp_c : 0.0f;

        g_env_telemetry.leak_flags = leak_bits;

        g_env_telemetry.rail_voltage_mv = rail_valid ? node1_saturate_u16(rail_v * 1000.0f) : 0u;

        g_env_telemetry.rail_current_ma = rail_valid ? node1_saturate_u16(rail_i * 1000.0f) : 0u;

        /*
         * Trigger the emergency response for any detected leak.
         *
         * g_emergency_latched prevents the 10 Hz loop from repeatedly
         * flooding CAN ID 0x001 after the initial emergency frame.
         */
        if (leak_bits != 0u && !g_emergency_latched && !g_pending_leak_bits) {
            node1_trigger_emergency(leak_bits);
        }

        /*
         * Stream 0x210 Environment & Leak Telemetry over CAN FD.
         */
        uint8_t tx_buf[64];
        size_t packed_len = 0;

        if (!g_can_recovery.offline &&
            rov_can_pack_env_telemetry(&g_env_telemetry, tx_buf, sizeof(tx_buf), &packed_len) == ROV_OK) {

            can_send(ROV_CAN_ID_ENV_TELEMETRY, tx_buf, (uint8_t)packed_len);
        }

        led_toggle();
    }
}

#ifndef ROV_UNIT_TEST
__attribute__((weak)) void app_main(void) {
    node1_app_init();

    while (1) {
        node1_app_step();
    }
}
#endif
