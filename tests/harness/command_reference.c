/** Host-only command acceptance and simulated output for each possible 16-bit field. */
#include "bsp_actuator.h"
#include "dshot.h"
#include "mock_bsp.h"
#include "rov_can_protocol.h"
#include <stdio.h>
#include <string.h>

/* The Python comparator checks policy. Verify the wire bytes and result
 * length here so an encoder cannot silently clamp or partially write a frame. */
static int encoded(rov_status_t status, const uint8_t *packed, size_t len, const uint8_t *raw, size_t expected) {
    if (status == ROV_OK && len == expected && memcmp(packed, raw, expected) == 0)
        return 1;
    if (status == ROV_ERR_INVALID_ARG && len == 0U) {
        for (size_t i = 0; i < expected; ++i) {
            if (packed[i] != 0xA5)
                return -1;
        }
        return 0;
    }
    return -1;
}

int main(void) {
    mock_bsp_reset();
    for (uint32_t bits = 0; bits <= UINT16_MAX; ++bits) {
        uint8_t raw[sizeof(rov_thruster_cmd_t)] = {(uint8_t)bits, (uint8_t)(bits >> 8U)};
        rov_thruster_cmd_t thrust;
        rov_solenoid_cmd_t coils;
        int pwm = -1;
        int mask = -1;
        if (rov_can_unpack_thruster_cmd(raw, sizeof(raw), &thrust) == ROV_OK) {
            uint16_t value = dshot_from_signed_throttle(thrust.throttle[0]);
            bsp_dshot_set_frame(0, dshot_prepare_packet(value, false, false));
            pwm = bsp_pwm_get_us(0);
        }
        if (rov_can_unpack_solenoid_cmd(raw, sizeof(coils), &coils) == ROV_OK) {
            mask = coils.solenoid_mask;
        }
        /* Encode the original fields, including the bits the receiver discarded. */
        uint8_t packed[sizeof(thrust)];
        size_t len = sizeof(thrust);
        memcpy(&thrust, raw, sizeof(thrust));
        memset(packed, 0xA5, sizeof(packed));
        rov_status_t status = rov_can_pack_thruster_cmd(&thrust, packed, sizeof(thrust), &len);
        int tx_thrust = encoded(status, packed, len, raw, sizeof(thrust));
        len = sizeof(coils);
        memcpy(&coils, raw, sizeof(coils));
        memset(packed, 0xA5, sizeof(packed));
        status = rov_can_pack_solenoid_cmd(&coils, packed, sizeof(coils), &len);
        int tx_coils = encoded(status, packed, len, raw, sizeof(coils));
        printf("%d %d %d %d\n", pwm, mask, tx_thrust, tx_coils);
    }
    return 0;
}
