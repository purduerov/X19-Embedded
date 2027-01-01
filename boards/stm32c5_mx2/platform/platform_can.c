/**
 * @file platform_can.c
 * @brief STM32C542 HAL2 FDCAN1 transport implementation.
 * @organization Purdue ROV
 */

#include "can_interface.h"
#include "mx_fdcan1.h"
#include "rov_can_protocol.h"
#include <string.h>

static hal_fdcan_handle_t *g_hfdcan1 = NULL;

static hal_fdcan_data_length_code_t len_to_dlc(uint8_t len) {
    if (len <= 8U) {
        return (hal_fdcan_data_length_code_t)len;
    }
    if (len <= 12U) {
        return HAL_FDCAN_DATA_LEN_FDCAN_12_BYTE;
    }
    if (len <= 16U) {
        return HAL_FDCAN_DATA_LEN_FDCAN_16_BYTE;
    }
    if (len <= 20U) {
        return HAL_FDCAN_DATA_LEN_FDCAN_20_BYTE;
    }
    if (len <= 24U) {
        return HAL_FDCAN_DATA_LEN_FDCAN_24_BYTE;
    }
    if (len <= 32U) {
        return HAL_FDCAN_DATA_LEN_FDCAN_32_BYTE;
    }
    if (len <= 48U) {
        return HAL_FDCAN_DATA_LEN_FDCAN_48_BYTE;
    }
    return HAL_FDCAN_DATA_LEN_FDCAN_64_BYTE;
}

bool can_init(can_rx_mode_t mode) {
    hal_fdcan_handle_t *bus = mx_fdcan1_gethandle();
    if (!bus || mode != CAN_RX_CONTROL_BOARD)
        return false;
    if (bus->global_state == HAL_FDCAN_STATE_ACTIVE)
        return g_hfdcan1 == bus;
    g_hfdcan1 = NULL;

    /* MX2 reserves the slots and rejects non-matches. Verify both before
     * enabling reception, even when the vendor parameter checks are off. */
    hal_fdcan_config_t config;
    hal_fdcan_global_filter_config_t policy;
    HAL_FDCAN_GetConfig(bus, &config);
    HAL_FDCAN_GetGlobalFilter(bus, &policy);
    if (config.std_filters_nbr != ROV_CONTROL_FILTER_COUNT || config.ext_filters_nbr != 0U ||
        policy.acceptance_non_matching_std != HAL_FDCAN_NO_MATCH_REJECT ||
        policy.acceptance_non_matching_ext != HAL_FDCAN_NO_MATCH_REJECT ||
        policy.acceptance_remote_std != HAL_FDCAN_REMOTE_REJECT ||
        policy.acceptance_remote_ext != HAL_FDCAN_REMOTE_REJECT)
        return false;

    hal_fdcan_filter_t filter = {.id_type = HAL_FDCAN_ID_STANDARD, .filter_type = HAL_FDCAN_FILTER_TYPE_DUAL};
    for (unsigned i = 0; i < ROV_CONTROL_FILTER_COUNT; ++i) {
        filter.filter_index = i;
        filter.filter_config =
            i == ROV_SAFETY_FILTER_INDEX ? HAL_FDCAN_FILTER_TO_RX_FIFO_1 : HAL_FDCAN_FILTER_TO_RX_FIFO_0;
        filter.filter_id1 = rov_control_filters[i][0];
        filter.filter_id2 = rov_control_filters[i][1];
        if (HAL_FDCAN_SetFilter(bus, &filter) != HAL_OK)
            return false;
    }

    /* 4 Mbit/s BRS, 36 time quanta per bit at 144 MHz, 75% sample point. */
    hal_fdcan_tx_delay_comp_config_t tdc_cfg = {.tx_delay_comp_offset = 27U, .tx_delay_comp_win_length = 0U};
    if (HAL_FDCAN_SetConfigTxDelayCompensation(bus, &tdc_cfg) != HAL_OK ||
        HAL_FDCAN_EnableTxDelayCompensation(bus) != HAL_OK || HAL_FDCAN_Start(bus) != HAL_OK)
        return false;
    g_hfdcan1 = bus;
    return true;
}

bool can_send(uint32_t id, const uint8_t *data, uint8_t len) {
    if (g_hfdcan1 == NULL || data == NULL || len > 64U || id > 0x7FFU) {
        return false;
    }

    uint8_t padded[64] = {0};
    if (len > 0U) {
        memcpy(padded, data, len);
    }

    hal_fdcan_tx_header_t tx_header;
    tx_header.d64 = 0ULL;
    tx_header.b.identifier = id;
    tx_header.b.identifier_type = HAL_FDCAN_ID_STANDARD;
    tx_header.b.frame_type = HAL_FDCAN_FRAME_DATA;
    tx_header.b.data_length = len_to_dlc(len);
    tx_header.b.error_state_indicator = HAL_FDCAN_ERROR_STATE_IND_ACTIVE;
    tx_header.b.bit_rate_switch = HAL_FDCAN_BIT_RATE_SWITCH_ON;
    tx_header.b.frame_format = HAL_FDCAN_HEADER_FRAME_FORMAT_FD_CAN;
    tx_header.b.event_fifo_control = HAL_FDCAN_TX_EVENTS_FIFO_DISCARD;
    tx_header.b.message_marker = 0U;

    return HAL_FDCAN_ReqTransmitMsgFromFIFOQ(g_hfdcan1, &tx_header, padded) == HAL_OK;
}

