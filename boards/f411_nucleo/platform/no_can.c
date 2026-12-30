/** F411RE has no CAN peripheral. No command or status is ever acknowledged here. */
#include "can_interface.h"

bool can_init(can_rx_mode_t mode) {
    (void)mode;
    return false;
}

bool can_get_diagnostics(can_diagnostics_t *diag) {
    (void)diag;
    return false;
}

bool can_send(uint32_t id, const uint8_t *data, uint8_t len) {
    (void)id;
    (void)data;
    (void)len;
    return false;
}

bool can_send_emergency(uint32_t id, const uint8_t *data, uint8_t len) {
    return can_send(id, data, len);
}

can_poll_result_t can_poll(uint32_t *id, uint8_t *data, uint8_t *len) {
    (void)id;
    (void)data;
    (void)len;
    return CAN_POLL_ERROR;
}

bool can_is_bus_off(void) {
    return false;
}

void can_recover(void) {}
