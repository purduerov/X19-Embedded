enable_testing()
add_definitions(-DROV_UNIT_TEST -UNDEBUG)

# Build the Software-in-the-Loop (SIL) Mock Infrastructure
# Keep the mock BSP as an object library so its timing and I2C symbols are
# available to driver-only test executables.  A static archive is not extracted
# when a driver archive introduces the first reference after the mock archive
# has already been searched.
add_library(rov_mocks OBJECT
    mocks/mock_can.c
    mocks/mock_bsp.c
    mocks/mock_bme280.c
    mocks/mock_sensors.c
    mocks/mock_imu.c
    mocks/mock_tmp1075.c
    mocks/mock_ina237.c
    mocks/mock_ina226.c
    mocks/mock_physics.c
    harness/sil_clock.c
)

target_include_directories(rov_mocks PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/mocks
    ${CMAKE_CURRENT_SOURCE_DIR}/harness
    ${CMAKE_CURRENT_SOURCE_DIR}/../shared/include
    ${CMAKE_CURRENT_SOURCE_DIR}/../drivers/include
    ${CMAKE_CURRENT_SOURCE_DIR}/../services/include
)
target_link_libraries(rov_mocks PUBLIC rov_shared rov_drivers rov_services)
if(NOT WIN32 OR MINGW)
    target_link_libraries(rov_mocks PUBLIC m)
endif()

add_executable(sil_bridge_server
    sil_bridge_server.c
    ${CMAKE_CURRENT_SOURCE_DIR}/harness/sil_vehicle.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/power_sequence.c
)
target_include_directories(sil_bridge_server PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Inc
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Inc
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Inc
)
target_link_libraries(sil_bridge_server PRIVATE rov_mocks)
if(WIN32)
    target_link_libraries(sil_bridge_server PRIVATE ws2_32)
endif()
if(NOT WIN32 OR MINGW)
    target_link_libraries(sil_bridge_server PRIVATE m)
endif()

# A Windows cross-build can link the standalone simulator but cannot
# run its test executables on the build host.
if(CMAKE_CROSSCOMPILING)
    return()
endif()

# Add test registry function that creates executables and sets CTest labels
# add_test() must come BEFORE set_tests_properties/set_property — CMake requires
# the test to be registered before its properties can be modified.
function(x19_add_node_test)
    cmake_parse_arguments(N "" "NAME;NODE;SUITE" "SOURCES;INCLUDES;LIBS" ${ARGN})
    add_executable(${N_NAME} ${N_SOURCES})
    target_include_directories(${N_NAME} PRIVATE ${N_INCLUDES})
    target_link_libraries(${N_NAME} PRIVATE ${N_LIBS})
    add_test(NAME ${N_NAME} COMMAND ${N_NAME})
    if(N_NODE)
        set_tests_properties(${N_NAME} PROPERTIES LABELS "node:${N_NODE}")
    endif()
    if(N_SUITE)
        set_property(TEST ${N_NAME} APPEND PROPERTY LABELS "suite:${N_SUITE}")
    endif()
    # CTest does not report an executable path before it has been built.
    # A label lets rov test resolve dependencies even on the first run.
    set_property(TEST ${N_NAME} APPEND PROPERTY LABELS "build:${N_NAME}")
    if("rov_unity" IN_LIST N_LIBS)
        # Keep the case labels used by rov test -k in sync with the Unity harness.
        foreach(source IN LISTS N_SOURCES)
            get_filename_component(source_path "${source}" ABSOLUTE)
            set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${source_path}")
            file(STRINGS "${source_path}" calls REGEX "^[ \t]*ROV_RUN_TEST\\(")
            foreach(call IN LISTS calls)
                if(call MATCHES "ROV_RUN_TEST\\([ \t]*([A-Za-z_][A-Za-z_0-9]*)[ \t]*\\)")
                    set_property(TEST ${N_NAME} APPEND PROPERTY LABELS "case:${CMAKE_MATCH_1}")
                endif()
            endforeach()
        endforeach()
    endif()
endfunction()

# Vendored Unity test framework (ThrowTheSwitch/Unity v2.6.0, MIT)
add_library(rov_unity STATIC vendor/unity/unity.c)
target_include_directories(rov_unity PUBLIC vendor/unity)

