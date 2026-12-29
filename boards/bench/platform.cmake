# Keep the root and standalone development images on the same source lists.
set(BENCH_UNWIRED "${CMAKE_CURRENT_LIST_DIR}/platform/unsupported.c")
set(F4_PLATFORM_DIR "${CMAKE_CURRENT_LIST_DIR}/../f411_nucleo/platform")
set(F4_PLATFORM_COMMON_SOURCES
    ${BENCH_UNWIRED}
    ${F4_PLATFORM_DIR}/bsp_f411.c
    ${F4_PLATFORM_DIR}/platform_gpio.c
    ${F4_PLATFORM_DIR}/platform_i2c.c
    ${F4_PLATFORM_DIR}/platform_pwm.c
    ${F4_PLATFORM_DIR}/platform_time.c
)
set(F4_PLATFORM_SOURCES ${F4_PLATFORM_COMMON_SOURCES} ${F4_PLATFORM_DIR}/platform_can.c)
set(G474_PLATFORM_DIR "${CMAKE_CURRENT_LIST_DIR}/../g474_nucleo/platform")
set(G474_PLATFORM_SOURCES
    ${BENCH_UNWIRED}
    ${G474_PLATFORM_DIR}/bsp_g474.c
    ${G474_PLATFORM_DIR}/platform_can.c
    ${G474_PLATFORM_DIR}/platform_i2c.c
    ${G474_PLATFORM_DIR}/platform_pwm.c
    ${G474_PLATFORM_DIR}/platform_time.c
)

# A generated bench project must use startup, HAL and memory layout from
# the same target. Register the precise files used by the built-in images.
function(x19_bench_image_files platform startup family linker)
    set(src "${CMAKE_CURRENT_SOURCE_DIR}/Core/Src")
    set_property(TARGET ${platform} PROPERTY X19_CORE_SOURCES
        "${CMAKE_CURRENT_SOURCE_DIR}/${startup}"
        "${src}/main.c" "${src}/${family}_it.c" "${src}/${family}_hal_msp.c"
        "${src}/syscalls.c" "${src}/sysmem.c")
    set_property(TARGET ${platform} PROPERTY X19_LINKER_SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/${linker}")
endfunction()
