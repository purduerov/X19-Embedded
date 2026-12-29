# The F411RE and F446RE use separate device support with the same bench pinout.
cmake_minimum_required(VERSION 3.22)
enable_language(C ASM)

add_subdirectory(cmake/stm32cubemx)
include(../bench/platform.cmake)
include(../bench/sandbox.cmake)

if(NOT DEFINED SANDBOX_FILE OR SANDBOX_FILE STREQUAL "")
    set(SANDBOX_FILE "${CMAKE_CURRENT_SOURCE_DIR}/../../sandbox/sandbox.c")
endif()
get_filename_component(SANDBOX_FILE_ABS "${SANDBOX_FILE}" ABSOLUTE)

function(add_f4_image board image)
    set(target "${board}_${image}.elf")
    get_target_property(core_sources ${board}_platform X19_CORE_SOURCES)
    get_target_property(linker_script ${board}_platform X19_LINKER_SCRIPT)
    add_executable(${target} ${core_sources} ${ARGN})
    target_include_directories(${target} BEFORE PRIVATE Core/Inc)
    target_compile_options(${target} PRIVATE
        -mcpu=cortex-m4 -mfpu=fpv4-sp-d16 -mfloat-abi=hard -mthumb)
    target_link_libraries(${target} PRIVATE rov_services ${board}_platform rov_shared rov_drivers m)
    set_property(TARGET ${target} APPEND PROPERTY LINK_DEPENDS "${linker_script}")
    target_link_options(${target} PRIVATE
        -mcpu=cortex-m4 -mfpu=fpv4-sp-d16 -mfloat-abi=hard -mthumb
        -T "${linker_script}" -Wl,-Map=${target}.map -Wl,--gc-sections)
endfunction()

function(add_f4_board board startup)
    add_library(${board}_platform OBJECT ${F4_PLATFORM_COMMON_SOURCES}
        Core/Src/gpio.c Core/Src/usart.c ${ARGN})
    target_include_directories(${board}_platform PUBLIC Core/Inc platform)
    target_link_libraries(${board}_platform PUBLIC stm32cubemx_${board} rov_shared)
    target_compile_features(${board}_platform PUBLIC c_std_11)
    target_compile_options(${board}_platform PRIVATE
        -mcpu=cortex-m4 -mfpu=fpv4-sp-d16 -mfloat-abi=hard -mthumb)
    # Both RE parts use the same 512 KiB flash / 128 KiB SRAM layout.
    x19_bench_image_files(${board}_platform "${startup}" stm32f4xx STM32F446xx_FLASH.ld)

    foreach(app IN ITEMS node1_pi_shield node2_control_board node3_power_slab)
        set(core "${CMAKE_CURRENT_SOURCE_DIR}/../../nodes/${app}/Core")
        add_f4_image(${board} ${app} "${core}/Src/app.c")
        target_include_directories(${board}_${app}.elf PRIVATE "${core}/Inc")
        if(app STREQUAL "node3_power_slab")
            target_sources(${board}_${app}.elf PRIVATE "${core}/Src/power_sequence.c")
        endif()
    endforeach()
    add_f4_image(${board} i2c_scanner ../../sandbox/i2c_scanner.c)
    target_compile_definitions(${board}_i2c_scanner.elf PRIVATE X19_I2C_SCANNER)
    add_f4_image(${board} sandbox "${SANDBOX_FILE_ABS}")
    x19_configure_sandbox(${board}_sandbox.elf "${SANDBOX_FILE_ABS}" X19_I2C_SCANNER)
endfunction()

add_f4_board(f411 Drivers/CMSIS/Device/ST/STM32F4xx/Source/Templates/gcc/startup_stm32f411xe.s
    platform/no_can.c)
add_f4_board(f446 startup_stm32f446xx.s platform/platform_can.c Core/Src/can.c)

# These historical targets refer to the F446 research board.
add_custom_target(testing_and_rnd.elf DEPENDS f446_i2c_scanner.elf)
foreach(app IN ITEMS node1_pi_shield node2_control_board node3_power_slab)
    add_custom_target(bench_${app}.elf DEPENDS f446_${app}.elf)
endforeach()