# Unity harness and simulated vehicle checks
x19_add_node_test(NAME test_unity_smoke SOURCES test_unity_smoke.c LIBS rov_unity)
x19_add_node_test(NAME test_rov_test_main SOURCES test_rov_test_main.c LIBS rov_unity)
x19_add_node_test(NAME test_sil_clock SOURCES test_sil_clock.c LIBS rov_unity rov_mocks)
x19_add_node_test(NAME test_sil_vehicle
    SOURCES test_sil_vehicle.c harness/sil_vehicle.c
    LIBS rov_unity rov_mocks
)

# Core Shared Library Tests
x19_add_node_test(NAME test_can_protocol SUITE shared
    SOURCES test_can_protocol.c
    LIBS rov_shared
)

x19_add_node_test(NAME test_pwm_ramp SUITE shared
    SOURCES test_pwm_ramp.c
    LIBS rov_shared
)
if(NOT WIN32 OR MINGW)
    target_link_libraries(test_pwm_ramp PRIVATE m)
endif()

x19_add_node_test(NAME test_throttle_ramp SUITE shared
    SOURCES test_throttle_ramp.c
    LIBS rov_shared
)

x19_add_node_test(NAME test_safety SUITE safety
    SOURCES test_safety.c
    LIBS rov_unity rov_shared
)

x19_add_node_test(NAME test_i2c_recovery SUITE shared
    SOURCES test_i2c_recovery.c
    LIBS rov_shared
)

x19_add_node_test(NAME test_rov_i2c SUITE shared
    SOURCES test_rov_i2c.c
    LIBS rov_shared
)

x19_add_node_test(NAME test_timesync SUITE shared
    SOURCES test_timesync.c
    LIBS rov_shared rov_mocks
)

# Board Support Package (BSP) Tests
x19_add_node_test(NAME test_bsp SUITE bsp
    SOURCES test_bsp.c
    LIBS rov_mocks
)

x19_add_node_test(NAME test_mock_i2c_bus SUITE bsp
    SOURCES test_mock_i2c_bus.c
    LIBS rov_mocks
)

# Peripheral Hardware Driver Unit Tests (Mocked Hardware Registers)
x19_add_node_test(NAME test_driver_bme280 SUITE driver
    SOURCES test_driver_bme280.c
    LIBS rov_mocks
)

x19_add_node_test(NAME test_driver_ms5837 SUITE driver
    SOURCES test_driver_ms5837.c
    LIBS rov_mocks
)

x19_add_node_test(NAME test_driver_ina226 SUITE driver
    SOURCES test_driver_ina226.c
    LIBS rov_mocks
)

x19_add_node_test(NAME test_driver_tcan1044 SUITE driver
    SOURCES test_driver_tcan1044.c
    LIBS rov_mocks
)

x19_add_node_test(NAME test_driver_tps25990 SUITE driver
    SOURCES test_driver_tps25990.c
    LIBS rov_drivers
)

# Keep the unconfigured target acquisition path visible independently of SIL.
x19_add_node_test(NAME test_imu_hardware_gate SUITE driver
    SOURCES test_imu_hardware_gate.c
    LIBS rov_drivers
)

x19_add_node_test(NAME test_driver_lsm6dsoxtr SUITE driver
    SOURCES test_driver_lsm6dsoxtr.c
    LIBS rov_mocks
)
if(NOT WIN32 OR MINGW)
    target_link_libraries(test_driver_lsm6dsoxtr PRIVATE m)
endif()

x19_add_node_test(NAME test_driver_bmi270 SUITE driver
    SOURCES test_driver_bmi270.c
    LIBS rov_mocks
)
if(NOT WIN32 OR MINGW)
    target_link_libraries(test_driver_bmi270 PRIVATE m)
endif()

x19_add_node_test(NAME test_driver_ina237 SUITE driver
    SOURCES test_driver_ina237.c
    LIBS rov_mocks
)

x19_add_node_test(NAME test_driver_tmp1075 SUITE driver
    SOURCES test_driver_tmp1075.c
    LIBS rov_mocks
)

x19_add_node_test(NAME test_driver_dshot SUITE driver
    SOURCES test_driver_dshot.c
    LIBS rov_drivers
)

x19_add_node_test(NAME test_driver_pmbus_brick SUITE driver
    SOURCES test_driver_pmbus_brick.c
    LIBS rov_mocks
)

