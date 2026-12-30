# Check the final linked image, after archive selection and section garbage collection.
cmake_minimum_required(VERSION 3.22)
if(NOT DEFINED NM)
    find_program(NM arm-none-eabi-nm REQUIRED)
endif()
if(NOT PROFILE MATCHES "^(f411|f446|g4|c542)$" OR NOT NODE MATCHES "^[123]$" OR
   (PROFILE STREQUAL "c542" AND NOT NODE STREQUAL "2"))
    message(FATAL_ERROR "Expected PROFILE=f411/f446/g4 with NODE=1/2/3 or PROFILE=c542 with NODE=2")
endif()
# A library built for a different core can provide every expected symbol.
get_filename_component(tool_dir "${NM}" DIRECTORY)
find_program(objdump arm-none-eabi-objdump HINTS "${tool_dir}" REQUIRED)
set(ENV{LC_ALL} C)
execute_process(COMMAND "${objdump}" -f "${IMAGE}" OUTPUT_VARIABLE header COMMAND_ERROR_IS_FATAL ANY)
set(arch "armv7e-m")
if(PROFILE STREQUAL "c542")
    set(arch "armv8-m.main")
endif()
string(FIND "${header}" "architecture: ${arch}," arch_position)
if(arch_position LESS 0 OR NOT header MATCHES "file format elf32-littlearm")
    message(FATAL_ERROR "${IMAGE} needs a little-endian ${arch} ELF for ${PROFILE}")
endif()
execute_process(COMMAND "${NM}" --print-size --defined-only --extern-only "${IMAGE}"
    OUTPUT_VARIABLE symbols COMMAND_ERROR_IS_FATAL ANY)

# The two ST startup tables contain 102 and 113 32-bit vector entries
# respectively. A renamed copy of the other board's image must fail here.
if(PROFILE STREQUAL "f411")
    if(NOT symbols MATCHES "08000000 00000198 [Rr] g_pfnVectors(\r?\n|$)" OR
       symbols MATCHES " [TW] (CAN1_|HAL_CAN_|MX_CAN1_Init|HAL_PWREx_EnableOverDrive)")
        message(FATAL_ERROR "${IMAGE} needs F411 vectors and must not link CAN or OverDrive")
    endif()
elseif(PROFILE STREQUAL "f446")
    if(NOT symbols MATCHES "08000000 000001c4 [Rr] g_pfnVectors(\r?\n|$)" OR
       NOT symbols MATCHES " T MX_CAN1_Init(\r?\n|$)" OR
       NOT symbols MATCHES " T HAL_PWREx_EnableOverDrive(\r?\n|$)")
        message(FATAL_ERROR "${IMAGE} needs F446 vectors, CAN1 and OverDrive")
    endif()
endif()

if(PROFILE STREQUAL "g4" AND symbols MATCHES " [TW] HAL_TIM_PWM_Start(_DMA|_IT)?(\r?\n|$)")
    message(FATAL_ERROR "${IMAGE} links PWM startup on a development board")
endif()
if(PROFILE MATCHES "^(f411|f446|g4)$" AND symbols MATCHES " [TW] _printf_float(\r?\n|$)")
    message(FATAL_ERROR "${IMAGE} links the diagnostic float formatter in a node application")
endif()

set(required app_main node${NODE}_app_init node${NODE}_app_step
    bsp_dshot_set_frame bsp_init bsp_watchdog_init bsp_watchdog_kick SysTick_Handler time_get_ms
    bsp_emergency_brake_trip bsp_is_emergency_brake_tripped bsp_pwm_set_us bsp_solenoid_set
    can_init can_send can_is_bus_off can_recover
    bsp_i2c_probe bsp_i2c_read bsp_i2c_write bsp_i2c_mem_read)
if(NODE STREQUAL "1")
    list(APPEND required can_send_emergency bsp_leak_probe_read)
elseif(NODE STREQUAL "2")
    list(APPEND required can_poll time_get_us bsp_dshot_init bsp_dshot_service)
    if(PROFILE STREQUAL "c542")
        list(APPEND required HAL_TIM_ErrorCallback LPDMA1_CH0_IRQHandler LPDMA1_CH1_IRQHandler)
    endif()
else()
    list(APPEND required can_poll can_send_emergency bsp_get_logic_current_a bsp_power_brick_address
        bsp_power_brick_enable bsp_power_brick_disable_all bsp_get_logic_voltage_mv bsp_lm74700_status_ok)
endif()

foreach(name IN LISTS required)
    if(NOT symbols MATCHES " T ${name}(\r?\n|$)")
        message(FATAL_ERROR "${IMAGE} requires a strong definition of ${name}")
    endif()
endforeach()
if(symbols MATCHES " [Ww] ((bsp_|can_|time_|led_)[A-Za-z0-9_]+)")
    message(FATAL_ERROR "${IMAGE} unexpectedly uses weak ${CMAKE_MATCH_1}")
endif()
message(STATUS "${IMAGE} (${PROFILE}, node ${NODE}) passed. All board functions are strong.")
