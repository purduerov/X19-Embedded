/* Byte and two's-complement decoding for fixed-width sensor registers. */
#ifndef ROV_REGISTER_DECODE_H
#define ROV_REGISTER_DECODE_H

#include <stdint.h>

static inline uint16_t read_u16_be(const uint8_t *p) {
    return (uint16_t)(((uint32_t)p[0] << 8U) | p[1]);
}

static inline uint16_t read_u16_le(const uint8_t *p) {
    return (uint16_t)(((uint32_t)p[1] << 8U) | p[0]);
}

static inline uint32_t read_u24_be(const uint8_t *p) {
    return ((uint32_t)p[0] << 16U) | ((uint32_t)p[1] << 8U) | p[2];
}

/* Low 1..16 bits, with a fixed width supplied by the register layout.
 * Flip the sign bit to bias the field by half its range, then subtract
 * that bias in int32_t. Only narrow after the signed result fits. */
static inline int16_t decode_signed_field(uint32_t word, unsigned width) {
    uint32_t sign = UINT32_C(1) << (width - 1U);
    uint32_t field = word & (2U * sign - 1U);
    return (int16_t)((int32_t)(field ^ sign) - (int32_t)sign);
}

static inline int16_t read_s16_be(const uint8_t *p) {
    return decode_signed_field(read_u16_be(p), 16U);
}

static inline int16_t read_s16_le(const uint8_t *p) {
    return decode_signed_field(read_u16_le(p), 16U);
}

static inline int16_t read_s12_be_msb(const uint8_t *p) {
    return decode_signed_field((uint32_t)read_u16_be(p) >> 4U, 12U);
}

#endif
