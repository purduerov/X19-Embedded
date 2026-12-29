/**
 * @file platform_i2c.c
 * @brief NUCLEO-F411 platform I2C driver (PB8:SCL, PB9:SDA).
 */

#include "bsp.h"
#if defined(STM32F446xx)
#include "can.h"
#endif
#include "rov_i2c_recovery.h"
#include "stm32f4xx_hal.h"
#include <string.h>

static bool i2c_ready;

static bool can_owns_pins(void) {
#if defined(STM32F446xx)
    return hcan1.Instance == CAN1;
#else
    return false;
#endif
}

static inline void i2c_delay(void) {
    /* ~5 us delay per half-clock @ 180 MHz / 100 MHz for standard ~100 kHz I2C */
    for (volatile int i = 0; i < 300; i++) {
        __NOP();
    }
}

static inline void i2c_scl(bool high) {
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_8, high ? GPIO_PIN_SET : GPIO_PIN_RESET);
    i2c_delay();
}

static inline void i2c_sda(bool high) {
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_9, high ? GPIO_PIN_SET : GPIO_PIN_RESET);
    i2c_delay();
}

static inline bool i2c_read_scl(void) {
    return (HAL_GPIO_ReadPin(GPIOB, GPIO_PIN_8) == GPIO_PIN_SET);
}

static inline bool i2c_read_sda(void) {
    return (HAL_GPIO_ReadPin(GPIOB, GPIO_PIN_9) == GPIO_PIN_SET);
}

static void recovery_delay_us(uint32_t us) {
    for (uint32_t elapsed = 0; elapsed < us; elapsed += 5U) {
        i2c_delay();
    }
}

void bsp_i2c_init(void) {
    /* CAN1 on the F446 owns both pins from MX_CAN1_Init onwards. */
    i2c_ready = false;
    if (can_owns_pins()) {
        return;
    }
    __HAL_RCC_GPIOB_CLK_ENABLE();

    GPIO_InitTypeDef GPIO_InitStruct = {0};
    GPIO_InitStruct.Pin = GPIO_PIN_8 | GPIO_PIN_9;
    GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_OD;
    GPIO_InitStruct.Pull = GPIO_PULLUP;
    GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
    HAL_GPIO_Init(GPIOB, &GPIO_InitStruct);

    /* Idle bus: SCL and SDA high */
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_8, GPIO_PIN_SET);
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_9, GPIO_PIN_SET);

    i2c_ready = rov_i2c_recover_bus(i2c_scl, i2c_read_sda, i2c_sda, recovery_delay_us) == ROV_OK;
}

bool bsp_i2c_probe(uint8_t addr) {
    if (!i2c_ready || can_owns_pins()) {
        return false;
    }
    /* Bus idle verification: both lines MUST be HIGH before generating START.
     * If SDA or SCL is already LOW, either:
     * 1) No pull-up resistor is present (lines floating low).
     * 2) Wire is shorted to GND.
     * 3) A slave device is hung holding the bus low.
     * In all cases, an active-low ACK cannot be reliably detected. */
    i2c_sda(true);
    i2c_scl(true);
    if (!i2c_read_sda() || !i2c_read_scl()) {
        return false;
    }

    /* START condition */
    i2c_sda(false);
    i2c_scl(false);

    /* Send 7-bit address + Write bit (0) */
    uint8_t byte = (uint8_t)(addr << 1);
    for (int i = 7; i >= 0; i--) {
        i2c_sda((byte >> i) & 1);
        i2c_scl(true);
        i2c_scl(false);
    }

    /* Release SDA and read ACK (LOW = ACK) */
    i2c_sda(true);
    i2c_scl(true);
    bool ack = !i2c_read_sda();
    i2c_scl(false);

    /* STOP condition */
    i2c_sda(false);
    i2c_scl(true);
    i2c_sda(true);

    return ack;
}

