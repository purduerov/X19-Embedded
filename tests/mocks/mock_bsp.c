/**
 * @file mock_bsp.c
 * @brief Mock Board Support Package (BSP) Implementation.
 * @organization Purdue ROV
 */

#include "mock_bsp.h"
#include "../harness/sil_clock.h"
#include "actuator_service.h"
#include "mock_physics.h"
#include "rov_parameters.h"
#include "safety_service.h"
#include <string.h>

#define MOCK_I2C_NUM_ADDRS 128
#define MOCK_I2C_NUM_REGS  256

static uint8_t g_mock_i2c_regs[MOCK_I2C_NUM_ADDRS][MOCK_I2C_NUM_REGS];
static uint16_t g_mock_i2c_words[MOCK_I2C_NUM_ADDRS][MOCK_I2C_NUM_REGS];
static bool g_mock_i2c_word_addressed[MOCK_I2C_NUM_ADDRS];
static uint8_t g_mock_i2c_ptr[MOCK_I2C_NUM_ADDRS];
static rov_status_t g_mock_i2c_fault = ROV_OK;
static bool g_mock_i2c_present[MOCK_I2C_NUM_ADDRS];
static bool g_mock_led_state = false;
static uint32_t g_mock_led_toggle_count = 0;
static uint16_t g_mock_pwm_us[ROV_NUM_THRUSTERS];
static uint16_t g_mock_dshot_frames[ROV_NUM_THRUSTERS];
static bool g_mock_dshot_init_ok = true;
static uint16_t g_mock_solenoid_mask = 0;
static bool g_mock_leak_probes[2] = {false, false};
static bool g_mock_emergency_brake_tripped = false;
static bool g_auto_advance_delay = true;
static bool g_mock_brick_enabled[4] = {false, false, false, false};
static uint32_t g_mock_logic_voltage_mv = 5200;
static bool g_mock_lm74700_ok = true;
static float g_mock_pcb_temperature_c = 25.0f;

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

    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        g_mock_pwm_us[i] = ROV_PWM_STOP_US;
        g_mock_dshot_frames[i] = 0U;
    }
    g_mock_solenoid_mask = 0;
    g_mock_leak_probes[0] = false;
    g_mock_leak_probes[1] = false;
    g_mock_emergency_brake_tripped = false;
    g_mock_dshot_init_ok = true;
    g_auto_advance_delay = true;
    for (int i = 0; i < 4; i++) {
        g_mock_brick_enabled[i] = false;
    }
    g_mock_logic_voltage_mv = 5200;
    g_mock_lm74700_ok = true;
    g_mock_pcb_temperature_c = 25.0f;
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

        g_mock_i2c_regs[addr][reg] = data[i];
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
    g_mock_solenoid_mask = mask & 0x03FF;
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

bool bsp_emergency_brake_reset(void) {
    g_mock_emergency_brake_tripped = false;
    return true;
}

bool mock_bsp_is_emergency_brake_tripped(void) {
    return g_mock_emergency_brake_tripped;
}

void bsp_power_brick_enable(uint8_t brick_idx) {
    if (brick_idx < 4) {
        g_mock_brick_enabled[brick_idx] = true;
    }
}

void bsp_power_brick_disable_all(void) {
    for (int i = 0; i < 4; i++) {
        g_mock_brick_enabled[i] = false;
    }
}

uint32_t bsp_get_logic_voltage_mv(void) {
    return g_mock_logic_voltage_mv;
}

bool bsp_lm74700_status_ok(void) {
    return g_mock_lm74700_ok;
}

float bsp_get_pcb_temperature_c(void) {
    return g_mock_pcb_temperature_c;
}

bool mock_bsp_is_brick_enabled(uint8_t brick_idx) {
    if (brick_idx < 4) {
        return g_mock_brick_enabled[brick_idx];
    }
    return false;
}

void mock_bsp_set_logic_voltage_mv(uint32_t mv) {
    g_mock_logic_voltage_mv = mv;
}

void mock_bsp_set_lm74700_ok(bool ok) {
    g_mock_lm74700_ok = ok;
}

void mock_bsp_set_pcb_temperature_c(float temp_c) {
    g_mock_pcb_temperature_c = temp_c;
}

