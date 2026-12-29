# Keep the root and standalone development images on the same source lists.
set(BENCH_UNWIRED "${CMAKE_CURRENT_LIST_DIR}/platform/unsupported.c")
set(F4_PLATFORM_DIR "${CMAKE_CURRENT_LIST_DIR}/../f411_nucleo/platform")
set(F4_PLATFORM_SOURCES
    ${BENCH_UNWIRED}
    ${F4_PLATFORM_DIR}/bsp_f411.c
    ${F4_PLATFORM_DIR}/platform_can.c
    ${F4_PLATFORM_DIR}/platform_gpio.c
    ${F4_PLATFORM_DIR}/platform_i2c.c
    ${F4_PLATFORM_DIR}/platform_pwm.c
    ${F4_PLATFORM_DIR}/platform_time.c
)
set(G474_PLATFORM_DIR "${CMAKE_CURRENT_LIST_DIR}/../g474_nucleo/platform")
set(G474_PLATFORM_SOURCES
    ${BENCH_UNWIRED}
    ${G474_PLATFORM_DIR}/bsp_g474.c
    ${G474_PLATFORM_DIR}/platform_can.c
    ${G474_PLATFORM_DIR}/platform_i2c.c
    ${G474_PLATFORM_DIR}/platform_pwm.c
    ${G474_PLATFORM_DIR}/platform_time.c
)
