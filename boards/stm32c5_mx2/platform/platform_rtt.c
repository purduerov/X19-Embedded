/**
 * @file platform_rtt.c
 * @brief SEGGER-compatible RTT over SWD for STM32C5 bare-metal printf().
 * @organization Purdue ROV
 */

#include <stdint.h>

typedef struct {
    const char *sName;
    char *pBuffer;
    uint32_t SizeOfBuffer;
    volatile uint32_t WrOff;
    volatile uint32_t RdOff;
    uint32_t Flags;
} rtt_buffer_up_t;

typedef struct {
    char acID[16];
    int32_t MaxNumUpBuffers;
    int32_t MaxNumDownBuffers;
    rtt_buffer_up_t aUp[1];
} rtt_cb_t;

static char s_rtt_up_buf[1024];

rtt_cb_t _SEGGER_RTT = {
    .acID = "SEGGER RTT",
    .MaxNumUpBuffers = 1,
    .MaxNumDownBuffers = 0,
    .aUp =
        {
            {
                .sName = "Terminal",
                .pBuffer = s_rtt_up_buf,
                .SizeOfBuffer = sizeof(s_rtt_up_buf),
                .WrOff = 0U,
                .RdOff = 0U,
                .Flags = 0U,
            },
        },
};

int __io_putchar(int ch) {
    uint32_t wr = _SEGGER_RTT.aUp[0].WrOff;
    uint32_t next = (wr + 1U) % sizeof(s_rtt_up_buf);

    if (next != _SEGGER_RTT.aUp[0].RdOff) {
        s_rtt_up_buf[wr] = (char)ch;
#if defined(__arm__) || defined(__thumb__)
        __asm volatile("dmb" : : : "memory");
#endif
        _SEGGER_RTT.aUp[0].WrOff = next;
    }

    return ch;
}
