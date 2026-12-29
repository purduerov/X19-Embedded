/**
 * @file ms5837.c
 * @brief TE Connectivity MS5837-30BA Hydrostatic Pressure & Depth Driver Implementation.
 * @organization Purdue ROV
 */

#include "ms5837.h"
#include "bsp_time.h"
#include <math.h>
#include <stdbool.h>
#include <string.h>

#define MS5837_I2C_ADDR             0x76U
#define MS5837_CMD_RESET            0x1EU
#define MS5837_CMD_ADC_READ         0x00U
#define MS5837_CMD_CONVERT_D1       0x48U
#define MS5837_CMD_CONVERT_D2       0x58U
#define MS5837_CMD_PROM_BASE        0xA0U
#define MS5837_RESET_TIME_MS        10U
#define MS5837_RETRY_MS             5000U
#define MS5837_CONVERSION_TIME_MS   20U
#define MS5837_02BA_30BA_SEPARATION 37000U

#define MS5837_ATMOSPHERIC_MBAR 1013.25f
#define MS5837_GRAVITY_M_S2     9.80665f

static bool ms5837_write_command(const ms5837_dev_t *dev, uint8_t command) {
    return dev->bus->write(dev->bus->ctx, MS5837_I2C_ADDR, &command, 1U) == ROV_OK;
}

static bool ms5837_read_prom_word(const ms5837_dev_t *dev, uint8_t index, uint16_t *value) {
    uint8_t command = (uint8_t)(MS5837_CMD_PROM_BASE + (index * 2U));
    uint8_t data[2];

    if (!value) {
        return false;
    }

    if (rov_i2c_mem_read(dev->bus, MS5837_I2C_ADDR, command, data, sizeof(data)) != ROV_OK) {
        return false;
    }

    *value = (uint16_t)(((uint16_t)data[0] << 8U) | data[1]);

    return true;
}

static bool ms5837_read_adc(const ms5837_dev_t *dev, uint32_t *value) {
    uint8_t command = MS5837_CMD_ADC_READ;
    uint8_t data[3] = {0};

    if (!value) {
        return false;
    }

    if (rov_i2c_mem_read(dev->bus, MS5837_I2C_ADDR, command, data, sizeof(data)) != ROV_OK) {
        return false;
    }

    uint32_t adc = ((uint32_t)data[0] << 16U) | ((uint32_t)data[1] << 8U) | (uint32_t)data[2];
    if (adc == 0U) {
        return false;
    }

    *value = adc;

    return true;
}

static uint8_t ms5837_crc4(const uint16_t prom[8]) {
    uint16_t prom_copy[8];
    uint16_t remainder = 0U;

    memcpy(prom_copy, prom, sizeof(prom_copy));

    prom_copy[0] &= 0x0FFFU;
    prom_copy[7] = 0U;

    for (uint8_t cnt = 0U; cnt < 16U; cnt++) {
        if ((cnt & 1U) != 0U) {
            remainder ^= (uint16_t)(prom_copy[cnt >> 1U] & 0x00FFU);
        } else {
            remainder ^= (uint16_t)(prom_copy[cnt >> 1U] >> 8U);
        }

        for (uint8_t bit = 0U; bit < 8U; bit++) {
            if ((remainder & 0x8000U) != 0U) {
                remainder = (uint16_t)((remainder << 1U) ^ 0x3000U);
            } else {
                remainder <<= 1U;
            }
        }
    }

    return (uint8_t)((remainder >> 12U) & 0x0FU);
}

static void ms5837_calculate_depth(ms5837_dev_t *dev, float fluid_density_kg_m3) {
    float delta_p_pa = (dev->pressure_mbar * 100.0f) - (MS5837_ATMOSPHERIC_MBAR * 100.0f);

    if (delta_p_pa <= 0.0f) {
        dev->depth_meters = 0.0f;
        return;
    }

    if (dev->cached_fluid_density != fluid_density_kg_m3) {
        dev->cached_fluid_density = fluid_density_kg_m3;
        dev->inv_rho_g = 1.0f / (fluid_density_kg_m3 * MS5837_GRAVITY_M_S2);
    }

    dev->depth_meters = delta_p_pa * dev->inv_rho_g;
}

static inline int64_t ms5837_square(int32_t value) {
    return (int64_t)value * value;
}

/* OFF uses shifts 17/6 or 16/7, SENS uses 16/7 or 15/8. Each pair sums
 * to 23. A separate calculation limits 64-bit temporaries at -O0. */
