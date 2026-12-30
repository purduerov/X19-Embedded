/**
 * @file mock_bsp.c
 * @brief Mock Board Support Package (BSP) Implementation.
 * @organization Purdue ROV
 */

#include "mock_bsp.h"
#include "../harness/sil_clock.h"
#include "actuator_service.h"
#include "mock_can.h"
#include "mock_physics.h"
#include "mock_sensors.h"
#include "mock_tmp1075.h"
#include "rov_parameters.h"
#include "rov_safety.h"
#include "safety_service.h"
#include <math.h>
#include <string.h>

#define MOCK_I2C_NUM_ADDRS 128
#define MOCK_I2C_NUM_REGS  256

static uint8_t g_mock_i2c_regs[MOCK_I2C_NUM_ADDRS][MOCK_I2C_NUM_REGS];
static uint16_t g_mock_i2c_words[MOCK_I2C_NUM_ADDRS][MOCK_I2C_NUM_REGS];
static bool g_mock_i2c_word_addressed[MOCK_I2C_NUM_ADDRS];
static uint8_t g_mock_i2c_ptr[MOCK_I2C_NUM_ADDRS];
static rov_status_t g_mock_i2c_fault = ROV_OK;
static uint8_t g_pmbus_fault_address, g_pmbus_reads_to_drop;
static void (*g_pmbus_read_event)(void);
static bool g_mock_i2c_present[MOCK_I2C_NUM_ADDRS];
static bool g_mock_led_state = false;
static uint32_t g_mock_led_toggle_count = 0;
static uint16_t g_mock_pwm_us[ROV_NUM_THRUSTERS];
static uint16_t g_mock_dshot_frames[ROV_NUM_THRUSTERS];
static bool g_mock_dshot_init_ok = true;
static uint16_t g_mock_solenoid_mask = 0;
static uint16_t g_mock_solenoid_history;
static bool g_mock_leak_probes[2] = {false, false};
static bool g_mock_emergency_brake_tripped = false;
static bool g_mock_brake_stuck;
static bool g_auto_advance_delay = true;
static bool g_mock_brick_enabled[ROV_NUM_12V_BRICKS];
static uint32_t g_mock_brick_enable_count;
static uint32_t g_mock_logic_voltage_mv = 5200;
static float g_mock_logic_current_a = 2.0f;
static uint8_t g_brick_addresses[ROV_NUM_12V_BRICKS];
static bool g_mock_lm74700_ok = true;

void mock_bsp_reset(void) {
    safety_service_init();
    actuator_service_init();
    sil_clock_reset();
    g_mock_led_state = false;
    g_mock_led_toggle_count = 0;

    memset(g_mock_i2c_regs, 0, sizeof(g_mock_i2c_regs));
    memset(g_mock_i2c_words, 0, sizeof(g_mock_i2c_words));
    memset(g_mock_i2c_word_addressed, 0, sizeof(g_mock_i2c_word_addressed));
    memset(g_mock_i2c_ptr, 0, sizeof(g_mock_i2c_ptr));
    memset(g_mock_i2c_present, 0, sizeof(g_mock_i2c_present));
    g_mock_i2c_fault = ROV_OK;
    g_pmbus_reads_to_drop = 0U;
    g_pmbus_read_event = NULL;

    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        g_mock_pwm_us[i] = ROV_PWM_STOP_US;
        g_mock_dshot_frames[i] = 0U;
    }
    g_mock_solenoid_mask = 0;
    g_mock_solenoid_history = 0;
    g_mock_leak_probes[0] = false;
    g_mock_leak_probes[1] = false;
    g_mock_emergency_brake_tripped = false;
    g_mock_brake_stuck = false;
    g_mock_dshot_init_ok = true;
    g_auto_advance_delay = true;
    g_mock_brick_enable_count = 0U;
    memset(g_mock_brick_enabled, 0, sizeof(g_mock_brick_enabled));
    g_mock_logic_voltage_mv = 5200;
    g_mock_logic_current_a = 2.0f;
    /* Synthetic addresses only. The physical board requires a verified map. */
    for (uint8_t i = 0; i < ROV_NUM_12V_BRICKS; i++)
        g_brick_addresses[i] = (uint8_t)(0x40U + i);
    g_mock_lm74700_ok = true;
    mock_bsp_set_pcb_temperature_c(25.0f);
    mock_physics_reset();
}

