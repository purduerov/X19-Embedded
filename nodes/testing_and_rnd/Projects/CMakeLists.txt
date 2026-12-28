cmake_minimum_required(VERSION 3.22)

#
# This file is generated only once,
# and is not re-generated if converter is called multiple times.
#
# User is free to modify the file as much as necessary
#

# Setup compiler settings
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS ON)


# Define the build type
if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE "Debug")
endif()

# Set the project name
set(CMAKE_PROJECT_NAME testing_and_rnd)

# Enable compile command to ease indexing with e.g. clangd
set(CMAKE_EXPORT_COMPILE_COMMANDS TRUE)

# Core project settings
project(${CMAKE_PROJECT_NAME})
message("Build type: " ${CMAKE_BUILD_TYPE})

# Enable CMake support for ASM and C languages
enable_language(C ASM)

# Create an executable object type
add_executable(${CMAKE_PROJECT_NAME})
set_target_properties(${CMAKE_PROJECT_NAME} PROPERTIES SUFFIX ".elf")

# Add STM32CubeMX generated sources
add_subdirectory(cmake/stm32cubemx)

# Existing project libraries
add_subdirectory(../../../shared ${CMAKE_BINARY_DIR}/shared)
add_subdirectory(../../../drivers ${CMAKE_BINARY_DIR}/drivers)
add_subdirectory(../../../services ${CMAKE_BINARY_DIR}/services)

# Share the F4 bench implementation with the root M4 build. Keep the Cube
# startup files from this project and link the platform as objects so that
# weak defaults from rov_shared cannot take precedence over a board routine.
set(F4_PLATFORM "${CMAKE_CURRENT_SOURCE_DIR}/../../../boards/f411_nucleo/platform")
add_library(rnd_platform OBJECT
    ${F4_PLATFORM}/bsp_f411.c
    ${F4_PLATFORM}/platform_gpio.c
    ${F4_PLATFORM}/platform_pwm.c
    ${F4_PLATFORM}/platform_can.c
    ${F4_PLATFORM}/platform_time.c
    ${F4_PLATFORM}/platform_i2c.c
)
target_link_libraries(rnd_platform PUBLIC stm32cubemx rov_services rov_drivers rov_shared)

function(configure_bench target)
    target_link_libraries(${target} rnd_platform rov_services rov_drivers rov_shared m)
    target_link_options(${target} PRIVATE
        -T "${CMAKE_CURRENT_SOURCE_DIR}/STM32F446xx_FLASH.ld"
        -Wl,-Map=${target}.map
        -Wl,--gc-sections
    )
endfunction()

set(NODE1 ../../node1_pi_shield/Core/Src/app.c)
set(NODE2 ../../node2_control_board/Core/Src/app.c)
set(NODE3 ../../node3_power_slab/Core/Src/app.c ../../node3_power_slab/Core/Src/power_sequence.c)

# Keep the three different app.h files local to their own application.
# The generated sources must always find the F4 main.h from stm32cubemx.
set_property(SOURCE ${NODE1} PROPERTY INCLUDE_DIRECTORIES "${CMAKE_CURRENT_SOURCE_DIR}/../../node1_pi_shield/Core/Inc")
set_property(SOURCE ${NODE2} PROPERTY INCLUDE_DIRECTORIES "${CMAKE_CURRENT_SOURCE_DIR}/../../node2_control_board/Core/Inc")
set_property(SOURCE ${NODE3} PROPERTY INCLUDE_DIRECTORIES "${CMAKE_CURRENT_SOURCE_DIR}/../../node3_power_slab/Core/Inc")

# The Cube project selects an application via Inc/bench_config.h.
target_sources(${CMAKE_PROJECT_NAME} PRIVATE ../Src/app.c ${NODE1} ${NODE2} ${NODE3})
target_compile_definitions(${CMAKE_PROJECT_NAME} PRIVATE X19_RND_SELECTOR)
target_link_options(${CMAKE_PROJECT_NAME} PRIVATE -u _printf_float)
configure_bench(${CMAKE_PROJECT_NAME})

# Dedicated IDE targets bypass the selector.
function(add_bench target)
    add_executable(${target} ${MX_Application_Src} ${ARGN})
    set_target_properties(${target} PROPERTIES SUFFIX "")
    target_link_libraries(${target} STM32_Drivers)
    configure_bench(${target})
endfunction()

add_bench(bench_node1_pi_shield.elf ${NODE1})
add_bench(bench_node2_control_board.elf ${NODE2})
add_bench(bench_node3_power_slab.elf ${NODE3})

if(NOT DEFINED SANDBOX_FILE OR SANDBOX_FILE STREQUAL "")
    set(SANDBOX_FILE "${CMAKE_CURRENT_SOURCE_DIR}/../../../sandbox/sandbox.c")
endif()
add_bench(bench_sandbox.elf "${SANDBOX_FILE}")