static inline int64_t ms5837_coefficient(uint16_t base, uint16_t slope, int32_t d_t, unsigned int thermal_shift) {
    return ((int64_t)base << (23U - thermal_shift)) + (((int64_t)slope * d_t) >> thermal_shift);
}

static void ms5837_compensate(ms5837_dev_t *dev) {
    const uint16_t *c = dev->cal_coeffs;
    int32_t d_t = (int32_t)dev->raw_temperature - ((int32_t)c[5] << 8U);
    int32_t temperature = 2000 + (int32_t)(((int64_t)d_t * c[6]) >> 23U);
    int64_t offset = ms5837_coefficient(c[2], c[4], d_t, dev->is_model_02ba ? 6U : 7U);
    int64_t sensitivity = ms5837_coefficient(c[1], c[3], d_t, dev->is_model_02ba ? 7U : 8U);

    int64_t delta_sq = ms5837_square(temperature - 2000);
    int64_t d_t_sq = ms5837_square(d_t);

    if (dev->is_model_02ba) {
        if (temperature < 2000) {
            temperature -= (int32_t)((11LL * d_t_sq) >> 35U);
            offset -= (31LL * delta_sq) >> 3U;
            sensitivity -= (63LL * delta_sq) >> 5U;
        }
    } else if (temperature < 2000) {
        /* Test the first-order value before applying the cold correction. */
        if (temperature < -1500) {
            int64_t cold_sq = ms5837_square(temperature + 1500);
            offset -= 7LL * cold_sq;
            sensitivity -= 4LL * cold_sq;
        }
        temperature -= (int32_t)((3LL * d_t_sq) >> 33U);
        offset -= (3LL * delta_sq) >> 1U;
        sensitivity -= (5LL * delta_sq) >> 3U;
    } else {
        temperature -= (int32_t)((2LL * d_t_sq) >> 37U);
        offset -= delta_sq >> 4U;
    }

    int64_t pressure = (((int64_t)dev->raw_pressure * sensitivity) >> 21U) - offset;
    dev->temperature_c = (float)temperature / 100.0f;
    if (dev->is_model_02ba) {
        dev->pressure_mbar = (float)(int32_t)(pressure >> 15U) / 100.0f;
    } else {
        dev->pressure_mbar = (float)(int32_t)(pressure >> 13U) / 10.0f;
    }
}

static bool start_reset(ms5837_dev_t *dev) {
    dev->conversion_start_ms = time_get_ms();
    dev->prom_index = 0U;
    dev->state = MS5837_STATE_IDLE;
    if (!ms5837_write_command(dev, MS5837_CMD_RESET))
        return false;
    dev->state = MS5837_STATE_READ_PROM;
    return true;
}

static rov_status_t read_prom_step(ms5837_dev_t *dev) {
    uint8_t index = dev->prom_index;
    if (index >= 7U || !ms5837_read_prom_word(dev, index, &dev->cal_coeffs[index])) {
        dev->state = MS5837_STATE_IDLE;
        return ROV_ERROR;
    }
    if (++dev->prom_index < 7U)
        return ROV_BUSY;
    dev->state = MS5837_STATE_IDLE;

    bool prom_all_zero = true;
    for (uint8_t i = 0U; i < 7U; i++) {
        if (dev->cal_coeffs[i] != 0U) {
            prom_all_zero = false;
            break;
        }
    }

    if (prom_all_zero) {
        return ROV_ERR_CRC_MISMATCH;
    }

    uint8_t expected_crc = (uint8_t)(dev->cal_coeffs[0] >> 12U);
    uint8_t calculated_crc = ms5837_crc4(dev->cal_coeffs);

    if (expected_crc != calculated_crc) {
        return ROV_ERR_CRC_MISMATCH;
    }

    /* Auto-detect MS5837-02BA vs MS5837-30BA based on PROM Word 1 sensitivity */
    dev->is_model_02ba = (dev->cal_coeffs[1] > MS5837_02BA_30BA_SEPARATION);
    dev->initialized = true;

    return ROV_OK;
}

rov_status_t ms5837_init(ms5837_dev_t *dev, const rov_i2c_bus_t *bus) {
    if (!dev)
        return ROV_ERR_INVALID_ARG;
    memset(dev, 0, sizeof(*dev));
    if (!bus || !bus->write || !bus->read)
        return ROV_ERR_INVALID_ARG;
    dev->bus = bus;
    dev->cached_fluid_density = -1.0f;
    if (!start_reset(dev))
        return ROV_ERROR;

    /* Synchronous first bring-up before arming. Running retries below read
     * at most one PROM word per poll and never delay the actuator loop. */
    delay_ms(MS5837_RESET_TIME_MS);
    rov_status_t status;
    do {
        status = read_prom_step(dev);
    } while (status == ROV_BUSY);
    return status;
}