bool can_send_emergency(uint32_t id, const uint8_t *data, uint8_t len) {
    if (can_send(id, data, len)) {
        return true;
    }
    if (g_hfdcan1 == NULL || data == NULL || len > 64U || id > 0x7FFU) {
        return false;
    }

    /* Evict pending normal telemetry frames if the TX FIFO is saturated */
    (void)HAL_FDCAN_ReqAbortOfTxBuffer(g_hfdcan1, HAL_FDCAN_TX_BUFFER_ALL);
    for (uint32_t guard = 0U; guard < 1000U; guard++) {
        if (HAL_FDCAN_GetTxFifoFreeLevel(g_hfdcan1) != HAL_FDCAN_TX_FIFO_FREE_LEVEL_0) {
            break;
        }
    }
    return can_send(id, data, len);
}

can_poll_result_t can_poll(uint32_t *id, uint8_t *data, uint8_t *len) {
    if (g_hfdcan1 == NULL || id == NULL || data == NULL || len == NULL) {
        return CAN_POLL_ERROR;
    }

    uint32_t fill_level = 0U;
    hal_fdcan_rx_location_t fifo = HAL_FDCAN_RX_FIFO_1;
    HAL_FDCAN_GetRxFifoFillLevel(g_hfdcan1, fifo, &fill_level);
    if (fill_level == 0U) {
        fifo = HAL_FDCAN_RX_FIFO_0;
        HAL_FDCAN_GetRxFifoFillLevel(g_hfdcan1, fifo, &fill_level);
    }

    /* IR is write-one-to-clear. Only acknowledge the loss being reported.
     * Preserve queued stops ahead of ordinary loss. Never certify a clean
     * drain if a release may have been dropped. */
    FDCAN_GlobalTypeDef *bus = (FDCAN_GlobalTypeDef *)(uintptr_t)g_hfdcan1->instance;
    const uint32_t flags = bus->IR;
    if (flags & HAL_FDCAN_FLAG_RX_FIFO_1_MSG_LOST) {
        bus->IR = HAL_FDCAN_FLAG_RX_FIFO_1_MSG_LOST;
        return CAN_POLL_SAFETY_LOST;
    }
    if (fill_level == 0U) {
        if (flags & HAL_FDCAN_FLAG_RX_FIFO_0_MSG_LOST) {
            bus->IR = HAL_FDCAN_FLAG_RX_FIFO_0_MSG_LOST;
            return CAN_POLL_ERROR;
        }
        return CAN_POLL_EMPTY;
    }

    hal_fdcan_rx_header_t rx_header;
    if (HAL_FDCAN_GetReceivedMessage(g_hfdcan1, fifo, &rx_header, data) != HAL_OK) {
        return CAN_POLL_ERROR;
    }

    if (rx_header.b.identifier_type != HAL_FDCAN_ID_STANDARD || rx_header.b.frame_type != HAL_FDCAN_FRAME_DATA) {
        return CAN_POLL_IGNORED;
    }
    static const uint8_t dlc_to_bytes[16] = {0U, 1U, 2U, 3U, 4U, 5U, 6U, 7U, 8U, 12U, 16U, 20U, 24U, 32U, 48U, 64U};
    *id = rx_header.b.identifier;
    *len = dlc_to_bytes[(uint32_t)rx_header.b.data_length & 0x0FU];
    return CAN_POLL_FRAME;
}

bool can_is_bus_off(void) {
    if (g_hfdcan1 == NULL) {
        return false;
    }
    hal_fdcan_protocol_status_t ps;
    if (HAL_FDCAN_GetProtocolStatus(g_hfdcan1, &ps) == HAL_OK) {
        return ps.bus_off != HAL_FDCAN_BUS_OFF_FLAG_RESET;
    }
    return false;
}

void can_recover(void) {
    if (g_hfdcan1 != NULL) {
        (void)HAL_FDCAN_Recover(g_hfdcan1);
    }
}

bool can_get_diagnostics(can_diagnostics_t *diag) {
    if (diag == NULL || g_hfdcan1 == NULL) {
        return false;
    }
    memset(diag, 0, sizeof(*diag));

    hal_fdcan_protocol_status_t ps;
    if (HAL_FDCAN_GetProtocolStatus(g_hfdcan1, &ps) == HAL_OK) {
        diag->last_error_code = (uint8_t)ps.last_error_code;
        diag->data_last_error_code = (uint8_t)ps.data_last_error_code;
        diag->bus_off = (ps.bus_off != HAL_FDCAN_BUS_OFF_FLAG_RESET);
        diag->error_passive = (ps.error_status != HAL_FDCAN_ERROR_ACTIVE);
        diag->error_warning = (ps.error_warning != HAL_FDCAN_WARNING_ERROR_ALL_COUNTERS_UNDER_LIMIT);
    }

    hal_fdcan_error_counters_t ec;
    if (HAL_FDCAN_GetErrorCounters(g_hfdcan1, &ec) == HAL_OK) {
        diag->tx_error_count = (uint8_t)ec.tx_error_cnt;
        diag->rx_error_count = (uint8_t)ec.rx_error_cnt;
    }

    diag->tx_fifo_free_level = (uint8_t)HAL_FDCAN_GetTxFifoFreeLevel(g_hfdcan1);
    return true;
}
