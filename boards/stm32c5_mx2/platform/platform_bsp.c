/**
 * @file platform_bsp.c
 * @brief STM32C542 HAL2 Board Support Package for Node 2 Control Board.
 * @organization Purdue ROV
 */

#include "bsp_actuator.h"
#include "bsp_i2c.h"
#include "bsp_safety.h"
#include "bsp_time.h"
#include "mx_i2c1.h"
#include "platform_dshot.h"
#include "rov_parameters.h"
#include "rov_safety.h"
#include "stm32_hal.h"
#include <stdbool.h>
#include <stdint.h>

#include "../../platform_systick.h"

typedef struct {
    hal_gpio_t port;
    uint32_t pin;
} solenoid_pin_t;

static const solenoid_pin_t k_solenoid_pins[] = {
    {HAL_GPIOA, HAL_GPIO_PIN_7},  /* bit 0: SOL1A (Q1) */
    {HAL_GPIOB, HAL_GPIO_PIN_0},  /* bit 1: SOL1B (Q2) */
    {HAL_GPIOB, HAL_GPIO_PIN_1},  /* bit 2: SOL2A (Q3) */
    {HAL_GPIOB, HAL_GPIO_PIN_2},  /* bit 3: SOL2B (Q4) */
    {HAL_GPIOB, HAL_GPIO_PIN_3},  /* bit 4: SOL3A (Q5) */
    {HAL_GPIOA, HAL_GPIO_PIN_15}, /* bit 5: SOL3B (Q6) */
    {HAL_GPIOB, HAL_GPIO_PIN_15}, /* bit 6: SOL4A (Q7) */
    {HAL_GPIOB, HAL_GPIO_PIN_14}, /* bit 7: SOL4B (Q8) */
    {HAL_GPIOB, HAL_GPIO_PIN_13}, /* bit 8: SOL5A (Q9) */
    {HAL_GPIOB, HAL_GPIO_PIN_12}, /* bit 9: SOL5B (Q10) */
};

_Static_assert(sizeof(k_solenoid_pins) / sizeof(k_solenoid_pins[0]) == ROV_NUM_SOLENOID_CHANNELS,
               "One pin per solenoid channel is required");

static volatile bool g_emergency_tripped = false;
static uint16_t g_pwm_shadow_us[ROV_NUM_THRUSTERS] = {
    ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US,
    ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US,
};
static uint16_t g_solenoid_mask = 0U;

void bsp_init(void) {
    g_emergency_tripped = false;
    g_solenoid_mask = 0U;

    HAL_RCC_GPIOA_EnableClock();
    HAL_RCC_GPIOB_EnableClock();

    hal_gpio_config_t sol_cfg = {0};
    sol_cfg.mode = HAL_GPIO_MODE_OUTPUT;
    sol_cfg.output_type = HAL_GPIO_OUTPUT_PUSHPULL;
    sol_cfg.pull = HAL_GPIO_PULL_NO;
    sol_cfg.speed = HAL_GPIO_SPEED_FREQ_LOW;
    sol_cfg.init_state = HAL_GPIO_PIN_RESET;

    for (unsigned i = 0; i < ROV_NUM_SOLENOID_CHANNELS; i++) {
        if (HAL_GPIO_Init(k_solenoid_pins[i].port, k_solenoid_pins[i].pin, &sol_cfg) != HAL_OK) {
            g_emergency_tripped = true;
        }
    }
    for (unsigned i = 0; i < ROV_NUM_THRUSTERS; i++) {
        g_pwm_shadow_us[i] = ROV_PWM_STOP_US;
    }

    bsp_solenoid_set(0U);
    HAL_GPIO_WritePin(HAL_GPIOB, HAL_GPIO_PIN_9, HAL_GPIO_PIN_RESET);
    bsp_watchdog_init(2000U);
}

/* CubeMX2 initializes I2C1 on PB10/PA12 before app_main. HAL2 expects
 * the 7-bit device address shifted into the address byte. */
bool bsp_i2c_write(uint8_t addr, const uint8_t *data, uint16_t len) {
    if (addr > 0x7FU || !data || !len) {
        return false;
    }
    return HAL_I2C_MASTER_Transmit(mx_i2c1_i2c_gethandle(), (uint32_t)addr << 1U, data, len, 5U) == HAL_OK;
}

bool bsp_i2c_read(uint8_t addr, uint8_t *data, uint16_t len) {
    if (addr > 0x7FU || !data || !len) {
        return false;
    }
    return HAL_I2C_MASTER_Receive(mx_i2c1_i2c_gethandle(), (uint32_t)addr << 1U, data, len, 5U) == HAL_OK;
}

