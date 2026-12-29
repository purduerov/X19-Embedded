/**
 * @file test_driver_ms5837.c
 * @brief Unit tests for MS5837-30BA Hydrostatic Depth Driver.
 * @organization Purdue ROV
 */

#include "mock_can.h"
#include "mocks/mock_bsp.h"
#include "mocks/mock_sensors.h"
#include "ms5837.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>

typedef struct {
    uint32_t pressure;
    uint32_t temperature;
    uint8_t conversion;
} raw_sample_t;

static rov_status_t select_conversion(void *ctx, uint8_t addr, const uint8_t *data, uint16_t len) {
    raw_sample_t *sample = ctx;
    assert(addr == 0x76U && len == 1U);
    if (data[0] != 0U) {
        assert(data[0] == 0x48U || data[0] == 0x58U);
        sample->conversion = data[0];
    }
    return ROV_OK;
}

static rov_status_t read_conversion(void *ctx, uint8_t addr, uint8_t *data, uint16_t len) {
    raw_sample_t *sample = ctx;
    assert(addr == 0x76U && len == 3U && sample->conversion != 0U);
    uint32_t raw = sample->conversion == 0x48U ? sample->pressure : sample->temperature;
    sample->conversion = 0U;
    data[0] = (uint8_t)(raw >> 16U);
    data[1] = (uint8_t)(raw >> 8U);
    data[2] = (uint8_t)raw;
    return ROV_OK;
}

static void test_compensation(void) {
    /* The first input for each part uses TE's pressure calculation example.
     * The others vary D2 independently of the simulator's inverse model. */
    static const struct {
        bool model_02ba;
        uint32_t d2;
        float temperature;
        float pressure;
    } cases[] = {
        {false, 6815414U, 19.81f, 3999.8f},  {false, 5521376U, -26.42f, 3788.3f}, {false, 5698126U, -19.41f, 3824.5f},
        {false, 5698446U, -19.40f, 3824.6f}, {false, 6821376U, 20.00f, 4000.7f},  {false, 7021376U, 26.23f, 4033.0f},
        {true, 8077636U, 20.00f, 1100.02f},  {true, 6777568U, -29.06f, 982.18f},  {true, 8277568U, 26.71f, 1116.19f},
    };
    raw_sample_t sample = {0};
    const rov_i2c_bus_t bus = {.ctx = &sample, .write = select_conversion, .read = read_conversion};
    ms5837_dev_t high = {.bus = &bus, .initialized = true, .cal_coeffs = {0, 34982, 36352, 20328, 22354, 26646, 26146}};
    ms5837_dev_t low = {.bus = &bus,
                        .initialized = true,
                        .is_model_02ba = true,
                        .cal_coeffs = {0, 46372, 43981, 29059, 27842, 31553, 28165}};
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        ms5837_dev_t *dev = cases[i].model_02ba ? &low : &high;
        sample.pressure = cases[i].model_02ba ? 6465444U : 4958179U;
        sample.temperature = cases[i].d2;
        assert(ms5837_read_sync(dev, 1000.0f) == ROV_OK);
        assert(fabsf(dev->temperature_c - cases[i].temperature) < 0.001f);
        assert(fabsf(dev->pressure_mbar - cases[i].pressure) < 0.001f);
    }
}