void mock_bsp_set_time_ms(uint32_t ms) {
    sil_clock_reset();
    sil_clock_advance_us((uint64_t)ms * 1000ULL);
}

void mock_bsp_advance_time_ms(uint32_t delta_ms) {
    sil_clock_advance_us((uint64_t)delta_ms * 1000ULL);
    if (mock_physics_is_enabled() && delta_ms > 0) {
        mock_physics_step((float)delta_ms / 1000.0f);
    }
}

void mock_bsp_set_time_us(uint64_t us) {
    sil_clock_reset();
    sil_clock_advance_us(us);
}

void mock_bsp_advance_time_us(uint64_t delta_us) {
    sil_clock_advance_us(delta_us);
    if (mock_physics_is_enabled() && delta_us > 0) {
        mock_physics_step((float)delta_us / 1000000.0f);
    }
}

bool mock_bsp_get_led_state(void) {
    return g_mock_led_state;
}

uint32_t mock_bsp_get_led_toggle_count(void) {
    return g_mock_led_toggle_count;
}

uint16_t mock_bsp_get_pwm_us(uint8_t channel) {
    if (channel < ROV_NUM_THRUSTERS) {
        return g_mock_pwm_us[channel];
    }
    return ROV_PWM_STOP_US;
}

uint16_t mock_bsp_get_dshot_frame(uint8_t channel) {
    if (channel < ROV_NUM_THRUSTERS) {
        return g_mock_dshot_frames[channel];
    }
    return 0U;
}

void mock_bsp_set_dshot_init_ok(bool ok) {
    g_mock_dshot_init_ok = ok;
}

uint16_t mock_bsp_get_solenoid_mask(void) {
    return g_mock_solenoid_mask;
}

uint16_t mock_bsp_get_solenoid_history(void) {
    return g_mock_solenoid_history;
}

void mock_bsp_set_leak_probe(uint8_t probe_idx, bool wet) {
    if (probe_idx < 2) {
        g_mock_leak_probes[probe_idx] = wet;
    }
}

void mock_bsp_set_auto_advance_delay(bool enable) {
    g_auto_advance_delay = enable;
}

void mock_bsp_i2c_set_reg(uint8_t addr, uint8_t reg, uint8_t value) {
    if (addr < MOCK_I2C_NUM_ADDRS) {
        g_mock_i2c_present[addr] = true;
        g_mock_i2c_regs[addr][reg] = value;
    }
}

void mock_bsp_i2c_set_regs(uint8_t addr, uint8_t start_reg, const uint8_t *data, uint16_t len) {
    if (addr >= MOCK_I2C_NUM_ADDRS || data == NULL) {
        return;
    }

    for (uint16_t i = 0; i < len; i++) {
        uint16_t reg = (uint16_t)start_reg + i;

        if (reg >= MOCK_I2C_NUM_REGS) {
            break;
        }

        mock_bsp_i2c_set_reg(addr, (uint8_t)reg, data[i]);
    }
}

uint8_t mock_bsp_i2c_get_reg(uint8_t addr, uint8_t reg) {
    if (addr >= MOCK_I2C_NUM_ADDRS) {
        return 0;
    }

    return g_mock_i2c_regs[addr][reg];
}

void mock_bsp_i2c_set_word(uint8_t addr, uint8_t reg, uint16_t value) {
    if (addr < MOCK_I2C_NUM_ADDRS) {
        g_mock_i2c_present[addr] = true;
        g_mock_i2c_word_addressed[addr] = true;
        g_mock_i2c_words[addr][reg] = value;
    }
}

