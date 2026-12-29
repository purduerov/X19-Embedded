/**
 * @file bme280.c
 * @brief Bosch BME280 Environmental Sensor Driver Implementation.
 * @organization Purdue ROV
 */

#include "bme280.h"

#include <stdbool.h>
#include <string.h>

/* BME280 register map */
#define BME280_CHIP_ID 0x60u

#define BME280_REG_CALIB00   0x88u
#define BME280_REG_CHIP_ID   0xD0u
#define BME280_REG_CALIB26   0xE1u
#define BME280_REG_CTRL_HUM  0xF2u
#define BME280_REG_CTRL_MEAS 0xF4u
#define BME280_REG_CONFIG    0xF5u
#define BME280_REG_DATA      0xF7u

/*
 * The raw value every measurement register reads as before a conversion
 * completes.  See the staleness check in bme280_read_all().
 */
#define BME280_RAW_SENTINEL     0x80000
#define BME280_RAW_HUM_SENTINEL 0x8000

static rov_status_t bme280_check_id(bme280_dev_t *dev) {
    uint8_t id = 0;

    rov_status_t status = rov_i2c_mem_read(dev->bus, dev->i2c_addr, BME280_REG_CHIP_ID, &id, 1);

    if (status != ROV_OK) {
        return status;
    }

    if (id != BME280_CHIP_ID) {
        return ROV_ERROR;
    }

    return ROV_OK;
}