static bool i2c_write(uint8_t addr, const uint8_t *data, uint16_t len, bool stop) {
    if (!i2c_ready || can_owns_pins()) {
        return false;
    }
    if (!data && len > 0)
        return false;

    /* START */
    i2c_sda(true);
    i2c_scl(true);
    i2c_sda(false);
    i2c_scl(false);

    /* Address + Write */
    uint8_t byte = (uint8_t)(addr << 1);
    for (int i = 7; i >= 0; i--) {
        i2c_sda((byte >> i) & 1);
        i2c_scl(true);
        i2c_scl(false);
    }
    i2c_sda(true);
    i2c_scl(true);
    bool ack = !i2c_read_sda();
    i2c_scl(false);
    if (!ack) {
        i2c_sda(false);
        i2c_scl(true);
        i2c_sda(true);
        return false;
    }

    for (uint16_t b = 0; b < len; b++) {
        byte = data[b];
        for (int i = 7; i >= 0; i--) {
            i2c_sda((byte >> i) & 1);
            i2c_scl(true);
            i2c_scl(false);
        }
        i2c_sda(true);
        i2c_scl(true);
        ack = !i2c_read_sda();
        i2c_scl(false);
        if (!ack) {
            i2c_sda(false);
            i2c_scl(true);
            i2c_sda(true);
            return false;
        }
    }

    /* After the ACK, SCL is low and SDA released. The read can issue
     * its repeated START directly when no STOP is requested. */
    if (stop) {
        i2c_sda(false);
        i2c_scl(true);
        i2c_sda(true);
    }
    return true;
}

bool bsp_i2c_write(uint8_t addr, const uint8_t *data, uint16_t len) {
    return i2c_write(addr, data, len, true);
}

bool bsp_i2c_read(uint8_t addr, uint8_t *data, uint16_t len) {
    if (!i2c_ready || can_owns_pins()) {
        return false;
    }
    if (!data && len > 0)
        return false;

    /* START */
    i2c_sda(true);
    i2c_scl(true);
    i2c_sda(false);
    i2c_scl(false);

    /* Address + Read */
    uint8_t byte = (uint8_t)((addr << 1) | 0x01);
    for (int i = 7; i >= 0; i--) {
        i2c_sda((byte >> i) & 1);
        i2c_scl(true);
        i2c_scl(false);
    }
    i2c_sda(true);
    i2c_scl(true);
    bool ack = !i2c_read_sda();
    i2c_scl(false);
    if (!ack) {
        i2c_sda(false);
        i2c_scl(true);
        i2c_sda(true);
        return false;
    }

    for (uint16_t b = 0; b < len; b++) {
        uint8_t received = 0;
        i2c_sda(true);
        for (int i = 7; i >= 0; i--) {
            i2c_scl(true);
            if (i2c_read_sda()) {
                received |= (uint8_t)(1 << i);
            }
            i2c_scl(false);
        }
        data[b] = received;

        if (b + 1 < len) {
            i2c_sda(false); /* ACK */
        } else {
            i2c_sda(true); /* NACK on last */
        }
        i2c_scl(true);
        i2c_scl(false);
    }

    /* STOP */
    i2c_sda(false);
    i2c_scl(true);
    i2c_sda(true);
    return true;
}

rov_status_t bsp_i2c_mem_read(uint8_t addr, uint8_t reg, uint8_t *data, uint16_t len) {
    if (data == NULL || len == 0U) {
        return ROV_ERR_INVALID_ARG;
    }

    if (!i2c_write(addr, &reg, 1U, false)) {
        return ROV_ERROR;
    }

    if (!bsp_i2c_read(addr, data, len)) {
        return ROV_ERROR;
    }

    return ROV_OK;
}

rov_status_t bsp_i2c_mem_write(uint8_t addr, uint8_t reg, const uint8_t *data, uint16_t len) {
    if (data == NULL || len == 0U || len > 32U) {
        return ROV_ERR_INVALID_ARG;
    }

    uint8_t tx_data[33];
    tx_data[0] = reg;
    memcpy(&tx_data[1], data, len);

    if (!bsp_i2c_write(addr, tx_data, (uint16_t)(len + 1U))) {
        return ROV_ERROR;
    }

    return ROV_OK;
}
