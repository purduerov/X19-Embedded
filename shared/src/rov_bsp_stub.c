/**
 * @file rov_bsp_stub.c
 * @brief Default board support package fallback routines for nodes.
 * @organization Purdue ROV
 */

#include "bsp.h"
#include "can_interface.h"
#include <math.h>

/* Only optional bench capabilities have defaults. A missing board, clock,
 * watchdog, brake, CAN transport, I2C transaction or PWM implementation must
 * fail at link time. The C542 image excludes this file entirely. */
__attribute__((weak)) bool can_get_diagnostics(can_diagnostics_t *diag) {
    (void)diag;
    return false;
}

/* M4 development boards have no DShot transmitter. Keep Node 2 disarmed. */
__attribute__((weak)) bool bsp_dshot_init(void) {
    return false;
}

__attribute__((weak)) bool bsp_dshot_service(void) {
    return false;
}

__attribute__((weak)) void bsp_dshot_set_frame(uint8_t channel, uint16_t frame_16) {
    (void)channel;
    (void)frame_16;
}

__attribute__((weak)) bool bsp_leak_probe_read(uint8_t probe_idx) {
    (void)probe_idx;

    return true;
}

/* There is no verified converter address map or logic current sensor in
 * the current slab schematic. Never poll a simulated address on a board. */
__attribute__((weak)) uint8_t bsp_power_brick_address(uint8_t brick_idx) {
    (void)brick_idx;
    return 0U;
}

__attribute__((weak)) float bsp_get_logic_current_a(void) {
    return NAN;
}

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
