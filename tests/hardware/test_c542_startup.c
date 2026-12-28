/* Exercise MX2 main and the generated system startup without the vendor pack. */
#include "mx_system.h"
#include <assert.h>
#include <setjmp.h>

int target_firmware_entrypoint(void);

enum stage { MPU, HAL, NVIC, CACHE, CACHE_START, CLOCK, PERIPHERAL_CLOCK, GPIO, TIM2, TIM1, FDCAN, I2C, APP };
static enum stage next, fail_at;
static hal_icache_handle_t cache;
static hal_tim_handle_t timers[2];
static hal_fdcan_handle_t fdcan;
static hal_i2c_handle_t i2c;
static jmp_buf app_entered;

static bool init_stage(enum stage stage) {
    assert(stage == next);
    next++;
    return stage != fail_at;
}

system_status_t mx_cortex_mpu_init(void) {
    return init_stage(MPU) ? SYSTEM_OK : SYSTEM_RESOURCES_ISOLATION_ERROR;
}
hal_status_t HAL_Init(void) {
    return init_stage(HAL) ? HAL_OK : HAL_ERROR;
}
system_status_t mx_cortex_nvic_init(void) {
    return init_stage(NVIC) ? SYSTEM_OK : SYSTEM_INTERRUPTS_ERROR;
}
hal_icache_handle_t *mx_icache_init(void) {
    return init_stage(CACHE) ? &cache : NULL;
}
hal_icache_handle_t *mx_icache_gethandle(void) {
    return &cache;
}
hal_status_t HAL_ICACHE_Start(hal_icache_handle_t *handle, uint32_t interrupts) {
    assert(handle == &cache && interrupts == HAL_ICACHE_IT_NONE);
    return init_stage(CACHE_START) ? HAL_OK : HAL_ERROR;
}
system_status_t mx_rcc_init(void) {
    return init_stage(CLOCK) ? SYSTEM_OK : SYSTEM_CLOCK_ERROR;
}
system_status_t mx_rcc_peripherals_clock_config(void) {
    return init_stage(PERIPHERAL_CLOCK) ? SYSTEM_OK : SYSTEM_CLOCK_ERROR;
}
system_status_t mx_gpio_default_init(void) {
    return init_stage(GPIO) ? SYSTEM_OK : SYSTEM_PERIPHERAL_ERROR;
}
hal_tim_handle_t *mx_tim2_init(void) {
    return init_stage(TIM2) ? &timers[1] : NULL;
}
hal_tim_handle_t *mx_tim1_init(void) {
    return init_stage(TIM1) ? &timers[0] : NULL;
}
hal_fdcan_handle_t *mx_fdcan1_init(void) {
    return init_stage(FDCAN) ? &fdcan : NULL;
}
hal_i2c_handle_t *mx_i2c1_i2c_init(void) {
    return init_stage(I2C) ? &i2c : NULL;
}
void HAL_IncTick(void) {}
void HAL_CORTEX_SYSTICK_IRQHandler(void) {}

void app_main(void) {
    assert(next == APP);
    longjmp(app_entered, 1);
}

int main(void) {
    /* A failed stage must end initialization before the next one runs. */
    for (fail_at = MPU; fail_at < APP; fail_at++) {
        next = MPU;
        system_status_t result = mx_system_init();
        assert(result != SYSTEM_OK);
        assert(next == fail_at + 1);
    }
    next = MPU;
    if (setjmp(app_entered) == 0) {
        target_firmware_entrypoint();
        return 1;
    }
    return 0;
}
