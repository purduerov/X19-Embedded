/* Minimal HAL2 interface for the real C542 Node 2 platform sources. */
#ifndef X19_TEST_C542_HAL_H
#define X19_TEST_C542_HAL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum { HAL_OK, HAL_ERROR } hal_status_t;
/* Only the interfaces called by the generated mx_system.c startup path. */
#define __WEAK
#define HAL_ICACHE_IT_NONE 0U
typedef struct {
    unsigned instance;
} hal_icache_handle_t, hal_fdcan_handle_t;
hal_status_t HAL_Init(void);
hal_status_t HAL_ICACHE_Start(hal_icache_handle_t *cache, uint32_t interrupts);
void HAL_IncTick(void);
void HAL_CORTEX_SYSTICK_IRQHandler(void);

typedef enum { HAL_GPIOA, HAL_GPIOB } hal_gpio_t;
typedef enum { HAL_GPIO_PIN_RESET, HAL_GPIO_PIN_SET } hal_gpio_pin_state_t;
enum { HAL_GPIO_MODE_OUTPUT, HAL_GPIO_OUTPUT_PUSHPULL, HAL_GPIO_PULL_NO, HAL_GPIO_SPEED_FREQ_LOW };
typedef struct {
    unsigned mode, output_type, pull, speed, init_state;
} hal_gpio_config_t;
#define HAL_GPIO_PIN_0  (1U << 0U)
#define HAL_GPIO_PIN_1  (1U << 1U)
#define HAL_GPIO_PIN_2  (1U << 2U)
#define HAL_GPIO_PIN_3  (1U << 3U)
#define HAL_GPIO_PIN_7  (1U << 7U)
#define HAL_GPIO_PIN_9  (1U << 9U)
#define HAL_GPIO_PIN_12 (1U << 12U)
#define HAL_GPIO_PIN_13 (1U << 13U)
#define HAL_GPIO_PIN_14 (1U << 14U)
#define HAL_GPIO_PIN_15 (1U << 15U)

#define HAL_RCC_GPIOA_EnableClock() ((void)0)
#define HAL_RCC_GPIOB_EnableClock() ((void)0)
hal_status_t HAL_GPIO_Init(hal_gpio_t port, uint32_t pins, const hal_gpio_config_t *config);
void HAL_GPIO_WritePin(hal_gpio_t port, uint32_t pins, hal_gpio_pin_state_t state);
void HAL_GPIO_TogglePin(hal_gpio_t port, uint32_t pins);
uint32_t HAL_GetTick(void);
void HAL_Delay(uint32_t ms);

typedef struct {
    uint32_t address;
} hal_i2c_handle_t;
#define HAL_I2C_MEM_ADDR_8BIT 1U
hal_status_t HAL_I2C_MASTER_MemRead(hal_i2c_handle_t *bus, uint32_t addr, uint32_t reg, uint32_t size, void *data,
                                    uint32_t len, uint32_t ms);
hal_status_t HAL_I2C_MASTER_Transmit(hal_i2c_handle_t *bus, uint32_t addr, const void *data, uint32_t len, uint32_t ms);
hal_status_t HAL_I2C_MASTER_Receive(hal_i2c_handle_t *bus, uint32_t addr, void *data, uint32_t len, uint32_t ms);
hal_status_t HAL_I2C_MASTER_PollForSlaveReady(hal_i2c_handle_t *bus, uint32_t addr, uint32_t ms);

typedef enum { HAL_TIM_CHANNEL_1, HAL_TIM_CHANNEL_2, HAL_TIM_CHANNEL_3, HAL_TIM_CHANNEL_4 } hal_tim_channel_t;
typedef enum {
    HAL_TIM_OC_COMPARE_UNIT_1,
    HAL_TIM_OC_COMPARE_UNIT_2,
    HAL_TIM_OC_COMPARE_UNIT_3,
    HAL_TIM_OC_COMPARE_UNIT_4
} hal_tim_oc_compare_unit_t;
enum { HAL_TIM_DMA_ID_UPD = 0, HAL_TIM_DMABURST_WRITE };
typedef enum { HAL_DMA_STATE_IDLE, HAL_DMA_STATE_ACTIVE, HAL_DMA_STATE_ABORT } hal_dma_state_t;
typedef struct {
    hal_dma_state_t global_state;
} hal_dma_handle_t;
typedef struct {
    hal_dma_handle_t *hdma[1];
    uint32_t compare[4], burst[18 * 4];
    unsigned started, starts, stops;
    bool enabled, fail_start;
} hal_tim_handle_t;

hal_status_t HAL_TIM_OC_StartChannel(hal_tim_handle_t *timer, hal_tim_channel_t channel);
hal_status_t HAL_TIM_OC_SetCompareUnitPulse(hal_tim_handle_t *timer, hal_tim_oc_compare_unit_t unit, uint32_t pulse);
hal_status_t HAL_TIM_BREAK_EnableMainOutput(hal_tim_handle_t *timer);
hal_status_t HAL_TIM_BREAK_DisableMainOutput(hal_tim_handle_t *timer);
hal_status_t HAL_TIM_Start(hal_tim_handle_t *timer);
hal_status_t HAL_TIM_StartDMABurst(hal_tim_handle_t *timer, unsigned direction, const uint8_t *data, uint32_t size);
hal_status_t HAL_TIM_StopDMABurst(hal_tim_handle_t *timer);
void HAL_TIM_ErrorCallback(hal_tim_handle_t *timer);

#endif