x19_add_node_test(NAME test_mock_physics SUITE driver
    SOURCES test_mock_physics.c
    LIBS rov_mocks
)
if(NOT WIN32 OR MINGW)
    target_link_libraries(test_mock_physics PRIVATE m)
endif()


# Subsystem Application Node SIL Tests (Full Node Logic Execution)
x19_add_node_test(NAME test_node1_pi_shield NODE pi_shield SUITE app
    SOURCES test_node1_pi_shield.c
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Src/app.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../services/include
    LIBS rov_mocks rov_services
)

x19_add_node_test(NAME test_node2_control_board NODE control_board SUITE app
    SOURCES test_node2_control_board.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Src/app.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Inc
    LIBS rov_mocks
)
if(NOT WIN32 OR MINGW)
    target_link_libraries(test_node2_control_board PRIVATE m)
endif()

x19_add_node_test(NAME test_node3_power_slab NODE power_slab SUITE app
    SOURCES test_node3_power_slab.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/power_sequence.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Inc
    LIBS rov_mocks
)

# Full Multi-Node Bus Integration Simulation Test
x19_add_node_test(NAME test_multi_node_bus NODE all SUITE integration
    SOURCES test_multi_node_bus.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/power_sequence.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../services/include
    LIBS rov_mocks rov_services
)
if(NOT WIN32 OR MINGW)
    target_link_libraries(test_multi_node_bus PRIVATE m)
endif()

# Domain Services Test
x19_add_node_test(NAME test_services SUITE services
    SOURCES test_services.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../services/include
            ${CMAKE_CURRENT_SOURCE_DIR}/../shared/include
            ${CMAKE_CURRENT_SOURCE_DIR}/../drivers/include
    LIBS rov_mocks rov_services
)

# SIL Safety, Power, Fuzz, and Burn-In Integration Tests
x19_add_node_test(NAME test_sil_safety SUITE safety
    SOURCES test_sil_safety.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/power_sequence.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Inc
    LIBS rov_mocks
)
if(NOT WIN32 OR MINGW)
    target_link_libraries(test_sil_safety PRIVATE m)
endif()

x19_add_node_test(NAME test_sil_power SUITE power
    SOURCES test_sil_power.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/power_sequence.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Inc
    LIBS rov_mocks
)
if(NOT WIN32 OR MINGW)
    target_link_libraries(test_sil_power PRIVATE m)
endif()

x19_add_node_test(NAME test_sil_fuzz SUITE fuzz
    SOURCES test_sil_fuzz.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/power_sequence.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Inc
    LIBS rov_mocks
)

x19_add_node_test(NAME test_sil_burnin SUITE burnin
    SOURCES test_sil_burnin.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/app.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Src/power_sequence.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node1_pi_shield/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node2_control_board/Core/Inc
            ${CMAKE_CURRENT_SOURCE_DIR}/../nodes/node3_power_slab/Core/Inc
    LIBS rov_mocks
)

set_tests_properties(test_sil_burnin PROPERTIES TIMEOUT 300)

x19_add_node_test(NAME test_sil_bridge_logical SUITE integration
    SOURCES test_sil_bridge_logical.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/harness
            ${CMAKE_CURRENT_SOURCE_DIR}/mocks
            ${CMAKE_CURRENT_SOURCE_DIR}/../shared/include
            ${CMAKE_CURRENT_SOURCE_DIR}/../drivers/include
            ${CMAKE_CURRENT_SOURCE_DIR}/../services/include
    LIBS rov_unity rov_mocks
)

set(C542_BOARD "${PROJECT_SOURCE_DIR}/boards/stm32c5_mx2")
x19_add_node_test(NAME test_c542_outputs NODE control_board SUITE bsp
    SOURCES hardware/test_c542_outputs.c
        ${C542_BOARD}/platform/platform_bsp.c
        ${C542_BOARD}/platform/platform_dshot.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/hardware/fakes/c542
        ${C542_BOARD}/generated/hal
        ${PROJECT_SOURCE_DIR}/shared/include
)

set(G474_PLATFORM "${PROJECT_SOURCE_DIR}/boards/g474_nucleo/platform")
foreach(test IN ITEMS test_g474_outputs test_g474_passive)
    x19_add_node_test(NAME ${test} NODE control_board SUITE bsp
        SOURCES hardware/${test}.c hardware/fakes/fake_hal.c
            ${G474_PLATFORM}/bsp_g474.c
            ${G474_PLATFORM}/platform_pwm.c
        INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/hardware/fakes/g474
            ${PROJECT_SOURCE_DIR}/shared/include
    )