uint16_t mock_bsp_i2c_get_word(uint8_t addr, uint8_t reg) {
    if (addr < MOCK_I2C_NUM_ADDRS) {
        return g_mock_i2c_words[addr][reg];
    }

    return 0u;
}

void mock_bsp_i2c_set_fault(rov_status_t status) {
    g_mock_i2c_fault = status;
}

void mock_bsp_i2c_set_present(uint8_t addr, bool present) {
    if (addr < MOCK_I2C_NUM_ADDRS) {
        g_mock_i2c_present[addr] = present;
    }
}

/* ========================================================================== */
/* BSP Public Interface Implementations                                      */
/* ========================================================================== */

void bsp_init(void) {
    /* Initialize to safe neutral state */
    safety_service_init();
    actuator_service_init();
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        g_mock_pwm_us[i] = ROV_PWM_STOP_US;
        g_mock_dshot_frames[i] = 0U;
    }
    g_mock_solenoid_mask = 0;
    g_mock_emergency_brake_tripped = false;
}

uint32_t time_get_ms(void) {
    return (uint32_t)(sil_clock_now_us() / 1000ULL);
}

uint64_t time_get_us(void) {
    return sil_clock_now_us();
}

void delay_ms(uint32_t ms) {
    if (g_auto_advance_delay) {
        sil_clock_advance_us((uint64_t)ms * 1000ULL);
    }
}

void led_toggle(void) {
    g_mock_led_state = !g_mock_led_state;
    g_mock_led_toggle_count++;
}

void led_set(bool state) {
    g_mock_led_state = state;
}

void bsp_pwm_set_us(uint8_t channel, uint16_t pulse_us) {
    if (channel < ROV_NUM_THRUSTERS) {
        if (g_mock_emergency_brake_tripped) {
            g_mock_pwm_us[channel] = ROV_PWM_STOP_US;
        } else {
            if (pulse_us < ROV_PWM_MIN_US) {
                pulse_us = ROV_PWM_MIN_US;
            } else if (pulse_us > ROV_PWM_MAX_US) {
                pulse_us = ROV_PWM_MAX_US;
            }
            g_mock_pwm_us[channel] = pulse_us;
        }
    }
}

bool bsp_dshot_init(void) {
    return g_mock_dshot_init_ok;
}

bool bsp_dshot_service(void) {
    return g_mock_dshot_init_ok;
}

void bsp_dshot_set_frame(uint8_t channel, uint16_t frame_16) {
    if (channel < ROV_NUM_THRUSTERS) {
        if (g_mock_emergency_brake_tripped) {
            g_mock_dshot_frames[channel] = 0U;
            g_mock_pwm_us[channel] = ROV_PWM_STOP_US;
        } else {
            g_mock_dshot_frames[channel] = frame_16;
            uint16_t val = (uint16_t)((frame_16 >> 5U) & 0x07FFU);
            if (val == 0U) {
                g_mock_pwm_us[channel] = ROV_PWM_STOP_US;
            } else if (val >= 48U && val <= 1047U) {
                g_mock_pwm_us[channel] = (uint16_t)(ROV_PWM_STOP_US + ((val - 47U) / 2U));
            } else if (val >= 1048U && val <= 2047U) {
                g_mock_pwm_us[channel] = (uint16_t)(ROV_PWM_STOP_US - ((val - 1047U) / 2U));
            }
        }
    }
}

uint16_t bsp_pwm_get_us(uint8_t channel) {
    if (channel < ROV_NUM_THRUSTERS) {
        return g_mock_pwm_us[channel];
    }
    return ROV_PWM_STOP_US;
}

void bsp_solenoid_set(uint16_t mask) {
    g_mock_solenoid_mask = rov_solenoid_has_conflict(mask) ? 0U : mask & ROV_SOLENOID_MASK;
    g_mock_solenoid_history |= g_mock_solenoid_mask;
}

uint16_t bsp_solenoid_get(void) {
    return g_mock_solenoid_mask;
}

