/**
 * @file can_interface.h
 * @brief Unified CAN Transport Abstraction Layer (HAL Wrapper / BSP).
 * @author Purdue ROV Embedded Team
 *
 * Standardized hardware abstraction layer. All node application logic
 * (main.c, control loops, state machines) must invoke these functions
 * instead of direct vendor ST HAL calls (HAL_CAN_... / HAL_FDCAN_...).
 */

#ifndef X19_CAN_INTERFACE_H
#define X19_CAN_INTERFACE_H

#ifdef __cplusplus
extern "C" {
#endif

#include <stdbool.h>
#include <stdint.h>

typedef enum { CAN_RX_ALL_STANDARD, CAN_RX_CONTROL_BOARD, CAN_RX_SAFETY_ONLY } can_rx_mode_t;

/**
 * @brief Initialize the CAN hardware peripheral, filters, and bit timings.
 * @param mode Select the standard-ID receive policy before starting the controller.
 * @return true if initialization and start succeeded, false otherwise.
 */
bool can_init(can_rx_mode_t mode);

/**
 * @brief Transmit a CAN frame (non-blocking).
 *
 * Automatically places the message into the highest-priority available hardware
 * transmit mailbox/FIFO. Handles transient mailbox exhaustion without blocking.
 *
 * @param id 11-bit standard CAN identifier (0x000 - 0x7FF).
 * @param data Pointer to payload data buffer.
 * @param len Payload length (0 to 8 bytes for classic CAN, up to 64 for CAN FD).
 * @return true if queued into hardware mailbox, false if mailbox full or error.
 */
bool can_send(uint32_t id, const uint8_t *data, uint8_t len);

/**
 * @brief Immediately submit a safety-critical CAN frame.
 *
 * This transmission path is reserved for time-critical safety messages such
 * as ROV_CAN_ID_EMERGENCY_BREAK (0x001).
 *
 * The hardware-specific implementation must bypass normal software telemetry
 * queues and submit the frame directly to the FDCAN hardware transmit resource.
 * Call from the main loop. The leak ISR cuts local power and records the cause.
 *
 * @param id 11-bit standard CAN identifier.
 * @param data Pointer to payload data buffer.
 * @param len Payload length.
 * @return true if submitted to the hardware transmit resource, false otherwise.
 */
bool can_send_emergency(uint32_t id, const uint8_t *data, uint8_t len);

typedef enum {
    CAN_POLL_EMPTY,      /**< Both receive queues were observed empty. */
    CAN_POLL_FRAME,      /**< A standard data frame was delivered. */
    CAN_POLL_IGNORED,    /**< A rejected entry was consumed. Keep polling within the budget. */
    CAN_POLL_ERROR,      /**< Lost ordinary traffic, failed read or invalid arguments. Invalidate this batch. */
    CAN_POLL_SAFETY_LOST /**< A lost safety frame could have been a stop. Latch the emergency. */
} can_poll_result_t;

/**
 * @brief Poll one receive entry, giving safety traffic priority where supported.
 * All three output pointers must be valid. Supply 64 bytes for data (8 on
 * classic CAN). Only CAN_POLL_FRAME supplies a valid ID, payload and byte count.
 */
can_poll_result_t can_poll(uint32_t *id, uint8_t *data, uint8_t *len);

/** Convenience for observers. Control loops need can_poll() to confirm an empty queue. */
static inline bool can_receive(uint32_t *id, uint8_t *data, uint8_t *len) {
    return can_poll(id, data, len) == CAN_POLL_FRAME;
}

/**
 * @brief Check if the CAN controller is currently in Bus-Off state.
 * @return true if Bus-Off is active, false if bus is healthy.
 */
bool can_is_bus_off(void);

/**
 * @brief Manually initiate bus recovery if trapped in Bus-Off state.
 */
void can_recover(void);

/* One state per controller, including when SIL runs three nodes in one process.
 * Allow automatic hardware recovery first. A restart request is not evidence
 * that the link is back. Only the next status read can establish that. */
typedef struct {
    bool offline;
    uint32_t last_attempt_ms;
} can_recovery_t;

static inline void can_service_bus_off(can_recovery_t *state, uint32_t now_ms) {
    if (!can_is_bus_off()) {
        state->offline = false;
    } else if (!state->offline) {
        state->offline = true;
        state->last_attempt_ms = now_ms;
    } else if (now_ms - state->last_attempt_ms >= 1000U) {
        state->last_attempt_ms = now_ms;
        can_recover();
    }
}

/**
 * @brief Diagnostic information from hardware CAN controller.
 */
typedef struct {
    uint8_t tx_error_count;       /**< Transmit Error Counter (TEC) */
    uint8_t rx_error_count;       /**< Receive Error Counter (REC) */
    uint8_t last_error_code;      /**< Last Error Code (0=None, 1=Stuff, 2=Form, 3=Ack, 4=Bit1, 5=Bit0, 6=CRC) */
    uint8_t data_last_error_code; /**< Data Phase Last Error Code */
    uint8_t tx_fifo_free_level;   /**< Available TX FIFO slots */
    bool bus_off;                 /**< Controller is in Bus-Off state */
    bool error_passive;           /**< Controller is in Error-Passive state */
    bool error_warning;           /**< Controller is in Error-Warning state */
} can_diagnostics_t;

/**
 * @brief Retrieve hardware CAN diagnostic status.
 * @param[out] diag Pointer to structure receiving diagnostics.

 * * @return true if diagnostics were populated, false if unavailable.
 */
bool can_get_diagnostics(can_diagnostics_t *diag);

#ifdef __cplusplus
}
#endif

#endif /* X19_CAN_INTERFACE_H */
