/** @file mock_adc.h
 * @brief Bounded conversion from simulated analog values to register counts.
 */

#ifndef MOCK_ADC_H
#define MOCK_ADC_H

#include <math.h>
#include <stdint.h>

/* Clamp before casting. Out-of-range float-to-integer conversion is undefined.
 * A mock has no NaN register code. Use zero counts for that input and inject
 * transport failures explicitly through mock_bsp_i2c_set_fault(). */
static inline int32_t mock_adc_counts(float value, int32_t minimum, int32_t maximum) {
    if (isnan(value)) {
        return 0;
    }
    if (value <= minimum) {
        return minimum;
    }
    if (value >= maximum) {
        return maximum;
    }
    /* Use double so adding half a count preserves odd 24-bit integer values. */
    return (int32_t)(value < 0.0f ? (double)value - 0.5 : (double)value + 0.5);
}

#endif /* MOCK_ADC_H */