bool bsp_leak_probe_read(uint8_t probe_idx) {
    if (probe_idx < 2) {
        return g_mock_leak_probes[probe_idx];
    }
    return false;
}

void bsp_emergency_brake_trip(void) {
    g_mock_emergency_brake_tripped = true;
    g_mock_solenoid_mask = 0;
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        g_mock_pwm_us[i] = ROV_PWM_STOP_US;
        g_mock_dshot_frames[i] = 0U;
    }
}

bool bsp_is_emergency_brake_tripped(void) {
    return g_mock_emergency_brake_tripped;
}

void mock_bsp_set_brake_stuck(bool stuck) {
    g_mock_brake_stuck = stuck;
}

bool bsp_emergency_brake_reset(void) {
    if (!g_mock_brake_stuck) {
        g_mock_emergency_brake_tripped = false;
    }
    return true;
}

bool mock_bsp_is_emergency_brake_tripped(void) {
    return g_mock_emergency_brake_tripped;
}

void bsp_power_brick_enable(uint8_t brick_idx) {
    ++g_mock_brick_enable_count;
    if (brick_idx < ROV_NUM_12V_BRICKS) {
        g_mock_brick_enabled[brick_idx] = true;
    }
}

uint32_t mock_bsp_power_brick_enable_count(void) {
    return g_mock_brick_enable_count;
}

void bsp_power_brick_disable_all(void) {
    memset(g_mock_brick_enabled, 0, sizeof(g_mock_brick_enabled));
}

uint8_t bsp_power_brick_address(uint8_t index) {
    return index < ROV_NUM_12V_BRICKS ? g_brick_addresses[index] : 0U;
}

void mock_bsp_set_brick_address(uint8_t index, uint8_t addr) {
    if (index < ROV_NUM_12V_BRICKS)
        g_brick_addresses[index] = addr;
}

float bsp_get_logic_current_a(void) {
    return g_mock_logic_current_a;
}

void mock_bsp_set_logic_current_a(float amperes) {
    g_mock_logic_current_a = amperes;
}

uint32_t bsp_get_logic_voltage_mv(void) {
    return g_mock_logic_voltage_mv;
}

bool bsp_lm74700_status_ok(void) {
    return g_mock_lm74700_ok;
}

void mock_bsp_set_logic_voltage_mv(uint32_t mv) {
    g_mock_logic_voltage_mv = mv;
}

void mock_bsp_set_lm74700_ok(bool ok) {
    g_mock_lm74700_ok = ok;
}

void mock_bsp_set_pcb_temperature_c(float temp_c) {
    mock_tmp1075_set_temperature(0x48U, temp_c);
}

rov_status_t bsp_i2c_mem_read(uint8_t addr, uint8_t reg, uint8_t *data, uint16_t len) {
    return rov_i2c_mem_read(bsp_i2c_bus(), addr, reg, data, len);
}

rov_status_t bsp_i2c_mem_write(uint8_t addr, uint8_t reg, const uint8_t *data, uint16_t len) {
    return rov_i2c_mem_write(bsp_i2c_bus(), addr, reg, data, len);
}

/* The pressure sensor and enclosure BME280 share address 0x76 on
 * different boards. Bind the correct model when each driver takes its bus. */
static uint8_t depth_address = 0x76U;

static bool is_depth_sensor(const void *ctx, uint8_t addr) {
    return ctx != NULL && *(const uint8_t *)ctx == addr;
}

