/**
 * @file mock_sensors.c
 * @brief Synthetic Sensor Injection Implementation.
 * @organization Purdue ROV
 */

#include "mock_sensors.h"
#include "rov_parameters.h"
#include <math.h>
#include <string.h>

static struct {
    uint8_t command, conversion;
    uint32_t conversion_ms;
    float pressure_mbar;
    float temp_c;
    bool valid;
} g_mock_ms5837;

static struct {
    imu_data_t data;
    bool valid;
} g_mock_imu;

static struct {
    float v_in;
    float v_out;
    float i_out;
    float temp_c;
    uint16_t status;
    bool valid;
} g_mock_bricks[ROV_NUM_12V_BRICKS];

void mock_sensors_reset(void) {
    memset(&g_mock_ms5837, 0, sizeof(g_mock_ms5837));
    /* Nominal atmospheric defaults */
    g_mock_ms5837.pressure_mbar = 1013.25f;
    g_mock_ms5837.temp_c = 18.0f;
    g_mock_ms5837.valid = true;

    g_mock_imu.data.q_w = 1.0f;
    g_mock_imu.data.q_x = 0.0f;
    g_mock_imu.data.q_y = 0.0f;
    g_mock_imu.data.q_z = 0.0f;
    g_mock_imu.data.gyro_x_dps = 0.0f;
    g_mock_imu.data.gyro_y_dps = 0.0f;
    g_mock_imu.data.gyro_z_dps = 0.0f;
    g_mock_imu.data.status = 3;
    g_mock_imu.valid = true;

    for (uint8_t i = 0; i < ROV_NUM_12V_BRICKS; i++) {
        g_mock_bricks[i].v_in = 48.0f;
        g_mock_bricks[i].v_out = 12.0f;
        g_mock_bricks[i].i_out = 2.0f;
        g_mock_bricks[i].temp_c = 35.0f;
        g_mock_bricks[i].status = 0;
        g_mock_bricks[i].valid = true;
    }
}

void mock_sensors_set_ms5837(float pressure_mbar, float temp_c) {
    g_mock_ms5837.pressure_mbar = pressure_mbar;
    g_mock_ms5837.temp_c = temp_c;
    g_mock_ms5837.valid = true;
}

void mock_sensors_set_ms5837_valid(bool valid) {
    g_mock_ms5837.valid = valid;
}

bool mock_sensors_get_ms5837(float *pressure_mbar, float *temp_c) {
    if (!g_mock_ms5837.valid)
        return false;
    if (pressure_mbar)
        *pressure_mbar = g_mock_ms5837.pressure_mbar;
    if (temp_c)
        *temp_c = g_mock_ms5837.temp_c;
    return true;
}

/* Raw 30BA command model. The register-based Node 1 BME280 on its
 * separate bus can also use address 0x76. */
bool mock_ms5837_command(uint8_t command, uint32_t now_ms) {
    g_mock_ms5837.command = command;
    if (command == 0x1EU) {
        g_mock_ms5837.conversion = 0U;
    } else if (command == 0x48U || command == 0x58U) {
        g_mock_ms5837.conversion = command;
        g_mock_ms5837.conversion_ms = now_ms;
    } else if (command != 0U && (command < 0xA0U || command > 0xACU || (command & 1U))) {
        return false;
    }
    return true;
}

/* Synthetic power-of-two calibration coefficients simplify the inverse
 * mapping from a plant sample to the sensor's 24-bit D1/D2 conversions.
 * C1=32768, C2=8192, C3=C4=0 and C5=C6=32768, with CRC nibble 0xF. */
