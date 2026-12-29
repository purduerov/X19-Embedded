/** Host-only command acceptance and simulated output for each possible 16-bit field. */
#include "bsp_actuator.h"
#include "dshot.h"
#include "mock_bsp.h"
#include "rov_can_protocol.h"
#include <stdio.h>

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
        printf("%d %d\n", pwm, mask);
    }
    return 0;
}
