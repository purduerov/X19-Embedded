/**
 * @file unsupported.c
 * @brief Unwired capabilities on the F411, F446 and G474 development boards.
 */

#include "bsp_actuator.h"
#include "bsp_power.h"
#include <math.h>

#if !defined(STM32F411xE) && !defined(STM32F446xx) && !defined(STM32G474xx)
#error "Development board implementations require an F411, F446 or G474 target"
#endif

/* The node applications have no DShot transmitter on these boards. */
bool bsp_dshot_init(void) {
    return false;
}

bool bsp_dshot_service(void) {
    return false;
}

void bsp_dshot_set_frame(uint8_t channel, uint16_t frame_16) {
    (void)channel;
    (void)frame_16;
}

/* The bench has neither a power converter interface nor a logic current sensor. */
uint8_t bsp_power_brick_address(uint8_t brick_idx) {
    (void)brick_idx;
    return 0U;
}

float bsp_get_logic_current_a(void) {
    return NAN;
}

void bsp_power_brick_enable(uint8_t brick_idx) {
    (void)brick_idx;
}

void bsp_power_brick_disable_all(void) {}
