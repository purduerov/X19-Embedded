#include "rov_parameters.h"
#include "rov_types.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>

extern float rov_pwm_apply_expo(float raw_norm);
extern uint16_t rov_pwm_step_ramp(uint16_t current_us, uint16_t target_us, uint16_t max_step_us);
extern float x19_pwm_apply_expo(float raw_norm);

void test_pwm_slew_rate_limiting(void) {
    uint16_t current_pwm = 1500;
    uint16_t target_pwm = 1900;
    uint16_t max_step = ROV_PWM_MAX_SLEW_RATE_US_PER_MS;  // 2 us/ms

    // Step 1: should increase by exactly 2 us
    current_pwm = rov_pwm_step_ramp(current_pwm, target_pwm, max_step);
    assert(current_pwm == 1502);

    // Step 2: simulate 50 ms loop
    for (int i = 0; i < 49; i++) {
        current_pwm = rov_pwm_step_ramp(current_pwm, target_pwm, max_step);
    }
    assert(current_pwm == 1600);  // 1500 + 50*2 = 1600
    printf("[PASS] test_pwm_slew_rate_limiting\n");
}

void test_pwm_clamps(void) {
    uint16_t current_pwm = 1500;
    // Test upper clamp (2000 us)
    uint16_t result = rov_pwm_step_ramp(current_pwm, 2500, 1000);
    assert(result <= ROV_PWM_MAX_US);

    // Test lower clamp (1000 us)
    result = rov_pwm_step_ramp(current_pwm, 500, 1000);
    assert(result >= ROV_PWM_MIN_US);

    // Uninitialized current_us == 0 fails safe to neutral (1500 us)
    result = rov_pwm_step_ramp(0, 1500, 2);
    assert(result == ROV_PWM_STOP_US);
    printf("[PASS] test_pwm_clamps\n");
}

void test_cubic_expo_mapping(void) {
    // 0.0 stick should output 0.0
    float out_neutral = rov_pwm_apply_expo(0.0f);
    assert(fabsf(out_neutral) < 0.0001f);

    // 1.0 full stick should output 1.0
    float out_full = rov_pwm_apply_expo(1.0f);
    assert(fabsf(out_full - 1.0f) < 0.0001f);

    // 0.5 mid-stick should be softened by cubic curve (< 0.5)
    float out_mid = rov_pwm_apply_expo(0.5f);
    assert(out_mid < 0.5f && out_mid > 0.0f);

    // -1.0 full reverse stick should output -1.0
    float out_neg_full = rov_pwm_apply_expo(-1.0f);
    assert(fabsf(out_neg_full - (-1.0f)) < 0.0001f);

    // -0.5 mid-stick reverse should be softened by cubic curve (> -0.5)
    float out_neg_mid = rov_pwm_apply_expo(-0.5f);
    assert(out_neg_mid > -0.5f && out_neg_mid < 0.0f);

    // Out of bounds cases
    float out_high = rov_pwm_apply_expo(1.5f);
    assert(fabsf(out_high - 1.0f) < 0.0001f);

    float out_low = rov_pwm_apply_expo(-1.5f);
    assert(fabsf(out_low - (-1.0f)) < 0.0001f);

    // Non-finite input fails safe to 0.0
    float out_nan = rov_pwm_apply_expo(NAN);
    assert(fabsf(out_nan) < 0.0001f);

    printf("[PASS] test_cubic_expo_mapping\n");
}

void test_x19_pwm_apply_expo_compatibility(void) {
    float test_vals[] = {0.0f, 1.0f, 0.5f, -1.0f, -0.5f, 1.5f, -1.5f};
    for (size_t i = 0; i < sizeof(test_vals) / sizeof(test_vals[0]); i++) {
        float rov_out = rov_pwm_apply_expo(test_vals[i]);
        float x19_out = x19_pwm_apply_expo(test_vals[i]);
        assert(fabsf(rov_out - x19_out) < 0.0001f);
    }
    printf("[PASS] test_x19_pwm_apply_expo_compatibility\n");
}

int main(void) {
    printf("Running PWM Ramp & Math Unit Tests...\n");
    test_pwm_slew_rate_limiting();
    test_pwm_clamps();
    test_cubic_expo_mapping();
    test_x19_pwm_apply_expo_compatibility();
    printf("All PWM Tests Passed Successfully!\n");
    return 0;
}
