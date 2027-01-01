#pragma once

#include <stdbool.h>
#include <stdint.h>

typedef enum { HAL_OK, HAL_ERROR, HAL_TIMEOUT } HAL_StatusTypeDef;
typedef struct {
    uint32_t Pin, Mode, Pull, Speed, Alternate;
} GPIO_InitTypeDef;
typedef struct {
    uint32_t OCMode, OCPolarity, OCIdleState;
} TIM_OC_InitTypeDef;
typedef struct {
    uint32_t ICPolarity, ICSelection, ICFilter;
} TIM_IC_InitTypeDef;
typedef struct {
    struct {
        uint32_t Prescaler, Period, AutoReloadPreload;
    } Init;
} TIM_HandleTypeDef;
typedef struct {
    unsigned Instance;
    struct {
        uint32_t Request, Direction, MemInc, PeriphDataAlignment, MemDataAlignment, Priority;
    } Init;
    bool enabled;
} DMA_HandleTypeDef;

static struct {
    uint32_t DIER, BDTR, CCER, CR1, ARR, CCR1, CCR2, EGR, SR, CNT;
} timer;
#define TIM1 (&timer)
enum {
    GPIOA,
    GPIO_PIN_8,
    GPIO_MODE_INPUT,
    GPIO_MODE_AF_OD,
    GPIO_NOPULL,
    GPIO_PULLUP,
    GPIO_SPEED_FREQ_VERY_HIGH,
    GPIO_AF6_TIM1,
    TIM_AUTORELOAD_PRELOAD_DISABLE,
    TIM_OCMODE_PWM1,
    TIM_OCPOLARITY_LOW,
    TIM_OCIDLESTATE_SET,
    TIM_ICPOLARITY_BOTHEDGE,
    TIM_ICSELECTION_INDIRECTTI,
    TIM_CHANNEL_1,
    TIM_CHANNEL_2,
    DMA1_Channel1,
    DMA1_Channel2,
    DMA_REQUEST_TIM1_UP,
    DMA_MEMORY_TO_PERIPH,
    DMA_MINC_ENABLE,
    DMA_PDATAALIGN_HALFWORD,
    DMA_MDATAALIGN_HALFWORD,
    DMA_PRIORITY_HIGH,
    DMA_REQUEST_TIM1_CH2,
    DMA_PERIPH_TO_MEMORY,
    DMA_FLAG_TE2,
    HAL_DMA_FULL_TRANSFER,
    TIM_BDTR_MOE = 1,
    TIM_CCER_CC1E = 1,
    TIM_CCER_CC2E = 2,
    TIM_CR1_CEN = 1,
    TIM_EGR_UG = 1,
    TIM_DIER_UDE = 1,
    TIM_DIER_CC2DE = 2,
    TIM_SR_CC2OF = 4
};
#define HAL_RCC_GetPCLK2Freq()                     170000000U
#define __HAL_RCC_DMAMUX1_CLK_ENABLE()             ((void)0)
#define __HAL_RCC_DMA1_CLK_ENABLE()                ((void)0)
#define __HAL_RCC_TIM1_FORCE_RESET()               ((void)0)
#define __HAL_RCC_TIM1_RELEASE_RESET()             ((void)0)
#define HAL_TIM_PWM_Init(h)                        HAL_OK
#define HAL_TIM_PWM_ConfigChannel(h, c, n)         ((void)(c), HAL_OK)
#define HAL_TIM_IC_ConfigChannel(h, c, n)          ((void)(c), HAL_OK)
#define HAL_DMA_Init(h)                            HAL_OK
#define __HAL_DMA_DISABLE(h)                       ((h)->enabled = false)
#define __HAL_DMA_GET_FLAG(h, f)                   (fault == RX_ERROR)
#define __HAL_DMA_GET_COUNTER(h)                   24U
#define HAL_DMA_Abort(h)                           (fault == RX_ABORT ? HAL_ERROR : HAL_OK)
#define HAL_DMA_PollForTransfer(h, level, timeout) (fault == TX_TIMEOUT ? HAL_TIMEOUT : HAL_OK)
#define HAL_DMA_Start(h, src, dst, count)          fake_start(h, count)
#define HAL_GPIO_Init(port, pin)                   fake_gpio(pin)
uint32_t HAL_GetTick(void);
static HAL_StatusTypeDef fake_start(DMA_HandleTypeDef *dma, unsigned count);
static void fake_gpio(const GPIO_InitTypeDef *pin);
