#include "rov_parameters.h"
#include "rov_safety.h"
#include <assert.h>
#include <stdio.h>

void test_safety_initialization(void) {
    rov_safety_state_t state;
    rov_safety_init(&state);

    assert(state.emergency_break_active == false);
    assert(state.leak_detected == false);
    assert(state.watchdog_expired == false);
    assert(state.heartbeat_initialized == false);
    assert(rov_safety_is_heartbeat_lost(&state, 0) == true);
    assert(state.overtemperature_tripped == false);
    printf("[PASS] test_safety_initialization\n");
}

void test_heartbeat_watchdog(void) {
    rov_safety_state_t state;
    rov_safety_init(&state);

    uint32_t current_time_ms = 1000;
    rov_safety_feed_heartbeat(&state, current_time_ms);

    // 200ms later -> heartbeat valid (< 250ms)
    assert(rov_safety_is_heartbeat_lost(&state, 1200) == false);

    // 260ms later -> heartbeat expired (> 250ms)
    assert(rov_safety_is_heartbeat_lost(&state, 1260) == true);
    printf("[PASS] test_heartbeat_watchdog\n");
}

void test_emergency_break_trigger(void) {
    rov_safety_state_t state;
    rov_safety_init(&state);

    rov_safety_trigger_emergency_break(&state);
    assert(state.emergency_break_active == true);
    printf("[PASS] test_emergency_break_trigger\n");
}

int main(void) {
    printf("Running Safety Subsystem Unit Tests...\n");
    test_safety_initialization();
    test_heartbeat_watchdog();
    test_emergency_break_trigger();
    printf("All Safety Tests Passed Successfully!\n");
    return 0;
}
