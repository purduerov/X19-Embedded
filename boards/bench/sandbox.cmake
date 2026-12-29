# Shared by the root, standalone and generated development projects.
# The optional third argument names the F446 startup guard for PB8/PB9.
function(x19_configure_sandbox target source)
    get_filename_component(path "${source}" REALPATH)
    get_filename_component(dir "${path}" DIRECTORY)
    get_filename_component(example "${path}" NAME)
    target_include_directories(${target} PRIVATE "${dir}")

    # Keep decimal readouts for the sensor samples and user-provided sources.
    # Avoid forcing newlib-nano's float formatter into passive and integer-only images.
    get_filename_component(samples "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../../sandbox" REALPATH)
    set(integer_only sandbox.c passive_hold.c spin_only.c spin_hwtimer.c i2c_scanner.c
        multinode_can.c test_transceiver.c stm32c5_led_blink.c)
    if(NOT dir STREQUAL samples OR NOT example IN_LIST integer_only)
        target_link_options(${target} PRIVATE "SHELL:-u _printf_float")
    endif()

    set(i2c_examples i2c_scanner.c test_bme280.c test_ms5837.c)
    if(ARGC GREATER 2 AND example IN_LIST i2c_examples)
        target_compile_definitions(${target} PRIVATE "${ARGV2}")
    endif()
endfunction()