rov_status_t bsp_i2c_mem_read(uint8_t addr, uint8_t reg, uint8_t *data, uint16_t len) {
    if (addr > 0x7FU || !data || !len)
        return ROV_ERR_INVALID_ARG;
    return HAL_I2C_MASTER_MemRead(mx_i2c1_i2c_gethandle(), (uint32_t)addr << 1U, reg, HAL_I2C_MEM_ADDR_8BIT, data, len,
                                  5U) == HAL_OK
               ? ROV_OK
               : ROV_ERROR;
}

bool bsp_i2c_probe(uint8_t addr) {
    return addr >= 0x08U && addr <= 0x77U &&
           HAL_I2C_MASTER_PollForSlaveReady(mx_i2c1_i2c_gethandle(), (uint32_t)addr << 1U, 5U) == HAL_OK;
}

uint32_t time_get_ms(void) {
    return HAL_GetTick();
}

uint64_t time_get_us(void) {
    return platform_systick_us();
}

void delay_ms(uint32_t ms) {
    HAL_Delay(ms);
}

void led_toggle(void) {
    HAL_GPIO_TogglePin(HAL_GPIOB, HAL_GPIO_PIN_9);
}

void led_set(bool state) {
    HAL_GPIO_WritePin(HAL_GPIOB, HAL_GPIO_PIN_9, state ? HAL_GPIO_PIN_SET : HAL_GPIO_PIN_RESET);
}

void bsp_pwm_set_us(uint8_t channel, uint16_t pulse_us) {
    if (channel < ROV_NUM_THRUSTERS) {
        g_pwm_shadow_us[channel] = g_emergency_tripped || pulse_us == 0U ? ROV_PWM_STOP_US : pulse_us;
    }
}

uint16_t bsp_pwm_get_us(uint8_t channel) {
    if (channel < ROV_NUM_THRUSTERS) {
        return g_pwm_shadow_us[channel];
    }
    return ROV_PWM_STOP_US;
}

void bsp_solenoid_set(uint16_t mask) {
    mask &= ROV_SOLENOID_MASK;
    if (g_emergency_tripped || rov_solenoid_has_conflict(mask))
        mask = 0U;

    /* Some valves span two GPIO ports. Release outgoing coils on both
     * ports before asserting any new ones. Leave held coils undisturbed. */
    for (unsigned i = 0U; i < ROV_NUM_SOLENOID_CHANNELS; ++i) {
        if ((mask & (1U << i)) == 0U)
            HAL_GPIO_WritePin(k_solenoid_pins[i].port, k_solenoid_pins[i].pin, HAL_GPIO_PIN_RESET);
    }
    for (unsigned i = 0U; i < ROV_NUM_SOLENOID_CHANNELS; ++i) {
        if ((mask & (1U << i)) != 0U)
            HAL_GPIO_WritePin(k_solenoid_pins[i].port, k_solenoid_pins[i].pin, HAL_GPIO_PIN_SET);
    }
    g_solenoid_mask = mask;
}

uint16_t bsp_solenoid_get(void) {
    return g_solenoid_mask;
}

bool bsp_leak_probe_read(uint8_t probe_idx) {
    (void)probe_idx;
    return false;
}

void bsp_emergency_brake_trip(void) {
    g_emergency_tripped = true;
    platform_dshot_emergency_stop();
    bsp_solenoid_set(0U);
    for (unsigned i = 0; i < ROV_NUM_THRUSTERS; i++) {
        g_pwm_shadow_us[i] = ROV_PWM_STOP_US;
    }
}

bool bsp_is_emergency_brake_tripped(void) {
    return g_emergency_tripped;
}

bool bsp_emergency_brake_reset(void) {
    if (!platform_dshot_reset()) {
        return false;
    }
    g_emergency_tripped = false;
    bsp_solenoid_set(0U);
    return true;
}

void bsp_watchdog_init(uint32_t timeout_ms) {
#if defined(IWDG)
    uint32_t reload = (timeout_ms > 4095U) ? 4095U : ((timeout_ms > 0U) ? (timeout_ms - 1U) : 1U);
    IWDG->KR = 0xCCCCU; /* Start IWDG & LSI first per STM32 RM */
    IWDG->KR = 0x5555U; /* Unlock PR and RLR */
    IWDG->PR = 3U;      /* Prescaler /32 (~1 kHz from ~32 kHz LSI => ~1 ms/tick) */
    IWDG->RLR = reload;
    uint32_t guard = 100000U;
    while (((IWDG->SR & (IWDG_SR_PVU | IWDG_SR_RVU)) != 0U) && (guard-- > 0U)) {
    }
    IWDG->KR = 0xAAAAU; /* Reload counter */
#else
    (void)timeout_ms;
#endif
}

void bsp_watchdog_kick(void) {
#if defined(IWDG)
    IWDG->KR = 0xAAAAU;
#endif
}