endforeach()
# Preserve fault-injection coverage for the legacy PWM path. No firmware
# target selects it. Test the ordinary build separately with the same HAL.
target_compile_definitions(test_g474_outputs PRIVATE X19_G474_BENCH_PWM=1)
target_sources(test_g474_passive PRIVATE
    ${PROJECT_SOURCE_DIR}/sandbox/sandbox.c
    ${PROJECT_SOURCE_DIR}/boards/bench/platform/unsupported.c
)
target_compile_definitions(test_g474_passive PRIVATE STM32G474xx)

# Target-readiness acceptance checks compile the real board BSPs and startup
# entrypoints against a strict fake HAL. They are expected to expose missing
# hardware integration until each target is fully implemented.
function(add_target_bsp_contract node_id node_dir test_source)
    set(bsp_source "${PROJECT_SOURCE_DIR}/nodes/${node_dir}/Core/Src/bsp.c")
    add_executable(test_target_bsp_node${node_id}
        ${test_source}
        hardware/fakes/fake_hal.c
        ${bsp_source}
    )
    target_include_directories(test_target_bsp_node${node_id} BEFORE PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/hardware/fakes
        ${PROJECT_SOURCE_DIR}/nodes/${node_dir}/Core/Inc
        ${PROJECT_SOURCE_DIR}/shared/include
        ${PROJECT_SOURCE_DIR}/drivers/include
    )
    if(MSVC)
        target_compile_options(test_target_bsp_node${node_id} PRIVATE /UROV_UNIT_TEST)
    else()
        target_compile_options(test_target_bsp_node${node_id} PRIVATE -UROV_UNIT_TEST)
    endif()
    add_test(NAME target_bsp_node${node_id} COMMAND test_target_bsp_node${node_id})
endfunction()

add_target_bsp_contract(1 node1_pi_shield hardware/test_target_bsp_node1.c)
add_test(NAME target_bsp_node2
    COMMAND ${CMAKE_COMMAND} "-DC542_BOARD=${C542_BOARD}"
        -P "${CMAKE_CURRENT_SOURCE_DIR}/hardware/check_node2_cutoff.cmake"
)
add_target_bsp_contract(3 node3_power_slab hardware/test_target_bsp_node3.c)
function(add_target_startup_contract node_id node_dir)
    set(main_source "${PROJECT_SOURCE_DIR}/nodes/${node_dir}/Core/Src/main.c")
    set_source_files_properties("${main_source}" PROPERTIES
        COMPILE_DEFINITIONS "main=target_firmware_entrypoint")
    add_executable(test_target_startup_node${node_id}
        hardware/test_target_startup.c
        "${main_source}"
    )
    target_include_directories(test_target_startup_node${node_id} BEFORE PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/hardware/fakes
        ${PROJECT_SOURCE_DIR}/nodes/${node_dir}/Core/Inc
    )
    target_compile_definitions(test_target_startup_node${node_id} PRIVATE TARGET_NODE=${node_id})
    add_test(NAME target_startup_node${node_id} COMMAND test_target_startup_node${node_id})
endfunction()

add_target_startup_contract(1 node1_pi_shield)

# MX2 uses HAL2 system initialization and TIM2/TIM1. Both G474 builds
# instead use the HAL1 entry points with static TIM1/TIM8 initializers.
set_source_files_properties(${C542_BOARD}/main.c PROPERTIES COMPILE_DEFINITIONS "main=target_firmware_entrypoint")
# The vendor status enum exceeds signed int in pre-C23 builds. Restrict
# this exception to the generated source that directly includes mx_def.h.
if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    set_source_files_properties(${C542_BOARD}/generated/hal/mx_system.c PROPERTIES COMPILE_OPTIONS "-Wno-pedantic")
endif()
add_executable(test_target_startup_node2
    hardware/test_c542_startup.c
    ${C542_BOARD}/main.c
    ${C542_BOARD}/generated/hal/mx_system.c
)
target_include_directories(test_target_startup_node2 BEFORE PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/hardware/fakes/c542
    ${PROJECT_SOURCE_DIR}/nodes/node2_control_board/Core/Inc
)
target_include_directories(test_target_startup_node2 SYSTEM PRIVATE ${C542_BOARD}/generated/hal)
add_test(NAME target_startup_node2 COMMAND test_target_startup_node2)
set_tests_properties(target_startup_node2 PROPERTIES TIMEOUT 5)
function(add_g474_startup_check variant g474_entry)
    add_test(NAME target_startup_g474_${variant}
        COMMAND ${CMAKE_COMMAND}
            "-DMAIN_SOURCE=${PROJECT_SOURCE_DIR}/${g474_entry}/Core/Src/main.c"
            -P "${CMAKE_CURRENT_SOURCE_DIR}/hardware/check_node2_startup.cmake"
    )
