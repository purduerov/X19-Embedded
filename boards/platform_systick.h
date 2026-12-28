/* Common timebase for platforms using a 1 ms HAL SysTick. Include after CMSIS. */
#ifndef X19_PLATFORM_SYSTICK_H
#define X19_PLATFORM_SYSTICK_H

#include "bsp_time.h"

static inline uint64_t platform_systick_us(void) {
#if defined(SysTick) && defined(SCB_ICSR_PENDSTSET_Msk)
    uint32_t ms, pending, val;
    uint32_t load = SysTick->LOAD;
    /* A reload can precede HAL_IncTick. Retry if either side of the
     * snapshot changes, then account for a pending interrupt exactly once. */
    do {
        ms = time_get_ms();
        pending = SCB->ICSR & SCB_ICSR_PENDSTSET_Msk;
        val = SysTick->VAL;
    } while ((SCB->ICSR & SCB_ICSR_PENDSTSET_Msk) != pending || time_get_ms() != ms);

    uint64_t base = ((uint64_t)ms + (pending != 0U)) * 1000ULL;
    if (val == 0U || val > load) {
        return base;
    }
    return base + (uint64_t)(load - val) * 1000ULL / (load + 1U);
#else
    return (uint64_t)time_get_ms() * 1000ULL;
#endif
}

#endif