static rov_status_t retry_init(ms5837_dev_t *dev, uint32_t now) {
    uint32_t elapsed = now - dev->conversion_start_ms;
    if (dev->state != MS5837_STATE_READ_PROM) {
        if (!dev->bus || elapsed < MS5837_RETRY_MS || !start_reset(dev))
            return ROV_ERROR;
        return ROV_BUSY;
    }
    if (elapsed < MS5837_RESET_TIME_MS)
        return ROV_BUSY;
    rov_status_t status = read_prom_step(dev);
    /* A valid PROM is not yet a completed depth conversion. */
    return status == ROV_OK ? ROV_BUSY : status;
}

rov_status_t ms5837_read_pressure_depth(ms5837_dev_t *dev, float fluid_density_kg_m3) {
    if (!dev || !isfinite(fluid_density_kg_m3) || fluid_density_kg_m3 <= 0.0f) {
        return ROV_ERR_INVALID_ARG;
    }

    uint32_t now = time_get_ms();
    if (!dev->initialized)
        return retry_init(dev, now);

    switch (dev->state) {
    case MS5837_STATE_IDLE:
        if (!ms5837_write_command(dev, MS5837_CMD_CONVERT_D1)) {
            return ROV_ERROR;
        }

        dev->conversion_start_ms = now;
        dev->state = MS5837_STATE_WAIT_D1;
        return ROV_BUSY;

    case MS5837_STATE_WAIT_D1:
        if ((uint32_t)(now - dev->conversion_start_ms) < MS5837_CONVERSION_TIME_MS) {
            return ROV_BUSY;
        }

        if (!ms5837_read_adc(dev, &dev->raw_pressure)) {
            dev->state = MS5837_STATE_IDLE;
            return ROV_ERROR;
        }

        if (!ms5837_write_command(dev, MS5837_CMD_CONVERT_D2)) {
            dev->state = MS5837_STATE_IDLE;
            return ROV_ERROR;
        }

        dev->conversion_start_ms = now;
        dev->state = MS5837_STATE_WAIT_D2;
        return ROV_BUSY;

    case MS5837_STATE_WAIT_D2:
        if ((uint32_t)(now - dev->conversion_start_ms) < MS5837_CONVERSION_TIME_MS) {
            return ROV_BUSY;
        }

        if (!ms5837_read_adc(dev, &dev->raw_temperature)) {
            dev->state = MS5837_STATE_IDLE;
            return ROV_ERROR;
        }

        ms5837_compensate(dev);
        ms5837_calculate_depth(dev, fluid_density_kg_m3);

        dev->state = MS5837_STATE_IDLE;
        return ROV_OK;

    default:
        dev->state = MS5837_STATE_IDLE;
        return ROV_ERROR;
    }
}

rov_status_t ms5837_read_sync(ms5837_dev_t *dev, float fluid_density_kg_m3) {
    if (!dev || !isfinite(fluid_density_kg_m3) || fluid_density_kg_m3 <= 0.0f) {
        return ROV_ERR_INVALID_ARG;
    }

    if (!dev->initialized) {
        return ROV_ERROR;
    }

    /* 1. Request D1 (Pressure) conversion */
    if (!ms5837_write_command(dev, MS5837_CMD_CONVERT_D1)) {
        return ROV_ERROR;
    }
    delay_ms(MS5837_CONVERSION_TIME_MS);

    /* 2. Read D1 ADC result (24 bits) */
    if (!ms5837_read_adc(dev, &dev->raw_pressure)) {
        return ROV_ERROR;
    }

    /* 3. Request D2 (Temperature) conversion */
    if (!ms5837_write_command(dev, MS5837_CMD_CONVERT_D2)) {
        return ROV_ERROR;
    }
    delay_ms(MS5837_CONVERSION_TIME_MS);

    /* 4. Read D2 ADC result (24 bits) */
    if (!ms5837_read_adc(dev, &dev->raw_temperature)) {
        return ROV_ERROR;
    }

    /* 5. Compensate and calculate depth */
    ms5837_compensate(dev);
    ms5837_calculate_depth(dev, fluid_density_kg_m3);

    dev->state = MS5837_STATE_IDLE;
    return ROV_OK;
}