endfunction()
add_g474_startup_check(root boards/g474_nucleo)
add_g474_startup_check(standalone nodes/node2_control_board)

add_target_startup_contract(3 node3_power_slab)

# CTest intersects independent -L filters, including --target, --node and --suite.
set_tests_properties(target_startup_node1 target_bsp_node1
    PROPERTIES LABELS "target;node:pi_shield;suite:bsp")
set_tests_properties(target_startup_node2 target_startup_g474_root target_startup_g474_standalone target_bsp_node2
    PROPERTIES LABELS "target;node:control_board;suite:bsp")
set_tests_properties(target_startup_node3 target_bsp_node3
    PROPERTIES LABELS "target;node:power_slab;suite:bsp")
foreach(contract IN ITEMS target_startup_node1 target_startup_node2 target_startup_node3
                          target_bsp_node1 target_bsp_node3)
    set_property(TEST ${contract} APPEND PROPERTY LABELS "build:test_${contract}")
endforeach()
set_property(TEST target_bsp_node2 target_startup_g474_root target_startup_g474_standalone
    APPEND PROPERTY LABELS "build:none")

# Test-time drift guard: the CMake test registry must agree with rov.toml.
find_program(PYTHON3_EXECUTABLE NAMES python3 python)
if(NOT PYTHON3_EXECUTABLE)
    message(FATAL_ERROR "python3/python not found; cannot run Python tests")
endif()
add_test(NAME test_registry_consistency
    COMMAND ${PYTHON3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/test_registry_consistency.py)
set_tests_properties(test_registry_consistency PROPERTIES LABELS "suite:shared;build:none")
add_test(NAME test_suite_manifest
    COMMAND ${PYTHON3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/test_suite_manifest.py --build-dir ${CMAKE_BINARY_DIR})
set_tests_properties(test_suite_manifest PROPERTIES LABELS "suite:shared;build:none")

add_executable(command_reference harness/command_reference.c)
target_link_libraries(command_reference PRIVATE rov_mocks)
add_test(NAME test_command_codec COMMAND
    ${PYTHON3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/check_command_codec.py $<TARGET_FILE:command_reference>)
set_tests_properties(test_command_codec PROPERTIES LABELS "suite:shared;build:command_reference" TIMEOUT 60)

# Host SIL Developer Sandbox / Scratchpad Target
if(NOT DEFINED SANDBOX_FILE OR SANDBOX_FILE STREQUAL "")
    set(SANDBOX_FILE "${CMAKE_CURRENT_SOURCE_DIR}/../sandbox/sandbox.c")
endif()
get_filename_component(SANDBOX_FILE_ABS "${SANDBOX_FILE}" ABSOLUTE)

add_executable(sil_sandbox
    sil_sandbox_main.c
    ${SANDBOX_FILE_ABS}
)
target_link_libraries(sil_sandbox PRIVATE
    rov_mocks
    rov_shared
    rov_drivers
)
if(NOT WIN32 OR MINGW)
    target_link_libraries(sil_sandbox PRIVATE m)
endif()

# Pi Gateway Kinematics & Gateway Host Verification
add_test(NAME test_pi_gateway_mix COMMAND pi_gateway --test-mix)
set_property(TEST test_pi_gateway_mix APPEND PROPERTY LABELS "suite:gateway" "node:pi_core" "build:pi_gateway")

x19_add_node_test(NAME test_spin_bench NODE control_board SUITE safety
    SOURCES test_spin_bench.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../sandbox
    LIBS rov_drivers
)

x19_add_node_test(NAME test_spin_dma NODE control_board SUITE safety
    SOURCES hardware/test_spin_dma.c
    INCLUDES ${CMAKE_CURRENT_SOURCE_DIR}/../sandbox hardware/fakes/spin
    LIBS rov_drivers
)
