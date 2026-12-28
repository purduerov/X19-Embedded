/** Single PA8 TIM1/DMA example. Requires an external pull-up and isolated bench. */
#include "spin_bench.h"
#include "spin_reply.h"

extern TIM_HandleTypeDef htim1;
static DMA_HandleTypeDef tx;
static DMA_HandleTypeDef rx;
static uint16_t pulses[18];
static uint16_t timestamps[24];
static volatile uint16_t last_reply;
static volatile uint32_t valid_replies;
static volatile uint32_t invalid_replies;

static bool spin_init(void) {
    if (HAL_RCC_GetPCLK2Freq() != 170000000U) {
        return false;
    }
    __HAL_RCC_DMAMUX1_CLK_ENABLE();
    __HAL_RCC_DMA1_CLK_ENABLE();
    __HAL_RCC_TIM1_FORCE_RESET();
    __HAL_RCC_TIM1_RELEASE_RESET();

    htim1.Init.Prescaler = 0;
    htim1.Init.Period = 566U;
    htim1.Init.AutoReloadPreload = TIM_AUTORELOAD_PRELOAD_DISABLE;
    TIM_OC_InitTypeDef output = {
        .OCMode = TIM_OCMODE_PWM1, .OCPolarity = TIM_OCPOLARITY_LOW, .OCIdleState = TIM_OCIDLESTATE_SET};
    TIM_IC_InitTypeDef capture = {
        .ICPolarity = TIM_ICPOLARITY_BOTHEDGE, .ICSelection = TIM_ICSELECTION_INDIRECTTI, .ICFilter = 8U};
    if (HAL_TIM_PWM_Init(&htim1) != HAL_OK || HAL_TIM_PWM_ConfigChannel(&htim1, &output, TIM_CHANNEL_1) != HAL_OK ||
        HAL_TIM_IC_ConfigChannel(&htim1, &capture, TIM_CHANNEL_2) != HAL_OK) {
        return false;
    }

    tx.Instance = DMA1_Channel1;
    tx.Init.Request = DMA_REQUEST_TIM1_UP;
    tx.Init.Direction = DMA_MEMORY_TO_PERIPH;
    tx.Init.MemInc = DMA_MINC_ENABLE;
    tx.Init.PeriphDataAlignment = DMA_PDATAALIGN_HALFWORD;
    tx.Init.MemDataAlignment = DMA_MDATAALIGN_HALFWORD;
    tx.Init.Priority = DMA_PRIORITY_HIGH;
    rx.Instance = DMA1_Channel2;
    rx.Init = tx.Init;
    rx.Init.Request = DMA_REQUEST_TIM1_CH2;
    rx.Init.Direction = DMA_PERIPH_TO_MEMORY;
    if (HAL_DMA_Init(&tx) != HAL_OK || HAL_DMA_Init(&rx) != HAL_OK) {
        return false;
    }
    GPIO_InitTypeDef pin = {.Pin = GPIO_PIN_8,
                            .Mode = GPIO_MODE_AF_OD,
                            .Pull = GPIO_PULLUP,
                            .Speed = GPIO_SPEED_FREQ_VERY_HIGH,
                            .Alternate = GPIO_AF6_TIM1};
    HAL_GPIO_Init(GPIOA, &pin);
    return true;
}

static void stop_timer(void) {
    TIM1->DIER = 0;
    TIM1->BDTR &= ~TIM_BDTR_MOE;
    TIM1->CCER &= ~(TIM_CCER_CC1E | TIM_CCER_CC2E);
    TIM1->CR1 &= ~TIM_CR1_CEN;
    __HAL_DMA_DISABLE(&tx);
    __HAL_DMA_DISABLE(&rx);
}

static bool spin_send(uint16_t value) {
    uint16_t packet = dshot_prepare_packet(value, false, true);
    for (unsigned i = 0; i < 16U; ++i) {
        pulses[i] = (packet & (0x8000U >> i)) ? 425U : 213U;
    }
    /* Update DMA writes the preload register. Two trailing zeroes ensure
     * that the final data bit has finished and idle is active on completion. */
    TIM1->ARR = 566U;
    TIM1->CCR1 = 0;
    TIM1->EGR = TIM_EGR_UG;
    TIM1->SR = 0;
    if (HAL_DMA_Start(&tx, (uint32_t)(uintptr_t)pulses, (uint32_t)(uintptr_t)&TIM1->CCR1, 18U) != HAL_OK) {
        stop_timer();
        return false;
    }
    TIM1->DIER = TIM_DIER_UDE;
    TIM1->CCER |= TIM_CCER_CC1E;
    TIM1->BDTR |= TIM_BDTR_MOE;
    TIM1->CR1 |= TIM_CR1_CEN;
    HAL_StatusTypeDef sent = HAL_DMA_PollForTransfer(&tx, HAL_DMA_FULL_TRANSFER, 1U);
    stop_timer();
    if (sent != HAL_OK) {
        return false;
    }

    /* Capture only the reply on the same pin. Polling keeps old DMA interrupts
     * from starting another capture after an error or reusing stale timestamps. */
    TIM1->ARR = UINT16_MAX;
    TIM1->CNT = 0;
    TIM1->SR = 0;
    if (HAL_DMA_Start(&rx, (uint32_t)(uintptr_t)&TIM1->CCR2, (uint32_t)(uintptr_t)timestamps, 24U) != HAL_OK) {
        stop_timer();
        return false;
    }
    TIM1->DIER = TIM_DIER_CC2DE;
    TIM1->CCER |= TIM_CCER_CC2E;
    TIM1->CR1 |= TIM_CR1_CEN;
    uint32_t start = HAL_GetTick();
    while (TIM1->CNT < 20400U) { /* 120 us, including turnaround */
        if (HAL_GetTick() - start > 1U) {
            stop_timer();
            return false;
        }
    }
    stop_timer();
    bool error = __HAL_DMA_GET_FLAG(&rx, DMA_FLAG_TE2) != 0U;
    uint32_t remaining = __HAL_DMA_GET_COUNTER(&rx);
    if (HAL_DMA_Abort(&rx) != HAL_OK || error || remaining > 24U) {
        return false;
    }
    uint16_t frame;
    if (!(TIM1->SR & TIM_SR_CC2OF) && spin_decode_reply(timestamps, (uint16_t)(24U - remaining), &frame)) {
        last_reply = frame;
        valid_replies++;
    } else {
        last_reply = 0;
        invalid_replies++;
    }
    return true;
}

void app_main(void) {
    spin_bench_run(spin_init, spin_send);
}