void test_ms5837_driver(void) {
    ms5837_dev_t dev;

    /* Negative test: all-zero PROM coefficients */
    mock_sensors_reset();
    mock_bsp_reset();
    mock_sensors_set_ms5837_valid(false);
    assert(ms5837_init(&dev, bsp_i2c_bus()) == ROV_ERR_CRC_MISMATCH);

    /* A late sensor must recover without another blocking delay, even if
     * a PROM word fails after the first reset and the clock wraps. */
    mock_bsp_set_time_ms(UINT32_MAX - 100U);
    mock_bsp_i2c_set_fault(ROV_TIMEOUT);
    assert(ms5837_init(&dev, bsp_i2c_bus()) == ROV_ERROR);
    mock_bsp_i2c_set_fault(ROV_OK);
    mock_sensors_set_ms5837_valid(true);
    mock_bsp_advance_time_ms(4999U);
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_ERROR);
    mock_bsp_advance_time_ms(1U);
    uint32_t before = time_get_ms();
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_BUSY);
    assert(time_get_ms() == before && !dev.initialized);
    mock_bsp_advance_time_ms(9U);
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_BUSY && dev.prom_index == 0U);
    mock_bsp_advance_time_ms(1U);
    mock_bsp_i2c_set_fault(ROV_TIMEOUT);
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_ERROR);
    mock_bsp_i2c_set_fault(ROV_OK);
    mock_bsp_advance_time_ms(4990U);
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_BUSY);
    mock_bsp_advance_time_ms(10U);
    for (uint8_t word = 0; word < 7U; ++word) {
        assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_BUSY);
        assert(dev.prom_index == word + 1U);
    }
    assert(dev.initialized);

    /* Negative test: NULL pointer and invalid density */
    assert(ms5837_init(NULL, bsp_i2c_bus()) == ROV_ERR_INVALID_ARG);
    assert(ms5837_init(&dev, NULL) == ROV_ERR_INVALID_ARG);
    const rov_i2c_bus_t missing_transfers = {0};
    assert(ms5837_init(&dev, &missing_transfers) == ROV_ERR_INVALID_ARG);
    assert(!dev.initialized);
    assert(ms5837_read_pressure_depth(NULL, 1000.0f) == ROV_ERR_INVALID_ARG);
    mock_sensors_reset();
    mock_sensors_set_ms5837(1013.25f, 18.0f);
    assert(ms5837_init(&dev, bsp_i2c_bus()) == ROV_OK);
    assert(dev.initialized && !dev.is_model_02ba && dev.cal_coeffs[1] != 0U);
    assert(ms5837_read_pressure_depth(&dev, 0.0f) == ROV_ERR_INVALID_ARG);
    assert(ms5837_read_pressure_depth(&dev, -10.0f) == ROV_ERR_INVALID_ARG);
    assert(ms5837_read_pressure_depth(&dev, NAN) == ROV_ERR_INVALID_ARG);
    assert(ms5837_read_sync(&dev, INFINITY) == ROV_ERR_INVALID_ARG);

    /* Test non-blocking asynchronous state machine under mock */
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_BUSY);
    mock_bsp_advance_time_ms(20);
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_BUSY);
    mock_bsp_advance_time_ms(20);
    /* Test surface atmospheric pressure: depth must clamp to 0.0 meters */
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_OK);
    assert(dev.depth_meters == 0.0f);

    /* Test 10.0 meters in freshwater (rho = 1000 kg/m^3):
     * Delta_P = rho * g * h = 1000 * 9.80665 * 10 = 98066.5 Pa = 980.665 mbar
     * Total P = 1013.25 + 980.665 = 1993.915 mbar
     */
    mock_sensors_set_ms5837(1993.915f, 15.0f);
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_BUSY);
    mock_bsp_advance_time_ms(20);
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_BUSY);
    mock_bsp_advance_time_ms(20);
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_OK);
    assert(dev.depth_meters > 9.99f && dev.depth_meters < 10.01f);

    assert(dev.raw_pressure != 0U && dev.raw_temperature != 0U);
    assert(fabsf(dev.temperature_c - 15.0f) < 0.02f);

    /* Exercise a failed ADC transaction, then a full sync conversion. */
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_BUSY);
    mock_bsp_advance_time_ms(19U);
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_BUSY);
    mock_bsp_advance_time_ms(1U);
    mock_bsp_i2c_set_fault(ROV_ERROR);
    assert(ms5837_read_pressure_depth(&dev, 1000.0f) == ROV_ERROR);
    assert(dev.state == MS5837_STATE_IDLE);
    mock_bsp_i2c_set_fault(ROV_OK);
    mock_sensors_set_ms5837(1100.0f, 30.0f);
    assert(ms5837_read_sync(&dev, 1000.0f) == ROV_OK);
    assert(fabsf(dev.temperature_c - 30.0f) < 0.02f);
    assert(fabsf(dev.pressure_mbar - 1100.0f) < 0.11f);

    printf("[PASS] test_ms5837_driver\n");
}

int main(void) {
    mock_can_set_current_node(ROV_NODE_CONTROL_BOARD);
    printf("Running MS5837 Driver Unit Tests...\n");
    test_ms5837_driver();
    test_compensation();
    printf("All MS5837 Driver Tests Passed Successfully!\n");
    return 0;
}
