#include <assert.h>
#include <setjmp.h>

static enum { NONE, TX_START, TX_TIMEOUT, RX_START, RX_ERROR, RX_TIMEOUT, RX_ABORT } fault;
#include "spin_hwtimer.c"

TIM_HandleTypeDef htim1;
static jmp_buf done;
static uint32_t tick;
static unsigned attempts;
static unsigned mode;

static void fake_gpio(const GPIO_InitTypeDef *pin) {
    assert(pin->Pin == GPIO_PIN_8);
    mode = pin->Mode;
}

static HAL_StatusTypeDef fake_start(DMA_HandleTypeDef *dma, unsigned count) {
    dma->enabled = true;
    if (dma == &tx) {
        ++attempts;
        assert(count == 18U && pulses[16] == 0 && pulses[17] == 0);
        return fault == TX_START ? HAL_ERROR : HAL_OK;
    }
    assert(dma == &rx && !tx.enabled && count == 24U);
    return fault == RX_START ? HAL_ERROR : HAL_OK;
}

uint32_t HAL_GetTick(void) {
    if (rx.enabled && fault != RX_TIMEOUT) {
        TIM1->CNT = 20400U;
    }
    return tick++;
}

spin_input_t spin_operator_input(void) {
    return tick < 100 || (tick >= 300 && tick < 400) ? SPIN_RELEASED : SPIN_HELD;
}

void bsp_watchdog_init(uint32_t timeout_ms) {
    assert(timeout_ms > 0);
}

void bsp_watchdog_kick(void) {
    if (tick > 600) {
        longjmp(done, 1);
    }
}

int main(void) {
    assert(spin_init());
    assert(spin_send(DSHOT_CMD_MOTOR_STOP));
    assert(invalid_replies == 1 && valid_replies == 0);
    for (fault = TX_START; fault <= RX_ABORT; ++fault) {
        attempts = 0;
        tick = 0;
        if (setjmp(done) == 0) {
            app_main();
        }
        assert(attempts == 1 && mode == GPIO_MODE_INPUT);
        assert(!tx.enabled && !rx.enabled);
        assert(!timer.DIER && !timer.BDTR && !timer.CCER && !timer.CR1);
        assert(invalid_replies == 1 && valid_replies == 0);
    }
    return 0;
}
