/**
 * @file power_service.c
 * @brief Implementation of power conversion and monitoring domain service.
 * @author Purdue ROV Embedded Team
 */

#include "power_service.h"
#include "bsp.h"
#include "ina237.h"
#include "rov_parameters.h"
#include "tmp1075.h"
#include <math.h>
#include <string.h>

/*
 * Node 1 Pi Shield 5V rail monitor. The service owns the device config so the
 * application never names a driver, an address, or a bus. Per-board rail
 * configuration is deferred to the node 3 power sub-project.
 */
#define POWER_RAIL_INA237_ADDR (0x40u)
#define POWER_RAIL_SHUNT_OHMS  (0.001f)

static ina237_dev_t g_rail_dev;
static bool g_init_attempted;
static uint32_t g_last_init_ms;
static rov_status_t g_init_status;

rov_status_t power_service_init(void) {
    memset(&g_rail_dev, 0, sizeof(g_rail_dev));

    rov_status_t status = ina237_init(&g_rail_dev, bsp_i2c_bus(), POWER_RAIL_INA237_ADDR, POWER_RAIL_SHUNT_OHMS);
    g_init_attempted = true;
    g_last_init_ms = time_get_ms();
    g_init_status = status;
    return status;
}

rov_status_t power_read_rail(float *bus_voltage_v, float *current_a) {
    if (g_init_attempted && g_init_status != ROV_OK &&
        (uint32_t)(time_get_ms() - g_last_init_ms) < ROV_SENSOR_INIT_RETRY_MS) {
        return g_init_status;
    }
    if (!g_init_attempted || g_init_status != ROV_OK) {
        rov_status_t init_status = power_service_init();
        if (init_status != ROV_OK) {
            return init_status;
        }
    }

    rov_status_t status = ina237_read_power(&g_rail_dev);
    if (status == ROV_OK) {
        if (bus_voltage_v != NULL) {
            *bus_voltage_v = g_rail_dev.bus_voltage_v;
        }
        if (current_a != NULL) {
            *current_a = g_rail_dev.shunt_current_a;
        }
    }

    return status;
}

void power_bricks_disable_all(void) {
    bsp_power_brick_disable_all();
}

/* U4 on the Power Slab has A0 grounded. The sequencer and telemetry
 * share one register read per power telemetry interval. */
#define SLAB_TMP1075_ADDR     0x48U
#define TEMPERATURE_SAMPLE_MS (1000U / ROV_POWER_TELEMETRY_FREQ_HZ)
static tmp1075_dev_t g_temperature;
static uint32_t g_temperature_time_ms;
static float g_temperature_c = NAN;

void power_slab_temperature_init(void) {
    g_temperature_time_ms = time_get_ms() - TEMPERATURE_SAMPLE_MS;
    g_temperature_c = NAN;
    if (tmp1075_init(&g_temperature, bsp_i2c_bus(), SLAB_TMP1075_ADDR) != ROV_OK)
        g_temperature.bus = NULL;
}

float power_get_pcb_temperature_c(void) {
    uint32_t now = time_get_ms();
    if (now - g_temperature_time_ms >= TEMPERATURE_SAMPLE_MS) {
        g_temperature_time_ms = now;
        g_temperature_c = tmp1075_read_temperature(&g_temperature) == ROV_OK ? g_temperature.temperature_c : NAN;
    }
    return g_temperature_c;
}

bool power_lm74700_is_ok(void) {
    return bsp_lm74700_status_ok();
}

uint32_t power_get_logic_voltage_mv(void) {
    return bsp_get_logic_voltage_mv();
}
