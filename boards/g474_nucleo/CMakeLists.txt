# ==============================================================================
# Purdue ROV (X19-ROV) - ST NUCLEO-G474RE Hardware Target
# ==============================================================================

cmake_minimum_required(VERSION 3.22)
enable_language(C ASM)

add_subdirectory(cmake/stm32cubemx)

# Always link board implementations. With a static archive a driver can
# resolve its first BSP reference to the weak fallback in rov_shared.
add_library(g474_platform OBJECT
    platform/bsp_g474.c
    platform/platform_time.c
    platform/platform_i2c.c
    platform/platform_can.c
    platform/platform_gpio.c
    platform/platform_pwm.c
)

target_include_directories(g474_platform PUBLIC
    Core/Inc
    ${CMAKE_CURRENT_SOURCE_DIR}/../../shared/include
    ${CMAKE_CURRENT_SOURCE_DIR}/../../drivers/include
    ${CMAKE_CURRENT_SOURCE_DIR}/../../services/include
)

target_link_libraries(g474_platform PUBLIC
    stm32cubemx_g474
    rov_shared
    rov_drivers
    rov_services
    m
)

target_compile_features(g474_platform PUBLIC c_std_11)
target_compile_options(g474_platform PUBLIC -mcpu=cortex-m4 -mfpu=fpv4-sp-d16 -mfloat-abi=hard -mthumb)

# Helper function to generate an executable combining G474 platform + node app sources
function(add_g474_node_executable TARGET_NAME)
    add_executable(${TARGET_NAME}
        ${CMAKE_CURRENT_SOURCE_DIR}/startup_stm32g474xx.s
        ${CMAKE_CURRENT_SOURCE_DIR}/Core/Src/main.c
        ${CMAKE_CURRENT_SOURCE_DIR}/Core/Src/stm32g4xx_it.c
        ${CMAKE_CURRENT_SOURCE_DIR}/Core/Src/stm32g4xx_hal_msp.c
        ${CMAKE_CURRENT_SOURCE_DIR}/Core/Src/syscalls.c
        ${CMAKE_CURRENT_SOURCE_DIR}/Core/Src/sysmem.c
        ${ARGN}
    )
    target_include_directories(${TARGET_NAME} BEFORE PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/Core/Inc
    )
    target_compile_options(${TARGET_NAME} PRIVATE
        -mcpu=cortex-m4 -mfpu=fpv4-sp-d16 -mfloat-abi=hard -mthumb
    )
    target_link_libraries(${TARGET_NAME} PRIVATE
        rov_services
        g474_platform
        STM32_Drivers_G474
        stm32cubemx_g474
        rov_shared
        rov_drivers
        m
    )
    target_link_options(${TARGET_NAME} PRIVATE
        -mcpu=cortex-m4 -mfpu=fpv4-sp-d16 -mfloat-abi=hard -mthumb
        -T "${CMAKE_CURRENT_SOURCE_DIR}/STM32G474xx_FLASH.ld"
        -Wl,-Map=${TARGET_NAME}.map
        -Wl,--gc-sections
        -u _printf_float
    )
endfunction()

# The normal SWD images keep the full flash range. Build CAN applications
# explicitly so an offset binary can never replace an ordinary CLI output.
foreach(node IN ITEMS node1_pi_shield node2_control_board node3_power_slab)
    set(core "${CMAKE_CURRENT_SOURCE_DIR}/../../nodes/${node}/Core")
    set(sources "${core}/Src/app.c")
    if(node STREQUAL "node3_power_slab")
        list(APPEND sources "${core}/Src/power_sequence.c")
    endif()

    add_g474_node_executable(g474_${node}.elf ${sources})
    target_include_directories(g474_${node}.elf PRIVATE "${core}/Inc")

    set(app "g474_${node}_app")
    # Compile SystemInit for this target alone. The ordinary system object
    # remains in the HAL archive for the SWD, scanner and sandbox images.
    add_g474_node_executable(${app}.elf ${sources} Core/Src/system_stm32g4xx.c)
    set_property(TARGET ${app}.elf PROPERTY EXCLUDE_FROM_ALL TRUE)
    target_include_directories(${app}.elf PRIVATE "${core}/Inc")
    target_compile_definitions(${app}.elf PRIVATE USER_VECT_TAB_ADDRESS VECT_TAB_OFFSET=0x4000U)
    target_link_options(${app}.elf BEFORE PRIVATE "-Wl,--defsym=X19_BOOT_OFFSET=0x4000")
    add_custom_command(OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/${app}.bin"
        COMMAND "${CMAKE_OBJCOPY}" -O binary "$<TARGET_FILE:${app}.elf>" "${app}.bin"
        DEPENDS ${app}.elf VERBATIM)
    add_custom_target(${app} DEPENDS "${CMAKE_CURRENT_BINARY_DIR}/${app}.bin")
endforeach()

# 4. R&D / Sandbox Target
if(NOT DEFINED SANDBOX_FILE OR SANDBOX_FILE STREQUAL "")
    set(SANDBOX_FILE "${CMAKE_CURRENT_SOURCE_DIR}/../../sandbox/sandbox.c")
endif()
get_filename_component(SANDBOX_FILE_ABS "${SANDBOX_FILE}" ABSOLUTE)

add_g474_node_executable(g474_sandbox.elf
    "${SANDBOX_FILE_ABS}"
)
get_filename_component(SANDBOX_DIR "${SANDBOX_FILE_ABS}" DIRECTORY)
target_include_directories(g474_sandbox.elf PRIVATE
    "${SANDBOX_DIR}"
)

# 5. Diagnostic I2C Scanner
add_g474_node_executable(g474_i2c_scanner.elf
    "../../nodes/testing_and_rnd/Src/diagnostic_i2c_scan.c"
)
