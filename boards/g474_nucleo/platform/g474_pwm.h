#pragma once

#include <stdbool.h>

/* True only after all eight channels of the optional PWM bench have started. */
bool g474_pwm_ready(void);
