set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_SYSTEM_PROCESSOR arm)

set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)

# Auto-detect ccache for cross-compilation caching
find_program(CCACHE_PROGRAM ccache)
if(CCACHE_PROGRAM)
    set(CMAKE_C_COMPILER_LAUNCHER "${CCACHE_PROGRAM}")
    set(CMAKE_CXX_COMPILER_LAUNCHER "${CCACHE_PROGRAM}")
endif()

# Auto-detect arm-none-eabi-gcc from PATH or standard install paths
find_program(ARM_GCC_EXECUTABLE arm-none-eabi-gcc
    PATHS
        "C:/ST/STM32CubeCLT_1.22.0/GNU-tools-for-STM32/bin"
        "C:/Program Files (x86)/Arm GNU Toolchain arm-none-eabi/14.2 rel1/bin"
        "C:/ST/STM32CubeCLT/GNU-tools-for-STM32/bin"
        "C:/Program Files (x86)/Arm GNU Toolchain arm-none-eabi/*/bin"
        "C:/Program Files/Arm GNU Toolchain arm-none-eabi/*/bin"
        "C:/Program Files (x86)/GNU Arm Embedded Toolchain/*/bin"
        "C:/Program Files/GNU Arm Embedded Toolchain/*/bin"
        "/Applications/ArmGNUToolchain/*/arm-none-eabi/bin"
        "/opt/st/stm32cubeclt*/GNU-tools-for-STM32/bin"
        "/opt/arm-none-eabi/bin"
        "/usr/bin"
)

if(ARM_GCC_EXECUTABLE)
    get_filename_component(ARM_TOOLCHAIN_BIN_DIR "${ARM_GCC_EXECUTABLE}" DIRECTORY)
    find_program(ARM_GXX_EXECUTABLE arm-none-eabi-g++ HINTS "${ARM_TOOLCHAIN_BIN_DIR}")
    find_program(ARM_OBJCOPY arm-none-eabi-objcopy HINTS "${ARM_TOOLCHAIN_BIN_DIR}")
    find_program(ARM_OBJDUMP arm-none-eabi-objdump HINTS "${ARM_TOOLCHAIN_BIN_DIR}")
    find_program(ARM_SIZE arm-none-eabi-size HINTS "${ARM_TOOLCHAIN_BIN_DIR}")

    set(CMAKE_C_COMPILER "${ARM_GCC_EXECUTABLE}")
    set(CMAKE_ASM_COMPILER "${ARM_GCC_EXECUTABLE}")
    if(ARM_GXX_EXECUTABLE)
        set(CMAKE_CXX_COMPILER "${ARM_GXX_EXECUTABLE}")
    else()
        set(CMAKE_CXX_COMPILER arm-none-eabi-g++)
    endif()
    if(ARM_OBJCOPY)
        set(CMAKE_OBJCOPY "${ARM_OBJCOPY}")
    endif()
    if(ARM_OBJDUMP)
        set(CMAKE_OBJDUMP "${ARM_OBJDUMP}")
    endif()
    if(ARM_SIZE)
        set(CMAKE_SIZE "${ARM_SIZE}")
    endif()
else()
    set(CMAKE_C_COMPILER arm-none-eabi-gcc)
    set(CMAKE_CXX_COMPILER arm-none-eabi-g++)
    set(CMAKE_ASM_COMPILER arm-none-eabi-gcc)
    set(CMAKE_OBJCOPY arm-none-eabi-objcopy)
    set(CMAKE_OBJDUMP arm-none-eabi-objdump)
    set(CMAKE_SIZE arm-none-eabi-size)
endif()

# Parameterized CPU/FPU flags (defaults to STM32C542CCT6 Cortex-M33 + FPv5-SP-D16;
# override via -DX19_ARM_CPU=cortex-m4 -DX19_ARM_FPU=fpv4-sp-d16 for F4/G4 bench boards)
set(X19_ARM_CPU "cortex-m33" CACHE STRING "Target ARM Cortex-M CPU for arm-none-eabi-gcc")
set(X19_ARM_FPU "fpv5-sp-d16" CACHE STRING "Target ARM FPU (leave empty for soft-float cores)")

set(X19_ARM_FLAGS "-mcpu=${X19_ARM_CPU} -mthumb")
if(X19_ARM_FPU)
    string(APPEND X19_ARM_FLAGS " -mfpu=${X19_ARM_FPU} -mfloat-abi=hard")
endif()

set(CMAKE_C_FLAGS_INIT "${X19_ARM_FLAGS} -fdata-sections -ffunction-sections")
set(CMAKE_CXX_FLAGS_INIT "${X19_ARM_FLAGS} -fdata-sections -ffunction-sections -fno-exceptions -fno-rtti")
set(CMAKE_ASM_FLAGS_INIT "${X19_ARM_FLAGS} -x assembler-with-cpp")
set(CMAKE_EXE_LINKER_FLAGS_INIT "${X19_ARM_FLAGS} -Wl,--gc-sections --specs=nano.specs --specs=nosys.specs")

# Run after project(). The *_INIT defaults only seed a new cache. Changing
# presets in the same directory can otherwise mix M33 libraries with M4 code.
function(x19_check_arm_flags)
    if(X19_ARM_CPU STREQUAL "cortex-m4" AND NOT X19_ARM_FPU STREQUAL "fpv4-sp-d16")
        message(FATAL_ERROR "The F4 and G4 bench images require X19_ARM_FPU=fpv4-sp-d16. Use an arm-m4 preset.")
    endif()
    string(TOUPPER "${CMAKE_BUILD_TYPE}" config)
    separate_arguments(expected NATIVE_COMMAND "${X19_ARM_FLAGS}")
    list(SORT expected)
    foreach(key CMAKE_C_FLAGS CMAKE_ASM_FLAGS CMAKE_EXE_LINKER_FLAGS)
        separate_arguments(flags NATIVE_COMMAND "${${key}} ${${key}_${config}}")
        list(FILTER flags INCLUDE REGEX "^-m(cpu=|arch=|fpu=|float-abi=|thumb$|arm$)")
        if(key STREQUAL "CMAKE_EXE_LINKER_FLAGS")
            # The C compiler driver also passes its architecture at link time.
            list(APPEND flags ${expected})
        endif()
        list(REMOVE_DUPLICATES flags)
        list(SORT flags)
        if(NOT flags STREQUAL expected)
            message(FATAL_ERROR
                "${key} or ${key}_${config} in ${CMAKE_BINARY_DIR} has incompatible target flags [${flags}]. "
                "Expected ${X19_ARM_FLAGS}. Select a fresh build directory for this preset.")
        endif()
    endforeach()
endfunction()

set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)

set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
