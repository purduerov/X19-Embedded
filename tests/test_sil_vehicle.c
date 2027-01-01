/* tests/test_sil_vehicle.c */
#include "harness/rov_test_main.h"
#include "harness/sil_vehicle.h"
#include "mocks/mock_bsp.h"
#include "mocks/mock_can.h"
#include "mocks/mock_physics.h"
#include "unity.h"

/* The mock bus must select the sender before every lifecycle callback.
 * The bridge and accelerated burn-in rely on the same dispatch order. */
static unsigned calls;
static void expect_call(unsigned index, rov_node_id_t node) {
    TEST_ASSERT_EQUAL(index, calls);
    TEST_ASSERT_EQUAL(node, mock_can_get_current_node());
    ++calls;
}
void node2_app_init(void) {
    expect_call(0, ROV_NODE_CONTROL_BOARD);
}
void node1_app_init(void) {
    expect_call(1, ROV_NODE_PI_SHIELD);
}
void node3_app_init(void) {
    expect_call(2, ROV_NODE_POWER_SLAB);
}
void node2_app_step(void) {
    expect_call(3, ROV_NODE_CONTROL_BOARD);
}
void node1_app_step(void) {
    expect_call(4, ROV_NODE_PI_SHIELD);
}
void node3_app_step(void) {
    expect_call(5, ROV_NODE_POWER_SLAB);
}

void setUp(void) {
    calls = 0;
}
void tearDown(void) {}
static void test_three_nodes_registered(void) {
    TEST_ASSERT_EQUAL_INT(3, sil_vehicle_node_count());
    TEST_ASSERT_EQUAL_STRING("control_board", sil_vehicle_node(0)->name);
}

static void test_vehicle_reset_and_step(void) {
    mock_bsp_set_time_ms(750);
    mock_physics_set_enabled(false);
    sil_vehicle_reset_all();
    TEST_ASSERT_EQUAL(3, calls);
    TEST_ASSERT_TRUE(mock_physics_is_enabled());
    TEST_ASSERT_EQUAL_UINT32(0, time_get_ms());
    mock_bsp_advance_time_ms(10);
    sil_vehicle_step_all();
    TEST_ASSERT_EQUAL(6, calls);
    TEST_ASSERT_EQUAL_UINT32(10, time_get_ms());
}

ROV_TEST_MAIN() {
    UNITY_BEGIN();
    ROV_RUN_TEST(test_three_nodes_registered);
    ROV_RUN_TEST(test_vehicle_reset_and_step);
    return UNITY_END();
}
