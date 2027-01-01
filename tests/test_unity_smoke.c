/* tests/test_unity_smoke.c */
#include "harness/rov_test_main.h"
void setUp(void) {}
void tearDown(void) {}
static void test_addition(void) {
    TEST_ASSERT_EQUAL_INT(4, 2 + 2);
}
ROV_TEST_MAIN() {
    UNITY_BEGIN();
    ROV_RUN_TEST(test_addition);
    return UNITY_END();
}