static rov_status_t mock_bus_write(void *ctx, uint8_t addr, const uint8_t *data, uint16_t len) {
    if (addr >= MOCK_I2C_NUM_ADDRS || data == NULL || len == 0U) {
        return ROV_ERR_INVALID_ARG;
    }

    if (g_mock_i2c_fault != ROV_OK) {
        return g_mock_i2c_fault;
    }

    if (is_depth_sensor(ctx, addr)) {
        return len == 1U && mock_ms5837_command(data[0], time_get_ms()) ? ROV_OK : ROV_ERROR;
    }

    if (!g_mock_i2c_present[addr])
        return ROV_ERROR;

    /* The first byte is the register pointer; the rest are payload bytes. */
    g_mock_i2c_ptr[addr] = data[0];

    if (g_mock_i2c_word_addressed[addr]) {
        /*
         * The payload is a sequence of big-endian 16-bit words, one per
         * register. A pointer-only write (len == 1) has no payload.
         */
        for (uint16_t i = 1U; (uint16_t)(i + 1U) < len; i += 2U) {
            uint8_t reg = (uint8_t)(g_mock_i2c_ptr[addr] + (uint8_t)((i - 1U) / 2U));

            g_mock_i2c_words[addr][reg] = (uint16_t)(((uint16_t)data[i] << 8) | (uint16_t)data[i + 1U]);
        }

        return ROV_OK;
    }

    for (uint16_t i = 1U; i < len; i++) {
        uint8_t reg = (uint8_t)(g_mock_i2c_ptr[addr] + (uint8_t)(i - 1U));

        mock_bsp_i2c_set_reg(addr, (uint8_t)reg, data[i]);
    }

    return ROV_OK;
}

static rov_status_t mock_bus_read(void *ctx, uint8_t addr, uint8_t *data, uint16_t len) {
    if (addr >= MOCK_I2C_NUM_ADDRS || data == NULL) {
        return ROV_ERR_INVALID_ARG;
    }

    if (g_mock_i2c_fault != ROV_OK) {
        return g_mock_i2c_fault;
    }

    if (is_depth_sensor(ctx, addr)) {
        return mock_ms5837_read(data, len, time_get_ms()) ? ROV_OK : ROV_ERROR;
    }

    if (!g_mock_i2c_present[addr])
        return ROV_ERROR;

    if (g_mock_i2c_word_addressed[addr]) {
        /* Two bytes per register, MSB first. */
        for (uint16_t i = 0U; i < len; i++) {
            uint8_t reg = (uint8_t)(g_mock_i2c_ptr[addr] + (uint8_t)(i / 2U));
            uint16_t word = g_mock_i2c_words[addr][reg];

            data[i] = ((i % 2U) == 0U) ? (uint8_t)(word >> 8) : (uint8_t)(word & 0xFFu);
        }

        return ROV_OK;
    }

    /*
     * The register index is a uint8_t and the register file is 256 wide, so the
     * running pointer wraps within the same address space the driver sees.
     */
    for (uint16_t i = 0U; i < len; i++) {
        data[i] = g_mock_i2c_regs[addr][(uint8_t)(g_mock_i2c_ptr[addr] + (uint8_t)i)];
    }

    return ROV_OK;
}

static bool mock_bus_probe(void *ctx, uint8_t addr) {
    if (addr >= MOCK_I2C_NUM_ADDRS) {
        return false;
    }

    return g_mock_i2c_fault == ROV_OK && (is_depth_sensor(ctx, addr) || g_mock_i2c_present[addr]);
}

static rov_status_t mock_bus_command(void *ctx, uint8_t addr, uint8_t command, uint8_t *data, uint16_t len);

const rov_i2c_bus_t *bsp_i2c_bus(void) {
    static const rov_i2c_bus_t bus = {NULL, mock_bus_write, mock_bus_read, mock_bus_probe, mock_bus_command};
    static const rov_i2c_bus_t control_bus = {&depth_address, mock_bus_write, mock_bus_read, mock_bus_probe,
                                              mock_bus_command};
    return mock_can_get_current_node() == ROV_NODE_CONTROL_BOARD ? &control_bus : &bus;
}

bool bsp_i2c_write(uint8_t addr, const uint8_t *data, uint16_t len) {
    return mock_bus_write(bsp_i2c_bus()->ctx, addr, data, len) == ROV_OK;
}

bool bsp_i2c_read(uint8_t addr, uint8_t *data, uint16_t len) {
    return mock_bus_read(bsp_i2c_bus()->ctx, addr, data, len) == ROV_OK;
}

