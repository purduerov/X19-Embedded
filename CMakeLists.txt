cmake_minimum_required(VERSION 3.22)
project(ROV-Embedded C ASM)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# Auto-detect ccache for fast rebuilds across targets
find_program(CCACHE_PROGRAM ccache)
if(CCACHE_PROGRAM)
    message(STATUS "ccache enabled: ${CCACHE_PROGRAM}")
    set(CMAKE_C_COMPILER_LAUNCHER "${CCACHE_PROGRAM}")
    set(CMAKE_CXX_COMPILER_LAUNCHER "${CCACHE_PROGRAM}")
endif()

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

enable_testing()

option(X19_SANITIZERS "Run host tests with address and undefined behavior sanitizers" OFF)
if(X19_SANITIZERS)
    if(CMAKE_CROSSCOMPILING OR NOT CMAKE_C_COMPILER_ID MATCHES "^(AppleClang|Clang|GNU)$")
        message(FATAL_ERROR "X19_SANITIZERS requires a native GCC or Clang toolchain")
    endif()
    set(X19_SANITIZER_FLAGS -fsanitize=address,undefined,float-cast-overflow)
    add_compile_options(${X19_SANITIZER_FLAGS} -fno-sanitize-recover=all -fno-omit-frame-pointer)
    add_link_options(${X19_SANITIZER_FLAGS})
endif()

# Ensure cached SANDBOX_FILE points to an existing file; fallback to sandbox/sandbox.c if deleted
if(DEFINED SANDBOX_FILE AND NOT EXISTS "${SANDBOX_FILE}")
    set(SANDBOX_FILE "${CMAKE_CURRENT_SOURCE_DIR}/sandbox/sandbox.c" CACHE FILEPATH "Sandbox source file" FORCE)
endif()

option(X19_BUILD_NODE1_ROOT
       "Build the Node 1 STM32C542 image in the root cross build (needs generated HAL/startup; see docs/target-integration-blockers.md)"
       OFF)
option(X19_BUILD_NODE2_ROOT
       "Build Node 2 using the root cross-compile toolchain"
       OFF)
option(X19_BUILD_NODE3_ROOT
       "Build the Node 3 STM32C542 image in the root cross build (needs generated HAL/startup; see docs/target-integration-blockers.md)"
       OFF)

# Strict compiler warnings for subsea embedded safety
add_compile_options(
    -Wall
    -Wextra
    -Wpedantic
    -Wshadow
    -Wdouble-promotion
    -Werror
    $<$<CONFIG:Release>:-O2>
    $<$<CONFIG:Debug>:-Og>
)

# The standalone GCC projects already emit .su files. Keep the root Arm
# presets inspectable with the same offline size command.
if(CMAKE_CROSSCOMPILING AND CMAKE_C_COMPILER_ID STREQUAL "GNU")
    add_compile_options($<$<COMPILE_LANGUAGE:C>:-fstack-usage>)
endif()

# Common include directories available across all targets
include_directories(
    ${CMAKE_CURRENT_SOURCE_DIR}/shared/include
    ${CMAKE_CURRENT_SOURCE_DIR}/drivers/include
)

# Add shared libraries
add_subdirectory(shared)
add_subdirectory(drivers)
add_subdirectory(services)

# The STM32 toolchains use Generic. A Windows cross-build produces
# desktop binaries and must never select the board or node images.
if(CMAKE_CROSSCOMPILING AND NOT WIN32)
    if(COMMAND x19_check_arm_flags)
        x19_check_arm_flags()
    endif()
    if((X19_BUILD_NODE1_ROOT OR X19_BUILD_NODE3_ROOT) AND NOT X19_ARM_CPU STREQUAL "cortex-m33")
        message(FATAL_ERROR "X19_BUILD_NODE1_ROOT and X19_BUILD_NODE3_ROOT require a C542 build. "
                            "See docs/target-integration-blockers.md.")
    endif()
    # A toolchain preset selects the architecture of all shared libraries.
    # Never mix M33 archives with the M4 bench executables.
    if(X19_ARM_CPU STREQUAL "cortex-m4")
        add_subdirectory(boards)
    elseif(X19_BUILD_NODE2_ROOT)
        message(FATAL_ERROR "The Node 2 root image is a G474 bench target. Use the arm-m4-debug or arm-m4-release preset.")
    endif()
    if(X19_BUILD_NODE1_ROOT)
        add_subdirectory(nodes/node1_pi_shield)
    endif()
    if(X19_BUILD_NODE2_ROOT)
        add_subdirectory(nodes/node2_control_board)
    endif()
    if(X19_BUILD_NODE3_ROOT)
        add_subdirectory(nodes/node3_power_slab)
    endif()
else()
    # Only the desktop gateway uses C++. Enabling it on bare metal also
    # makes CMake link a probe against the optional Arm C++ runtime.
    enable_language(CXX)
    add_subdirectory(tests)
    add_subdirectory(tools/pi_gateway)
endif()
