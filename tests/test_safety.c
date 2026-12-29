#include "harness/rov_test_main.h"
#include "rov_parameters.h"
#include "rov_safety.h"

void setUp(void) {}
void tearDown(void) {}

static void test_safety_initialization(void) {
    rov_safety_state_t state;
    rov_safety_init(&state);

    TEST_ASSERT_FALSE(state.emergency_break_active);
    TEST_ASSERT_FALSE(state.leak_detected);
    TEST_ASSERT_FALSE(state.watchdog_expired);
    TEST_ASSERT_FALSE(state.heartbeat_initialized);
    TEST_ASSERT_TRUE(rov_safety_is_heartbeat_lost(&state, 0));
    TEST_ASSERT_FALSE(state.overtemperature_tripped);
}

static void test_heartbeat_watchdog(void) {
    rov_safety_state_t state;
    rov_safety_init(&state);

    const uint32_t start = 1000U;
    rov_safety_feed_heartbeat(&state, start);
    TEST_ASSERT_FALSE(rov_safety_is_heartbeat_lost(&state, 1200U));
    TEST_ASSERT_FALSE(rov_safety_is_heartbeat_lost(&state, start + ROV_HEARTBEAT_TIMEOUT_MS));
    TEST_ASSERT_TRUE(rov_safety_is_heartbeat_lost(&state, start + ROV_HEARTBEAT_TIMEOUT_MS + 1U));
    TEST_ASSERT_TRUE(rov_safety_is_heartbeat_lost(&state, 1260U));
}

static void test_emergency_break_trigger(void) {
    rov_safety_state_t state;
    rov_safety_init(&state);

    rov_safety_trigger_emergency_break(&state);
    TEST_ASSERT_TRUE(state.emergency_break_active);
}

ROV_TEST_MAIN() {
    UNITY_BEGIN();
    ROV_RUN_TEST(test_safety_initialization);
    ROV_RUN_TEST(test_heartbeat_watchdog);
    ROV_RUN_TEST(test_emergency_break_trigger);
    return UNITY_END();
}
