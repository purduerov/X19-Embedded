# file-format: 1.0.0
cmake_minimum_required(VERSION 3.30)

set(CMAKE_EXPORT_COMPILE_COMMANDS TRUE)
set(CMAKE_C_COMPILER_FORCED TRUE)
set(CMAKE_CXX_COMPILER_FORCED TRUE)

include(cmake/target.cmake)
include(cmake/${TOOLCHAIN_FILE})

project(stm32c5_mx2)
add_executable(stm32c5_mx2)
enable_language(C CXX ASM)
include(cmake/files.cmake)
include(cmake/flags.cmake)
include(cmake/components.cmake)

# The vehicle must link its own board support. Never include rov_bsp_stub.c.
target_sources(${CMAKE_PROJECT_NAME} PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/platform/platform_bsp.c
  ${CMAKE_CURRENT_SOURCE_DIR}/platform/platform_can.c
  ${CMAKE_CURRENT_SOURCE_DIR}/platform/platform_dshot.c
  ${CMAKE_CURRENT_SOURCE_DIR}/platform/platform_rtt.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../shared/src/rov_bsp_i2c.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../shared/src/rov_can_protocol.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../shared/src/rov_i2c_recovery.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../shared/src/rov_pwm_ramp.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../shared/src/rov_safety.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../shared/src/rov_timesync.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../drivers/src/bmi270.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../drivers/src/imu_attitude.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../drivers/src/dshot.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../drivers/src/ms5837.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../services/src/actuator_service.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../services/src/safety_service.c
  ${CMAKE_CURRENT_SOURCE_DIR}/../../nodes/node2_control_board/Core/Src/app.c
)

target_include_directories(${CMAKE_PROJECT_NAME} PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/platform
  ${CMAKE_CURRENT_SOURCE_DIR}/../../shared/include
  ${CMAKE_CURRENT_SOURCE_DIR}/../../drivers/include
  ${CMAKE_CURRENT_SOURCE_DIR}/../../services/include
  ${CMAKE_CURRENT_SOURCE_DIR}/../../nodes/node2_control_board/Core/Inc
)

target_compile_definitions(${CMAKE_PROJECT_NAME} PUBLIC
  # Add additional defined symbols here
)

target_compile_options(${CMAKE_PROJECT_NAME} PUBLIC
  # Add additional compiler flags here
)

target_link_options(${CMAKE_PROJECT_NAME} PUBLIC
  # Add additional linker flags here
)

target_link_directories(${CMAKE_PROJECT_NAME} PUBLIC
  # Add additional linker search directories here
)

target_link_libraries(${CMAKE_PROJECT_NAME}
  m
)

# HAL provides weak IRQ and error callbacks, so linking alone cannot verify them.
set(symbol_check "${CMAKE_CURRENT_SOURCE_DIR}/../../cmake/check_firmware_symbols.cmake")
set_property(TARGET ${CMAKE_PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS "${symbol_check}")
add_custom_command(TARGET ${CMAKE_PROJECT_NAME} POST_BUILD
  COMMAND "${CMAKE_COMMAND}" "-DNM=${CMAKE_NM}" "-DIMAGE=$<TARGET_FILE:${CMAKE_PROJECT_NAME}>"
          -DPROFILE=c542 -DNODE=2 -P "${symbol_check}"
  VERBATIM
)
