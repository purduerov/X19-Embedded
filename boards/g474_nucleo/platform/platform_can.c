/**
 * @file platform_can.c
 * @brief NUCLEO-G474 platform FDCAN transport implementation.
 */

#include "can_interface.h"
#include "main.h"
#include "rov_can_protocol.h"
#include <string.h>

extern FDCAN_HandleTypeDef hfdcan1;

static can_rx_mode_t active_rx_mode;

bool can_init(can_rx_mode_t mode) {
    if (mode != CAN_RX_ALL_STANDARD && mode != CAN_RX_CONTROL_BOARD && mode != CAN_RX_SAFETY_ONLY)
        return false;
    if (hfdcan1.State == HAL_FDCAN_STATE_BUSY)
        return mode == active_rx_mode;

    uint32_t unmatched = FDCAN_ACCEPT_IN_RX_FIFO0;
    if (mode != CAN_RX_ALL_STANDARD) {
        if (hfdcan1.Init.StdFiltersNbr != ROV_CONTROL_FILTER_COUNT || hfdcan1.Init.ExtFiltersNbr != 0U)
            return false;
        unmatched = FDCAN_REJECT;
        FDCAN_FilterTypeDef filter = {.IdType = FDCAN_STANDARD_ID, .FilterType = FDCAN_FILTER_DUAL};
        for (unsigned i = 0; i < ROV_CONTROL_FILTER_COUNT; ++i) {
            filter.FilterIndex = i;
            /* Keep the safety pair out of the command queue, even under load. */
            if (i == ROV_SAFETY_FILTER_INDEX)
                filter.FilterConfig = FDCAN_FILTER_TO_RXFIFO1;
            else
                filter.FilterConfig = mode == CAN_RX_CONTROL_BOARD ? FDCAN_FILTER_TO_RXFIFO0 : FDCAN_FILTER_DISABLE;
            filter.FilterID1 = rov_control_filters[i][0];
            filter.FilterID2 = rov_control_filters[i][1];
            if (HAL_FDCAN_ConfigFilter(&hfdcan1, &filter) != HAL_OK)
                return false;
        }
    }
    if (HAL_FDCAN_ConfigGlobalFilter(&hfdcan1, unmatched, FDCAN_REJECT, FDCAN_REJECT_REMOTE, FDCAN_REJECT_REMOTE) !=
            HAL_OK ||
        HAL_FDCAN_ConfigTxDelayCompensation(&hfdcan1, 26, 0) != HAL_OK ||
        HAL_FDCAN_EnableTxDelayCompensation(&hfdcan1) != HAL_OK || HAL_FDCAN_Start(&hfdcan1) != HAL_OK) {
        return false;
    }
    active_rx_mode = mode;
    return true;
}

bool can_send(uint32_t id, const uint8_t *data, uint8_t len) {
    if (!data || len > 64 || id > 0x7FFU) {
        return false;
    }

    FDCAN_TxHeaderTypeDef tx_header = {0};
    tx_header.Identifier = id;
    tx_header.IdType = FDCAN_STANDARD_ID;
    tx_header.TxFrameType = FDCAN_DATA_FRAME;
    uint32_t dlc;
    if (len <= 8U) {
        /* G4 FDCAN DLC constants are unshifted codes (0..15), not shifted header fields. */
        dlc = (uint32_t)len;
    } else if (len <= 12U) {
        dlc = FDCAN_DLC_BYTES_12;
    } else if (len <= 16U) {
        dlc = FDCAN_DLC_BYTES_16;
    } else if (len <= 20U) {
        dlc = FDCAN_DLC_BYTES_20;
    } else if (len <= 24U) {
        dlc = FDCAN_DLC_BYTES_24;
    } else if (len <= 32U) {
        dlc = FDCAN_DLC_BYTES_32;
    } else if (len <= 48U) {
        dlc = FDCAN_DLC_BYTES_48;
    } else {
        dlc = FDCAN_DLC_BYTES_64;
    }
    tx_header.DataLength = dlc;
    tx_header.ErrorStateIndicator = FDCAN_ESI_ACTIVE;
    tx_header.BitRateSwitch = FDCAN_BRS_ON;
    tx_header.FDFormat = FDCAN_FD_CAN;
    tx_header.TxEventFifoControl = FDCAN_NO_TX_EVENTS;
    tx_header.MessageMarker = 0;

    /* The HAL copies complete words up to the rounded DLC, including for 2-byte frames. */
    uint8_t payload[64] = {0};
    memcpy(payload, data, len);
    return HAL_FDCAN_AddMessageToTxFifoQ(&hfdcan1, &tx_header, payload) == HAL_OK;
}