rov_status_t bsp_i2c_mem_read(uint8_t addr, uint8_t reg, uint8_t *data, uint16_t len) {
    if (addr >= MOCK_I2C_NUM_ADDRS || data == NULL) {
        return ROV_ERR_INVALID_ARG;
    }

    for (uint16_t i = 0; i < len; i++) {
        uint16_t current_reg = (uint16_t)reg + i;

        if (current_reg >= MOCK_I2C_NUM_REGS) {
            return ROV_ERR_INVALID_ARG;
        }

        data[i] = g_mock_i2c_regs[addr][current_reg];
    }

    return ROV_OK;
}

rov_status_t bsp_i2c_mem_write(uint8_t addr, uint8_t reg, const uint8_t *data, uint16_t len) {
    if (addr >= MOCK_I2C_NUM_ADDRS || data == NULL) {
        return ROV_ERR_INVALID_ARG;
    }

    for (uint16_t i = 0; i < len; i++) {
        uint16_t current_reg = (uint16_t)reg + i;

        if (current_reg >= MOCK_I2C_NUM_REGS) {
            return ROV_ERR_INVALID_ARG;
        }

        g_mock_i2c_regs[addr][current_reg] = data[i];
    }

    return ROV_OK;
}

static rov_status_t mock_bus_write(void *ctx, uint8_t addr, const uint8_t *data, uint16_t len) {
    (void)ctx;

    if (addr >= MOCK_I2C_NUM_ADDRS || data == NULL || len == 0U) {
        return ROV_ERR_INVALID_ARG;
    }

    if (g_mock_i2c_fault != ROV_OK) {
        return g_mock_i2c_fault;
    }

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

        g_mock_i2c_regs[addr][reg] = data[i];
    }

    return ROV_OK;
}

static rov_status_t mock_bus_read(void *ctx, uint8_t addr, uint8_t *data, uint16_t len) {
    (void)ctx;

    if (addr >= MOCK_I2C_NUM_ADDRS || data == NULL) {
        return ROV_ERR_INVALID_ARG;
    }

    if (g_mock_i2c_fault != ROV_OK) {
        return g_mock_i2c_fault;
    }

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
    (void)ctx;

    if (addr >= MOCK_I2C_NUM_ADDRS) {
        return false;
    }

    return g_mock_i2c_present[addr];
}

const rov_i2c_bus_t *bsp_i2c_bus(void) {
    static const rov_i2c_bus_t bus = {NULL, mock_bus_write, mock_bus_read, mock_bus_probe};

    return &bus;
}

bool bsp_i2c_write(uint8_t addr, const uint8_t *data, uint16_t len) {
    (void)addr;
    (void)data;
    (void)len;
    return true;
}

bool bsp_i2c_read(uint8_t addr, uint8_t *data, uint16_t len) {
    (void)addr;
    if (!data || len == 0U) {
        return false;
    }

    for (uint16_t i = 0; i < len; i++) {
        data[i] = 0U;
    }
    return true;
}

bool bsp_i2c_probe(uint8_t addr) {
    if (addr >= MOCK_I2C_NUM_ADDRS) {
        return false;
    }
    return g_mock_i2c_present[addr];
}

void bsp_i2c_init(void) {}

uint8_t bsp_i2c_scan(void) {
    return 0;
}

bool mock_bsp_is_power_brick_enabled(uint8_t brick_idx) {
    if (brick_idx >= (uint8_t)(sizeof(g_mock_brick_enabled) / sizeof(g_mock_brick_enabled[0]))) {
        return false;
    }

    return g_mock_brick_enabled[brick_idx];
}

/*
 * PMBus word read, as the register-oriented drivers use it.
 *
 * A PMBus slave is write-addressed: the master sends the command code, then the
 * slave answers with a 16-bit word. There is no register pointer, so this mock
 * keys off the command code and reports zero for everything.
 *
 * Reporting success with a zero word is deliberate rather than convenient.
 * pmbus_brick_read_telemetry() takes the mock path first and only falls through
 * to this when no mock telemetry is staged, so a zero word here is what a test
 * gets when it has not set up brick data -- and the resulting 0 V / 0 A reading
 * is what the node's sanitizers and overcurrent checks are supposed to react
 * to. Returning false instead would short-circuit the read and hide that.
 */
bool bsp_pmbus_read_word(uint8_t pmbus_addr, uint8_t command, uint16_t *raw_word) {
    (void)pmbus_addr;
    (void)command;

    if (raw_word == NULL) {
        return false;
    }

    *raw_word = 0U;

    return true;
}

void bsp_watchdog_init(uint32_t timeout_ms) {
    (void)timeout_ms;
}

void bsp_watchdog_kick(void) {}