static uint32_t mock_ms5837_adc(bool pressure) {
    float p = g_mock_ms5837.pressure_mbar;
    float t = g_mock_ms5837.temp_c;
    if (!g_mock_ms5837.valid || !isfinite(p) || !isfinite(t) || p < 0.0f || p > 30000.0f || t < -40.0f || t > 85.0f) {
        return 0U;
    }

    /* Recover first-order temperature (hundredths relative to 20 C). */
    int64_t requested = lroundf(t * 100.0f) - 2000;
    int64_t delta = requested;
    for (int i = 0; i < 5; ++i) {
        int64_t square = delta * delta;
        delta = requested + (delta < 0 ? (3 * square) >> 17 : square >> 20);
    }
    if (!pressure) {
        return (uint32_t)((32768 + delta) * 256);
    }

    int64_t square = delta * delta;
    int64_t cold = delta < -3500 ? (delta + 3500) * (delta + 3500) : 0;
    int64_t off = (1LL << 29) - (delta < 0 ? (3 * square) / 2 : square / 16) - 7 * cold;
    int64_t sens = (1LL << 30) - (delta < 0 ? (5 * square) / 8 : 0) - 4 * cold;
    int64_t numerator = ((int64_t)(p * 10.0f) * 8192 + off) * (1LL << 21);
    return (uint32_t)((numerator + sens - 1) / sens);
}

bool mock_ms5837_read(uint8_t *data, uint16_t len, uint32_t now_ms) {
    static const uint16_t prom[] = {0xF000U, 32768U, 8192U, 0U, 0U, 32768U, 32768U};
    uint8_t command = g_mock_ms5837.command;
    if (data == NULL) {
        return false;
    }
    if (command >= 0xA0U && command <= 0xACU && len == 2U) {
        uint16_t word = g_mock_ms5837.valid ? prom[(command - 0xA0U) / 2U] : 0U;
        data[0] = (uint8_t)(word >> 8);
        data[1] = (uint8_t)word;
        return true;
    }
    if (command != 0U || len != 3U || !g_mock_ms5837.conversion ||
        (uint32_t)(now_ms - g_mock_ms5837.conversion_ms) < 20U) {
        return false;
    }
    uint32_t adc = mock_ms5837_adc(g_mock_ms5837.conversion == 0x48U);
    g_mock_ms5837.conversion = 0U;
    data[0] = (uint8_t)(adc >> 16);
    data[1] = (uint8_t)(adc >> 8);
    data[2] = (uint8_t)adc;
    return true;
}

void mock_sensors_set_imu(const imu_data_t *data) {
    if (data) {
        g_mock_imu.data = *data;
        g_mock_imu.valid = true;
    }
}

bool mock_sensors_get_imu(imu_data_t *data) {
    if (!g_mock_imu.valid || !data)
        return false;
    *data = g_mock_imu.data;
    return true;
}

void mock_sensors_set_brick(uint8_t brick_idx, float v_in, float v_out, float i_out, float temp_c, uint16_t status) {
    if (brick_idx < ROV_NUM_12V_BRICKS) {
        g_mock_bricks[brick_idx].v_in = v_in;
        g_mock_bricks[brick_idx].v_out = v_out;
        g_mock_bricks[brick_idx].i_out = i_out;
        g_mock_bricks[brick_idx].temp_c = temp_c;
        g_mock_bricks[brick_idx].status = status;
        g_mock_bricks[brick_idx].valid = true;
    }
}

bool mock_sensors_get_brick(uint8_t brick_idx, float *v_in, float *v_out, float *i_out, float *temp_c,
                            uint16_t *status) {
    if (brick_idx >= ROV_NUM_12V_BRICKS || !g_mock_bricks[brick_idx].valid)
        return false;
    if (v_in)
        *v_in = g_mock_bricks[brick_idx].v_in;
    if (v_out)
        *v_out = g_mock_bricks[brick_idx].v_out;
    if (i_out)
        *i_out = g_mock_bricks[brick_idx].i_out;
    if (temp_c)
        *temp_c = g_mock_bricks[brick_idx].temp_c;
    if (status)
        *status = g_mock_bricks[brick_idx].status;
    return true;
}
