# The software latch is tested in test_c542_outputs. Hardware cutoff requires
# a routed break input as well as timer setup. Never infer wiring from a fake.
file(READ "${C542_BOARD}/stm32c5_mx2.ioc2" project_config)
if(NOT project_config MATCHES [=["signal"[ \t]*:[ \t]*"TIM1_BKIN"]=])
    message(FATAL_ERROR "Node 2 has no TIM1_BKIN route in the C542 pin map. Verify an independent cutoff for both timer banks.")
endif()

file(READ "${C542_BOARD}/generated/hal/mx_tim1.c" tim_config)
if(NOT tim_config MATCHES "HAL_TIM_BREAK_EnableInput[ \t]*\\(")
    message(FATAL_ERROR "Node 2 has no TIM1 hardware break enabled in the generated timer setup.")
endif()
