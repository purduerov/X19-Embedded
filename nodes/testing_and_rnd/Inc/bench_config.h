/**
 * @file bench_config.h
 * @brief Dev Board Bench Application Selector.
 *
 * Uncomment exactly ONE of the lines below to select which vehicle node
 * logic runs on the NUCLEO-F446RE development board.
 */

#ifndef BENCH_CONFIG_H
#define BENCH_CONFIG_H

/* =========================================================================
 * Select Active Node on Dev Board Bench (Uncomment ONE):
 * ========================================================================= */
// #define BENCH_APP_NODE1_PI_SHIELD /* Node 1: BME280, leak probes, 10 Hz CAN telemetry */
// #define BENCH_APP_NODE2_CONTROL  /* Node 2: no DShot output on this board */
// #define BENCH_APP_NODE3_POWER    /* Node 3: synthetic rail readings, no brick control */
#define BENCH_APP_RND_SCANNER /* Testing: I2C scanner on PB8/PB9, CAN1 disabled */

#if (defined(BENCH_APP_NODE1_PI_SHIELD) + defined(BENCH_APP_NODE2_CONTROL) + defined(BENCH_APP_NODE3_POWER) +          \
     defined(BENCH_APP_RND_SCANNER)) != 1
#error "Select exactly one bench application in bench_config.h"
#endif

#endif /* BENCH_CONFIG_H */