bool can_send_emergency(uint32_t id, const uint8_t *data, uint8_t len) {
    return can_send(id, data, len);
}

can_poll_result_t can_poll(uint32_t *id, uint8_t *data, uint8_t *len) {
    if (!hfdcan1.Instance || !id || !data || !len) {
        return CAN_POLL_ERROR;
    }

    uint32_t fifo = FDCAN_RX_FIFO1;
    uint32_t fill_level = HAL_FDCAN_GetRxFifoFillLevel(&hfdcan1, fifo);
    if (fill_level == 0U) {
        fifo = FDCAN_RX_FIFO0;
        fill_level = HAL_FDCAN_GetRxFifoFillLevel(&hfdcan1, fifo);
    }

    /* Observe safety loss even under continuous load. Keep servicing
     * queued stops before reporting an incomplete ordinary batch. */
    const uint32_t flags = hfdcan1.Instance->IR;
    if (flags & FDCAN_FLAG_RX_FIFO1_MESSAGE_LOST) {
        __HAL_FDCAN_CLEAR_FLAG(&hfdcan1, FDCAN_FLAG_RX_FIFO1_MESSAGE_LOST);
        return CAN_POLL_SAFETY_LOST;
    }
    if (fill_level == 0U) {
        if (flags & FDCAN_FLAG_RX_FIFO0_MESSAGE_LOST) {
            __HAL_FDCAN_CLEAR_FLAG(&hfdcan1, FDCAN_FLAG_RX_FIFO0_MESSAGE_LOST);
            return CAN_POLL_ERROR;
        }
        return CAN_POLL_EMPTY;
    }

    FDCAN_RxHeaderTypeDef rx_header;
    if (HAL_FDCAN_GetRxMessage(&hfdcan1, fifo, &rx_header, data) != HAL_OK) {
        return CAN_POLL_ERROR;
    }

    if (rx_header.IdType != FDCAN_STANDARD_ID || rx_header.RxFrameType != FDCAN_DATA_FRAME) {
        return CAN_POLL_IGNORED;
    }
    *id = rx_header.Identifier;
    uint32_t dlc_code = rx_header.DataLength & 0x0FU;
    static const uint8_t dlc_to_bytes[16] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64};
    *len = dlc_to_bytes[dlc_code];
    return CAN_POLL_FRAME;
}

bool can_is_bus_off(void) {
    FDCAN_ProtocolStatusTypeDef ps;
    if (HAL_FDCAN_GetProtocolStatus(&hfdcan1, &ps) == HAL_OK) {
        return ps.BusOff != 0;
    }
    return false;
}

void can_recover(void) {
    /* The hardware sets INIT on bus-off. Request resynchronization without
     * putting the HAL through its blocking Stop path or changing the filters. */
    if (hfdcan1.State == HAL_FDCAN_STATE_BUSY && can_is_bus_off())
        CLEAR_BIT(hfdcan1.Instance->CCCR, FDCAN_CCCR_INIT);
}

bool can_get_diagnostics(can_diagnostics_t *diag) {
    if (!diag) {
        return false;
    }
    memset(diag, 0, sizeof(*diag));

    FDCAN_ProtocolStatusTypeDef ps;
    if (HAL_FDCAN_GetProtocolStatus(&hfdcan1, &ps) == HAL_OK) {
        diag->last_error_code = (uint8_t)ps.LastErrorCode;
        diag->data_last_error_code = (uint8_t)ps.DataLastErrorCode;
        diag->bus_off = (ps.BusOff != 0);
        diag->error_passive = (ps.ErrorPassive != 0);
        diag->error_warning = (ps.Warning != 0);
    }

    FDCAN_ErrorCountersTypeDef ec;
    if (HAL_FDCAN_GetErrorCounters(&hfdcan1, &ec) == HAL_OK) {
        diag->tx_error_count = (uint8_t)ec.TxErrorCnt;
        diag->rx_error_count = (uint8_t)ec.RxErrorCnt;
    }

    diag->tx_fifo_free_level = (uint8_t)(hfdcan1.Instance->TXFQS & FDCAN_TXFQS_TFFL);
    return true;
}