static uint16_t read_u16_le(const uint8_t *p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static int16_t read_s16_le(const uint8_t *p) {
    return (int16_t)read_u16_le(p);
}

static rov_status_t bme280_read_calibration(bme280_dev_t *dev) {
    uint8_t calib1[26];
    uint8_t calib2[7];
    rov_status_t status;

    status = rov_i2c_mem_read(dev->bus, dev->i2c_addr, BME280_REG_CALIB00, calib1, sizeof(calib1));

    if (status != ROV_OK) {
        return status;
    }

    /*
     * Temperature calibration coefficients.
     */
    dev->calib.dig_T1 = read_u16_le(&calib1[0]);
    dev->calib.dig_T2 = read_s16_le(&calib1[2]);
    dev->calib.dig_T3 = read_s16_le(&calib1[4]);

    /*
     * Pressure calibration coefficients.
     */
    dev->calib.dig_P1 = read_u16_le(&calib1[6]);
    dev->calib.dig_P2 = read_s16_le(&calib1[8]);
    dev->calib.dig_P3 = read_s16_le(&calib1[10]);
    dev->calib.dig_P4 = read_s16_le(&calib1[12]);
    dev->calib.dig_P5 = read_s16_le(&calib1[14]);
    dev->calib.dig_P6 = read_s16_le(&calib1[16]);
    dev->calib.dig_P7 = read_s16_le(&calib1[18]);
    dev->calib.dig_P8 = read_s16_le(&calib1[20]);
    dev->calib.dig_P9 = read_s16_le(&calib1[22]);

    /*
     * H1 is stored at register 0xA1.
     * Since calib1 begins at 0x88, 0xA1 corresponds to index 25.
     */
    dev->calib.dig_H1 = calib1[25];

    /*
     * Read the remaining humidity calibration coefficients.
     */
    status = rov_i2c_mem_read(dev->bus, dev->i2c_addr, BME280_REG_CALIB26, calib2, sizeof(calib2));

    if (status != ROV_OK) {
        return status;
    }

    dev->calib.dig_H2 = read_s16_le(&calib2[0]);
    dev->calib.dig_H3 = calib2[2];

    /*
     * H4 and H5 are signed 12-bit values whose bits are split
     * across registers E4, E5, and E6.
     */
    dev->calib.dig_H4 = (int16_t)((int8_t)calib2[3] * 16 + (calib2[4] & 0x0F));
    dev->calib.dig_H5 = (int16_t)((int8_t)calib2[5] * 16 + (calib2[4] >> 4));

    dev->calib.dig_H6 = (int8_t)calib2[6];

    /*
     * These coefficients are required by the compensation formulas.
     */
    if (dev->calib.dig_T1 == 0u || dev->calib.dig_P1 == 0u) {
        return ROV_ERROR;
    }

    return ROV_OK;
}

static rov_status_t bme280_configure(bme280_dev_t *dev) {
    uint8_t value;
    rov_status_t status;

    /*
     * ctrl_hum:
     * humidity oversampling x1
     */
    value = 0x01u;

    status = rov_i2c_mem_write(dev->bus, dev->i2c_addr, BME280_REG_CTRL_HUM, &value, 1);

    if (status != ROV_OK) {
        return status;
    }

    /*
     * config:
     * standby time = 0.5 ms
     * IIR filter coefficient = 16
     */
    value = 0x10u;

    status = rov_i2c_mem_write(dev->bus, dev->i2c_addr, BME280_REG_CONFIG, &value, 1);

    if (status != ROV_OK) {
        return status;
    }

    /*
     * ctrl_meas:
     * temperature oversampling x2
     * pressure oversampling x16
     * normal mode
     *
     * ctrl_hum must be written before ctrl_meas because the
     * humidity configuration is latched when ctrl_meas is written.
     */
    value = 0x57u;

    status = rov_i2c_mem_write(dev->bus, dev->i2c_addr, BME280_REG_CTRL_MEAS, &value, 1);

    if (status != ROV_OK) {
        return status;
    }

    return ROV_OK;
}

rov_status_t bme280_init(bme280_dev_t *dev, const rov_i2c_bus_t *bus) {
    rov_status_t status;

    if (dev == NULL || bus == NULL) {
        return ROV_ERR_INVALID_ARG;
    }

    memset(dev, 0, sizeof(*dev));

    dev->bus = bus;

    /*
     * Try the primary BME280 I2C address first.
     */
    dev->i2c_addr = BME280_I2C_ADDR_PRIMARY;

    status = bme280_check_id(dev);

    /*
     * If no valid BME280 is found at 0x76, try 0x77.
     */
    if (status != ROV_OK) {
        dev->i2c_addr = BME280_I2C_ADDR_SECONDARY;

        status = bme280_check_id(dev);

        if (status != ROV_OK) {
            return status;
        }
    }

    /*
     * Read the factory calibration coefficients stored in the sensor.
     */
    status = bme280_read_calibration(dev);

    if (status != ROV_OK) {
        return status;
    }

    /*
     * Configure humidity, pressure, temperature, operating mode,
     * and filtering.
     */
    status = bme280_configure(dev);

    if (status != ROV_OK) {
        return status;
    }

    dev->initialized = true;

    return ROV_OK;
}

/* Bosch's intermediate temperature. With 20-bit ADC data and 16-bit trims,
 * the products need more than 32 bits, but each scaled term fits in 22. */
static int32_t bme280_compute_t_fine(const bme280_dev_t *dev, int32_t adc_t) {
    int64_t delta = (adc_t >> 4) - dev->calib.dig_T1;
    int64_t var1 = (((adc_t >> 3) - 2LL * dev->calib.dig_T1) * dev->calib.dig_T2) >> 11;
    int64_t var2 = (((delta * delta) >> 12) * dev->calib.dig_T3) >> 14;
    return (int32_t)(var1 + var2);
}

/*
 * Bosch 64-bit integer pressure compensation algorithm.
 *
 * Returns pressure in Q24.8 format in Pa.
 */
static uint32_t bme280_compensate_pressure(const bme280_dev_t *dev, int32_t adc_p, int32_t t_fine) {
    int64_t var1;
    int64_t var2;
    int64_t p;

    var1 = (int64_t)t_fine - 128000;

    var2 = var1 * var1 * (int64_t)dev->calib.dig_P6;

    /* Signed trim products can be negative. Scale by multiplication, since
     * left-shifting a negative operand is undefined in C. */
    var2 += var1 * dev->calib.dig_P5 * (INT64_C(1) << 17);
    var2 += dev->calib.dig_P4 * (INT64_C(1) << 35);
    var1 = ((var1 * var1 * dev->calib.dig_P3) >> 8) + var1 * dev->calib.dig_P2 * (INT64_C(1) << 12);

    /* A corrupt trim block can overflow the divisor or the numerator. */
    var1 += INT64_C(1) << 47;
    if (dev->calib.dig_P1 == 0u || var1 <= 0 || var1 > INT64_MAX / dev->calib.dig_P1) {
        return 0;
    }
    var1 = (var1 * dev->calib.dig_P1) >> 33;
    if (var1 == 0) {
        return 0;
    }

    p = ((INT64_C(1048576) - adc_p) << 31) - var2;
    if (p <= 0 || p > INT64_MAX / 3125) {
        return 0;
    }
    p = (p * 3125) / var1;
    /* Keep (p >> 13) below 2^24 so its square times signed P9 fits in int64_t. */
    if (p >= (INT64_C(1) << 37)) {
        return 0;
    }

    var1 = ((int64_t)dev->calib.dig_P9 * (p >> 13) * (p >> 13)) >> 25;

    var2 = ((int64_t)dev->calib.dig_P8 * p) >> 19;

    p = ((p + var1 + var2) >> 8) + dev->calib.dig_P7 * 16;

    return (p > 0 && p <= UINT32_MAX) ? (uint32_t)p : 0u;
}

/*
 * Bosch humidity compensation, from the datasheet's 64-bit float reference.
 *
 * This uses the normative 64-bit float algorithm from Section 4.2.3 of the
 * Bosch BME280 datasheet.
 *
 * Returns percent relative humidity, already clamped to [0, 100].
 */
static float bme280_compensate_humidity(bme280_dev_t *dev, int32_t adc_h) {
    double var_h;

    var_h = (double)dev->t_fine - 76800.0;

    var_h =
        ((double)adc_h - (((double)dev->calib.dig_H4 * 64.0) + (((double)dev->calib.dig_H5 / 16384.0) * var_h))) *
        (((double)dev->calib.dig_H2 / 65536.0) * (1.0 + (((double)dev->calib.dig_H6 / 67108864.0) * var_h *
                                                         (1.0 + (((double)dev->calib.dig_H3 / 67108864.0) * var_h)))));

    var_h = var_h * (1.0 - (((double)dev->calib.dig_H1 * var_h) / 524288.0));

    if (var_h > 100.0) {
        var_h = 100.0;
    }

    if (var_h < 0.0) {
        var_h = 0.0;
    }

    return (float)var_h;
}

rov_status_t bme280_read_all(bme280_dev_t *dev) {
    uint8_t data[8];
    rov_status_t status;
    int32_t adc_p;
    int32_t adc_t;
    int32_t adc_h;
    int32_t t_fine;
    uint32_t pressure_q24_8;

    if (dev == NULL) {
        return ROV_ERR_INVALID_ARG;
    }

    if (!dev->initialized) {
        return ROV_ERROR;
    }

    /*
     * Read all measurement registers in one transaction:
     *
     * F7-F9: pressure
     * FA-FC: temperature
     * FD-FE: humidity
     */
    status = rov_i2c_mem_read(dev->bus, dev->i2c_addr, BME280_REG_DATA, data, sizeof(data));

    if (status != ROV_OK) {
        return status;
    }

    /*
     * Pressure and temperature are stored as 20-bit values.
     * Humidity is stored as a 16-bit value.
     */
    adc_p = ((int32_t)data[0] << 12) | ((int32_t)data[1] << 4) | ((int32_t)data[2] >> 4);

    adc_t = ((int32_t)data[3] << 12) | ((int32_t)data[4] << 4) | ((int32_t)data[5] >> 4);

    adc_h = ((int32_t)data[6] << 8) | (int32_t)data[7];

    /*
     * A skipped conversion leaves every raw register at the power-on sentinel
     * 0x80000, and compensating that yields a plausible-looking but entirely
     * fictitious reading.  The first poll after bme280_init() always hits this,
     * because configuring oversampling starts a conversion that has not
     * finished yet -- so without this check the first telemetry frame after
     * boot carries garbage that the leak thresholds downstream would then
     * evaluate.
     *
     * Reporting an error leaves the caller's existing validity flag false for
     * this cycle, which is the path node1 already has for a sensor it could not
     * read.  Returning stale-but-valid numbers instead would let a leak
     * threshold be evaluated against a sample that was never taken.
     */
    if (adc_t == BME280_RAW_SENTINEL || adc_p == BME280_RAW_SENTINEL || adc_h == BME280_RAW_HUM_SENTINEL) {
        return ROV_ERROR;
    }

    /*
     * Temperature must be calculated first because it produces
     * t_fine, which pressure and humidity compensation require.
     */
    t_fine = bme280_compute_t_fine(dev, adc_t);
    pressure_q24_8 = bme280_compensate_pressure(dev, adc_p, t_fine);

    /*
     * The Bosch reference returns 0 from the pressure routine when its
     * intermediate divisor collapses, which for a 20-bit raw value means the
     * calibration is unusable rather than that the pressure is zero.  0 hPa is
     * not a reading a surface vessel can produce, so reporting it as a success
     * would hand a caller a number that looks measured and is not; fail
     * instead and let the caller keep its previous sample.
     */
    if (pressure_q24_8 == 0u) {
        return ROV_ERROR;
    }

    /*
     * Convert Bosch's integer output formats to the units used
     * by the rest of the ROV software.
     */
    dev->t_fine = t_fine;
    dev->temperature_c = (float)((t_fine * 5 + 128) >> 8) / 100.0f;

    dev->pressure_hpa = (float)pressure_q24_8 / 25600.0f;

    dev->humidity_pct = bme280_compensate_humidity(dev, adc_h);

    return ROV_OK;
}
