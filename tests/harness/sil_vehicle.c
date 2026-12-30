#include "sil_vehicle.h"
#include "mock_bme280.h"
#include "mock_bsp.h"
#include "mock_can.h"
#include "mock_physics.h"
#include "mock_sensors.h"
#include "rov_types.h"

/*
 * Nominal enclosure conditions for the modelled BME280, and the address the
 * model is placed at. tests/sil_stimulus/test_stimulus_flows.py asserts against
 * these through the 0x210 stream, so they are shared deliberately rather than
 * duplicated as literals in the server.
 */
#define SIL_BME280_I2C_ADDR     0x76u
#define SIL_BME280_PRESSURE_HPA 1013.25f
#define SIL_BME280_HUMIDITY_PCT 35.0f
#define SIL_BME280_TEMP_C       24.0f

/* Real node lifecycle functions, provided by each node's app.c at link time
 * (sil_bridge_server) or by test-file stubs (test_sil_vehicle). */
extern void node1_app_init(void);
extern void node1_app_step(void);
extern void node2_app_init(void);
extern void node2_app_step(void);
extern void node3_app_init(void);
extern void node3_app_step(void);

static const sil_node_t SIL_NODES[] = {
    {"control_board", ROV_NODE_CONTROL_BOARD, node2_app_init, node2_app_step},
    {"pi_shield", ROV_NODE_PI_SHIELD, node1_app_init, node1_app_step},
    {"power_slab", ROV_NODE_POWER_SLAB, node3_app_init, node3_app_step},
};
int sil_vehicle_node_count(void) {
    return (int)(sizeof(SIL_NODES) / sizeof(SIL_NODES[0]));
}
const sil_node_t *sil_vehicle_node(int idx) {
    return &SIL_NODES[idx];
}

void sil_vehicle_reset_all(void) {
    mock_bsp_reset();
    mock_bsp_set_auto_advance_delay(false);
    mock_can_reset();
    mock_sensors_reset();
    mock_bme280_present(SIL_BME280_I2C_ADDR);
    mock_bme280_set_reading(SIL_BME280_I2C_ADDR, SIL_BME280_PRESSURE_HPA, SIL_BME280_HUMIDITY_PCT, SIL_BME280_TEMP_C);
    mock_physics_set_enabled(true);

    for (int i = 0; i < sil_vehicle_node_count(); i++) {
        const sil_node_t *node = sil_vehicle_node(i);
        if (node->init) {
            mock_can_set_current_node(node->can_node_id);
            node->init();
        }
    }
}

void sil_vehicle_step_all(void) {
    for (int i = 0; i < sil_vehicle_node_count(); i++) {
        const sil_node_t *node = sil_vehicle_node(i);
        if (node->step) {
            mock_can_set_current_node(node->can_node_id);
            node->step();
        }
    }
}
