/* Compile the same HAL2 GPIO and DShot implementation as the MX2 image. */
#include "bsp.h"
#include "mx_i2c1.h"
#include "mx_tim1.h"
#include "mx_tim2.h"
#include "rov_parameters.h"
#include <assert.h>
#include <string.h>

static hal_tim_handle_t timers[2];
static hal_dma_handle_t dma[2];
static hal_i2c_handle_t i2c;
static uint32_t tick, outputs[2], configured[2];
static bool fail_gpio;

uint32_t HAL_GetTick(void) {
    return tick;
}
void HAL_Delay(uint32_t ms) {
    tick += ms;
}
hal_i2c_handle_t *mx_i2c1_i2c_gethandle(void) {
    return &i2c;
}
hal_tim_handle_t *mx_tim1_gethandle(void) {
    return &timers[0];
}
hal_tim_handle_t *mx_tim2_gethandle(void) {
    return &timers[1];
}

hal_status_t HAL_I2C_MASTER_PollForSlaveReady(hal_i2c_handle_t *bus, uint32_t addr, uint32_t ms) {
    assert(bus == &i2c && ms > 0);
    bus->address = addr;
    return addr == (0x76U << 1) ? HAL_OK : HAL_ERROR;
}
hal_status_t HAL_I2C_MASTER_MemRead(hal_i2c_handle_t *bus, uint32_t addr, uint32_t reg, uint32_t size, void *data,
                                    uint32_t len, uint32_t ms) {
    assert(size == HAL_I2C_MEM_ADDR_8BIT && reg == 0x20U && data && len == 1U);
    return HAL_I2C_MASTER_PollForSlaveReady(bus, addr, ms);
}
hal_status_t HAL_I2C_MASTER_Transmit(hal_i2c_handle_t *bus, uint32_t addr, const void *data, uint32_t len,
                                     uint32_t ms) {
    assert(data && len);
    return HAL_I2C_MASTER_PollForSlaveReady(bus, addr, ms);
}
hal_status_t HAL_I2C_MASTER_Receive(hal_i2c_handle_t *bus, uint32_t addr, void *data, uint32_t len, uint32_t ms) {
    assert(data && len);
    return HAL_I2C_MASTER_PollForSlaveReady(bus, addr, ms);
}
hal_status_t HAL_GPIO_Init(hal_gpio_t port, uint32_t pins, const hal_gpio_config_t *cfg) {
    assert(cfg->mode == HAL_GPIO_MODE_OUTPUT && cfg->init_state == HAL_GPIO_PIN_RESET);
    if (fail_gpio)
        return HAL_ERROR;
    configured[port] |= pins;
    return HAL_OK;
}
void HAL_GPIO_WritePin(hal_gpio_t port, uint32_t pins, hal_gpio_pin_state_t state) {
    if (state)
        outputs[port] |= pins;
    else
        outputs[port] &= ~pins;

    /* Check each intermediate write, including valves split across ports. */
    assert(!((outputs[HAL_GPIOA] & HAL_GPIO_PIN_7) && (outputs[HAL_GPIOB] & HAL_GPIO_PIN_0)));
    assert(!((outputs[HAL_GPIOB] & HAL_GPIO_PIN_1) && (outputs[HAL_GPIOB] & HAL_GPIO_PIN_2)));
    assert(!((outputs[HAL_GPIOB] & HAL_GPIO_PIN_3) && (outputs[HAL_GPIOA] & HAL_GPIO_PIN_15)));
    assert(!((outputs[HAL_GPIOB] & HAL_GPIO_PIN_15) && (outputs[HAL_GPIOB] & HAL_GPIO_PIN_14)));
    assert(!((outputs[HAL_GPIOB] & HAL_GPIO_PIN_13) && (outputs[HAL_GPIOB] & HAL_GPIO_PIN_12)));
}
void HAL_GPIO_TogglePin(hal_gpio_t port, uint32_t pins) {
    outputs[port] ^= pins;
}

hal_status_t HAL_TIM_OC_StartChannel(hal_tim_handle_t *timer, hal_tim_channel_t channel) {
    timer->started |= 1U << channel;
    return HAL_OK;
}
hal_status_t HAL_TIM_OC_SetCompareUnitPulse(hal_tim_handle_t *timer, hal_tim_oc_compare_unit_t unit, uint32_t pulse) {
    timer->compare[unit] = pulse;
    return HAL_OK;
}
hal_status_t HAL_TIM_BREAK_EnableMainOutput(hal_tim_handle_t *timer) {
    timer->enabled = true;
    return HAL_OK;
}
hal_status_t HAL_TIM_BREAK_DisableMainOutput(hal_tim_handle_t *timer) {
    timer->enabled = false;
    return HAL_OK;
}
hal_status_t HAL_TIM_Start(hal_tim_handle_t *timer) {
    assert(timer->started == 15U);
    return HAL_OK;
}
hal_status_t HAL_TIM_StartDMABurst(hal_tim_handle_t *timer, unsigned direction, const uint8_t *data, uint32_t size) {
    assert(direction == HAL_TIM_DMABURST_WRITE && size == sizeof(timer->burst));
    timer->starts++;
    if (timer->fail_start)
        return HAL_ERROR;
    memcpy(timer->burst, data, size);
    memcpy(timer->compare, data, sizeof(timer->compare));
    timer->hdma[0]->global_state = HAL_DMA_STATE_ACTIVE;
    return HAL_OK;
}
hal_status_t HAL_TIM_StopDMABurst(hal_tim_handle_t *timer) {
    assert(timer->hdma[0] != NULL);
    timer->stops++;
    timer->hdma[0]->global_state = HAL_DMA_STATE_IDLE;
    return HAL_OK;
}

