/**
 * @file platform_can.c
 * @brief STM32C542 HAL2 FDCAN1 transport implementation.
 * @organization Purdue ROV
 */

#include "can_interface.h"
#include "mx_fdcan1.h"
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

bool can_init(void) {
    g_hfdcan1 = mx_fdcan1_gethandle();
    if (g_hfdcan1 == NULL) {
        return false;
    }

    if (g_hfdcan1->global_state == HAL_FDCAN_STATE_ACTIVE) {
        return true;
    }

    return HAL_FDCAN_Start(g_hfdcan1) == HAL_OK;
}

bool can_send(uint32_t id, const uint8_t *data, uint8_t len) {
    if (g_hfdcan1 == NULL || data == NULL || len > 64U) {
        return false;
    }

    hal_fdcan_tx_header_t tx_header;
    tx_header.d64 = 0ULL;
    tx_header.b.identifier = id & 0x7FFU;
    tx_header.b.identifier_type = HAL_FDCAN_ID_STANDARD;
    tx_header.b.frame_type = HAL_FDCAN_FRAME_DATA;
    tx_header.b.data_length = len_to_dlc(len);
    tx_header.b.error_state_indicator = HAL_FDCAN_ERROR_STATE_IND_ACTIVE;
    tx_header.b.bit_rate_switch = HAL_FDCAN_BIT_RATE_SWITCH_ON;
    tx_header.b.frame_format = HAL_FDCAN_HEADER_FRAME_FORMAT_FD_CAN;
    tx_header.b.event_fifo_control = HAL_FDCAN_TX_EVENTS_FIFO_DISCARD;
    tx_header.b.message_marker = 0U;

    return HAL_FDCAN_ReqTransmitMsgFromFIFOQ(g_hfdcan1, &tx_header, data) == HAL_OK;
}

bool can_send_emergency(uint32_t id, const uint8_t *data, uint8_t len) {
    return can_send(id, data, len);
}

bool can_receive(uint32_t *id, uint8_t *data, uint8_t *len) {
    if (g_hfdcan1 == NULL || id == NULL || data == NULL || len == NULL) {
        return false;
    }

    uint32_t fill_level = 0U;
    HAL_FDCAN_GetRxFifoFillLevel(g_hfdcan1, HAL_FDCAN_RX_FIFO_0, &fill_level);
    if (fill_level == 0U) {
        return false;
    }

    hal_fdcan_rx_header_t rx_header;
    if (HAL_FDCAN_GetReceivedMessage(g_hfdcan1, HAL_FDCAN_RX_FIFO_0, &rx_header, data) != HAL_OK) {
        return false;
    }

    static const uint8_t dlc_to_bytes[16] = {0U, 1U, 2U, 3U, 4U, 5U, 6U, 7U, 8U, 12U, 16U, 20U, 24U, 32U, 48U, 64U};
    *id = rx_header.b.identifier;
    *len = dlc_to_bytes[(uint32_t)rx_header.b.data_length & 0x0FU];
    return true;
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
