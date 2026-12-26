/**
 * @file x19_bsp_stub.c
 * @brief Default board support package fallback routines for nodes.
 * @organization Purdue ROV
 */

#include "bsp.h"
#include "can_interface.h"
#include <math.h>
#include <stddef.h>

__attribute__((weak)) void bsp_init(void) {}

__attribute__((weak)) uint32_t time_get_ms(void) {
    return 0;
}

__attribute__((weak)) uint64_t time_get_us(void) {
    return (uint64_t)time_get_ms() * 1000ULL;
}

__attribute__((weak)) void delay_ms(uint32_t ms) {
    (void)ms;
}

__attribute__((weak)) bool bsp_i2c_write(uint8_t addr, const uint8_t *data, uint16_t len) {
    (void)addr;
    (void)data;
    (void)len;

    return false;
}

__attribute__((weak)) bool bsp_i2c_read(uint8_t addr, uint8_t *data, uint16_t len) {
    (void)addr;
    (void)data;
    (void)len;

    return false;
}

__attribute__((weak)) bool bsp_i2c_probe(uint8_t addr) {
    (void)addr;
    return false;
}

__attribute__((weak)) void bsp_i2c_init(void) {}

__attribute__((weak)) uint8_t bsp_i2c_scan(void) {
    return 0U;
}

__attribute__((weak)) const rov_i2c_bus_t *bsp_i2c_bus(void) {
    return NULL;
}

__attribute__((weak)) void led_toggle(void) {}

__attribute__((weak)) void led_set(bool state) {
    (void)state;
}

/* A target without a real FDCAN implementation must fail closed. */
__attribute__((weak)) bool can_init(void) {
    return false;
}

__attribute__((weak)) bool can_send(uint32_t id, const uint8_t *data, uint8_t len) {
    (void)id;
    (void)data;
    (void)len;

    return false;
}

/**
 * @brief Weak fallback for safety-critical CAN transmission.
 *
 * Hardware targets should override this function with a direct FDCAN
 * hardware transmission implementation.
 *
 * A target must provide a strong implementation; the weak fallback fails
 * closed instead of claiming that a safety frame was transmitted.
 */
__attribute__((weak)) bool can_send_emergency(uint32_t id, const uint8_t *data, uint8_t len) {
    (void)id;
    (void)data;
    (void)len;
    return false;
}

__attribute__((weak)) bool can_receive(uint32_t *id, uint8_t *data, uint8_t *len) {
    (void)id;
    (void)data;
    (void)len;

    return false;
}

__attribute__((weak)) bool can_is_bus_off(void) {
    return false;
}

__attribute__((weak)) void can_recover(void) {}

__attribute__((weak)) bool can_get_diagnostics(can_diagnostics_t *diag) {
    (void)diag;
    return false;
}

__attribute__((weak)) void bsp_pwm_set_us(uint8_t channel, uint16_t pulse_us) {
    (void)channel;
    (void)pulse_us;
}

__attribute__((weak)) bool bsp_dshot_init(void) {
    return false;
}

__attribute__((weak)) void bsp_dshot_set_frame(uint8_t channel, uint16_t frame_16) {
    (void)channel;
    (void)frame_16;
}

__attribute__((weak)) uint16_t bsp_pwm_get_us(uint8_t channel) {
    (void)channel;

    return 1500;
}

__attribute__((weak)) void bsp_solenoid_set(uint16_t mask) {
    (void)mask;
}

__attribute__((weak)) uint16_t bsp_solenoid_get(void) {
    return 0;
}

__attribute__((weak)) bool bsp_leak_probe_read(uint8_t probe_idx) {
    (void)probe_idx;

    return true;
}

__attribute__((weak)) void bsp_emergency_brake_trip(void) {}

__attribute__((weak)) bool bsp_is_emergency_brake_tripped(void) {
    return false;
}

__attribute__((weak)) bool bsp_emergency_brake_reset(void) {
    return false;
}

__attribute__((weak)) void bsp_watchdog_init(uint32_t timeout_ms) {
    (void)timeout_ms;
}

__attribute__((weak)) void bsp_watchdog_kick(void) {}

__attribute__((weak)) void bsp_power_brick_enable(uint8_t brick_idx) {
    (void)brick_idx;
}

__attribute__((weak)) void bsp_power_brick_disable_all(void) {}

__attribute__((weak)) uint32_t bsp_get_logic_voltage_mv(void) {
    return 0U;
}

__attribute__((weak)) bool bsp_lm74700_status_ok(void) {
    return false;
}

__attribute__((weak)) float bsp_get_pcb_temperature_c(void) {
    return NAN;
}

__attribute__((weak)) rov_status_t bsp_i2c_mem_read(uint8_t addr, uint8_t reg, uint8_t *data, uint16_t len) {
    (void)addr;
    (void)reg;
    (void)data;
    (void)len;

    return ROV_ERROR;
}

__attribute__((weak)) rov_status_t bsp_i2c_mem_write(uint8_t addr, uint8_t reg, const uint8_t *data, uint16_t len) {
    (void)addr;
    (void)reg;
    (void)data;
    (void)len;

    return ROV_ERROR;
}

/*
 * Reports failure rather than a zero word, so a node that has not implemented
 * PMBus cannot mistake "no bus" for "the brick is reading zero volts" and latch a
 * fault it cannot clear, nor publish a zero reading as though it were measured.
 */
__attribute__((weak)) bool bsp_pmbus_read_word(uint8_t pmbus_addr, uint8_t command, uint16_t *raw_word) {
    (void)pmbus_addr;
    (void)command;
    (void)raw_word;

    return false;
}