bool bsp_i2c_probe(uint8_t addr) {
    return mock_bus_probe(bsp_i2c_bus()->ctx, addr);
}

void bsp_i2c_init(void) {}

bool mock_bsp_is_power_brick_enabled(uint8_t brick_idx) {
    if (brick_idx >= (uint8_t)(sizeof(g_mock_brick_enabled) / sizeof(g_mock_brick_enabled[0]))) {
        return false;
    }

    return g_mock_brick_enabled[brick_idx];
}

void mock_bsp_pmbus_fail_reads(uint8_t address, uint8_t count) {
    g_pmbus_fault_address = address;
    g_pmbus_reads_to_drop = count;
}

void mock_bsp_on_next_pmbus_read(void (*event)(void)) {
    g_pmbus_read_event = event;
}

/* Represent the sample at the highest precision the signed 11-bit mantissa allows. */
static bool mock_linear11(float value, uint16_t *word) {
    if (!isfinite(value)) {
        return false;
    }
    for (int exponent = -16; exponent <= 15; ++exponent) {
        float mantissa = roundf(ldexpf(value, -exponent));
        if (mantissa >= -1024.0f && mantissa <= 1023.0f) {
            *word = (uint16_t)((((uint32_t)exponent & 31U) << 11U) | ((uint16_t)(int16_t)mantissa & 0x7FFU));
            return true;
        }
    }
    return false;
}

static bool mock_brick_response(uint8_t addr, uint8_t command, uint16_t *raw_word) {
    uint8_t index = 0;
    while (index < ROV_NUM_12V_BRICKS && addr != g_brick_addresses[index])
        ++index;
    if (!raw_word || !addr || index == ROV_NUM_12V_BRICKS) {
        return false;
    }
    if (g_pmbus_read_event) {
        void (*event)(void) = g_pmbus_read_event;
        g_pmbus_read_event = NULL;
        event();
    }
    if (g_pmbus_reads_to_drop > 0U && addr == g_pmbus_fault_address) {
        --g_pmbus_reads_to_drop;
        return false;
    }
    float vin, vout, iout, temp;
    uint16_t status;
    if (!mock_sensors_get_brick(index, &vin, &vout, &iout, &temp, &status)) {
        return false;
    }
    switch (command) {
    case PMBUS_CMD_VOUT_MODE:
        *raw_word = 0x14U; /* LINEAR16, exponent -12 */
        return true;
    case PMBUS_CMD_READ_VOUT: {
        float counts = roundf(ldexpf(vout, 12));
        if (!isfinite(counts) || counts < 0.0f || counts > UINT16_MAX) {
            return false;
        }
        *raw_word = (uint16_t)counts;
        return true;
    }
    case PMBUS_CMD_READ_VIN:
        return mock_linear11(vin, raw_word);
    case PMBUS_CMD_READ_IOUT:
        return mock_linear11(iout, raw_word);
    case PMBUS_CMD_READ_TEMPERATURE1:
        return mock_linear11(temp, raw_word);
    case PMBUS_CMD_STATUS_WORD:
        *raw_word = status;
        return true;
    default:
        return false;
    }
}

static rov_status_t mock_bus_command(void *ctx, uint8_t addr, uint8_t command, uint8_t *data, uint16_t len) {
    (void)ctx;
    if (!data || len != (command == PMBUS_CMD_VOUT_MODE ? 1U : 2U)) {
        return ROV_ERR_INVALID_ARG;
    }
    if (g_mock_i2c_fault != ROV_OK)
        return g_mock_i2c_fault;
    uint16_t word;
    if (!mock_brick_response(addr, command, &word)) {
        return ROV_ERROR;
    }
    data[0] = (uint8_t)word;
    if (len == 2U) {
        data[1] = (uint8_t)(word >> 8U);
    }
    return ROV_OK;
}

void bsp_watchdog_init(uint32_t timeout_ms) {
    (void)timeout_ms;
}

void bsp_watchdog_kick(void) {}
