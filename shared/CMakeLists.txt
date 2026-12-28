add_library(rov_shared STATIC
    src/rov_can_protocol.c
    src/rov_pwm_ramp.c
    src/rov_i2c_recovery.c
    src/rov_i2c_scan.c
    src/rov_safety.c
    src/rov_timesync.c
    src/rov_bsp_i2c.c
    src/rov_bsp_stub.c
)

add_library(x19_shared ALIAS rov_shared)

target_include_directories(rov_shared PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_compile_features(rov_shared PUBLIC c_std_11)