static void setup(void) {
    memset(timers, 0, sizeof(timers));
    memset(dma, 0, sizeof(dma));
    for (unsigned i = 0; i < 2; ++i)
        timers[i].hdma[0] = &dma[i];
    bsp_init();
    assert(bsp_dshot_init());
}
static void check_cutoff(void) {
    assert(bsp_is_emergency_brake_tripped());
    assert(!timers[0].enabled);
    assert(bsp_solenoid_get() == 0U && !outputs[0] && !outputs[1]);
    for (unsigned i = 0; i < 2; ++i) {
        assert(timers[i].stops > 0);
        for (unsigned slot = 0; slot < 4; ++slot)
            assert(timers[i].compare[slot] == 0U);
    }
    bsp_solenoid_set(1U);
    assert(bsp_solenoid_get() == 0U);
    for (unsigned i = 0; i < 8; ++i)
        assert(bsp_pwm_get_us(i) == ROV_PWM_STOP_US);
}

int main(void) {
    setup();
    uint8_t byte = 0;
    assert(bsp_i2c_probe(0x76U) && bsp_i2c_write(0x76U, &byte, 1) && bsp_i2c_read(0x76U, &byte, 1));
    assert(bsp_i2c_mem_read(0x76U, 0x20U, &byte, 1U) == ROV_OK);
    assert(bsp_i2c_mem_read(0x77U, 0x20U, &byte, 1U) == ROV_ERROR);
    assert(bsp_i2c_mem_read(0x76U, 0x20U, NULL, 1U) == ROV_ERR_INVALID_ARG);
    assert(!bsp_i2c_read(0x77U, &byte, 1) && !bsp_i2c_write(0x76U, NULL, 1));
    assert(!bsp_i2c_read(0x76U, &byte, 0) && !bsp_i2c_probe(0x78U));

    /* SOL1A through SOL5B from docs/node2_control_board_pinout.md. */
    const unsigned pins[] = {7, 0, 1, 2, 3, 15, 15, 14, 13, 12};
    for (unsigned i = 0; i < ROV_NUM_SOLENOID_CHANNELS; ++i) {
        unsigned port = (i == 0 || i == 5) ? HAL_GPIOA : HAL_GPIOB;
        uint32_t pin = 1U << pins[i];
        bsp_solenoid_set(1U << i);
        assert((configured[port] & pin) && outputs[port] == pin && outputs[1 - port] == 0U);
        assert(bsp_solenoid_get() == (1U << i));
    }

    bsp_solenoid_set(0x02AAU);
    bsp_solenoid_set(0x0155U);
    assert(bsp_solenoid_get() == 0x0155U);
    bsp_solenoid_set(0x02AAU);
    assert(bsp_solenoid_get() == 0x02AAU);
    bsp_solenoid_set(0x0003U);
    assert(bsp_solenoid_get() == 0U && !outputs[0] && !outputs[1]);

    /* A distinct high bit per ESC checks every DMA slot and both reset rows. */
    for (unsigned ch = 0; ch < 8; ++ch)
        bsp_dshot_set_frame(ch, 0x8000U >> ch);
    tick++;
    bsp_watchdog_kick();
    assert(timers[0].starts == 0 && timers[1].starts == 0);
    assert(bsp_dshot_service());
    for (unsigned ch = 0; ch < 8; ++ch) {
        unsigned slot = ch < 4 ? 3 - ch : ch - 4;
        for (unsigned bit = 0; bit < 18; ++bit) {
            uint32_t expected = bit >= 16 ? 0U : bit == ch ? 360U : 180U;
            assert(timers[ch / 4].burst[4 * bit + slot] == expected);
        }
    }
    bsp_pwm_set_us(0, 1800U);
    bsp_emergency_brake_trip();
    check_cutoff();
    assert(bsp_emergency_brake_reset());
    assert(!bsp_is_emergency_brake_tripped());

    for (unsigned bank = 0; bank < 2; ++bank) {
        setup();
        timers[bank].fail_start = true;
        bsp_solenoid_set(1U);
        tick++;
        assert(!bsp_dshot_service());
        check_cutoff();
        assert(timers[1].starts == bank);
    }

    setup();
    tick++;
    assert(bsp_dshot_service());
    tick++;
    assert(bsp_dshot_service()); /* A burst can straddle one tick boundary. */
    assert(timers[0].starts == 1 && timers[1].starts == 1);
    tick++;
    assert(!bsp_dshot_service());
    check_cutoff();

    setup();
    HAL_TIM_ErrorCallback(&timers[1]);
    assert(!bsp_dshot_service());
    check_cutoff();

    setup();
    timers[1].hdma[0] = NULL;
    assert(!bsp_dshot_init());
    bsp_emergency_brake_trip();
    assert(!bsp_emergency_brake_reset());
    assert(bsp_is_emergency_brake_tripped());

    timers[1].hdma[0] = &dma[1];
    fail_gpio = true;
    bsp_init();
    assert(bsp_is_emergency_brake_tripped());
    assert(!bsp_dshot_init());
    return 0;
}
