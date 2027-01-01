/**
 * @file platform_can.c
 * @brief NUCLEO-F411 / F446 platform CAN transport implementation.
 */

#include "can.h"
#include "can_interface.h"
#include "rov_can_protocol.h"
#include <string.h>

bool can_get_diagnostics(can_diagnostics_t *diag) {
    (void)diag;
    return false;
}

bool can_init(can_rx_mode_t mode) {
    if ((mode != CAN_RX_ALL_STANDARD && mode != CAN_RX_SAFETY_ONLY) || hcan1.Instance != CAN1) {
        /* Classic CAN cannot carry the Node 2 CAN FD commands. */
        return false;
    }

    /* A second HAL start while listening would fail. */
    if (hcan1.State == HAL_CAN_STATE_LISTENING) {
        return true;
    }

    CAN_FilterTypeDef filter = {0};
    filter.FilterBank = 0;
    filter.FilterScale = CAN_FILTERSCALE_32BIT;
    if (mode == CAN_RX_SAFETY_ONLY) {
        /* In list mode each 32-bit word holds an identifier. STID starts at bit 21. */
        filter.FilterMode = CAN_FILTERMODE_IDLIST;
        filter.FilterIdHigh = ROV_CAN_ID_EMERGENCY_BREAK << 5U;
        filter.FilterMaskIdHigh = ROV_CAN_ID_EFUSE_FAULT_ALERT << 5U;
    } else {
        filter.FilterMode = CAN_FILTERMODE_IDMASK;
        filter.FilterMaskIdLow = CAN_ID_EXT | CAN_RTR_REMOTE;
    }
    filter.FilterFIFOAssignment = CAN_RX_FIFO0;
    filter.FilterActivation = ENABLE;
    filter.SlaveStartFilterBank = 14;

    if (HAL_CAN_ConfigFilter(&hcan1, &filter) != HAL_OK) {
        return false;
    }

    if (HAL_CAN_Start(&hcan1) != HAL_OK) {
        return false;
    }

    return true;
}

bool can_send(uint32_t id, const uint8_t *data, uint8_t len) {
    if (hcan1.Instance != CAN1 || len > 8U || data == NULL || id > 0x7FFU) {
        return false;
    }

    CAN_TxHeaderTypeDef tx_header;
    tx_header.StdId = id;
    tx_header.RTR = CAN_RTR_DATA;
    tx_header.IDE = CAN_ID_STD;
    tx_header.DLC = len;
    tx_header.TransmitGlobalTime = DISABLE;

    /* bxCAN HAL loads both 32-bit data registers even for shorter frames. */
    uint8_t payload[8] = {0};
    memcpy(payload, data, len);
    uint32_t tx_mailbox;
    return HAL_CAN_AddTxMessage(&hcan1, &tx_header, payload, &tx_mailbox) == HAL_OK;
}

bool can_send_emergency(uint32_t id, const uint8_t *data, uint8_t len) {
    return can_send(id, data, len);
}

can_poll_result_t can_poll(uint32_t *id, uint8_t *data, uint8_t *len) {
    if (hcan1.Instance != CAN1 || !id || !data || !len) {
        return CAN_POLL_ERROR;
    }

    if (HAL_CAN_GetRxFifoFillLevel(&hcan1, CAN_RX_FIFO0) == 0) {
        return CAN_POLL_EMPTY;
    }

    CAN_RxHeaderTypeDef rx_header;
    if (HAL_CAN_GetRxMessage(&hcan1, CAN_RX_FIFO0, &rx_header, data) != HAL_OK) {
        return CAN_POLL_ERROR;
    }

    if (rx_header.IDE != CAN_ID_STD || rx_header.RTR != CAN_RTR_DATA || rx_header.DLC > 8U) {
        return CAN_POLL_IGNORED;
    }
    *id = rx_header.StdId;
    *len = (uint8_t)rx_header.DLC;
    return CAN_POLL_FRAME;
}

bool can_is_bus_off(void) {
    if (hcan1.Instance != CAN1) {
        return false;
    }
    return (hcan1.Instance->ESR & CAN_ESR_BOFF) != 0U;
}

void can_recover(void) {
    /* The F446 enables bxCAN AutoBusOff at initialization. No polling
     * stop/start sequence is required. The F411 has no CAN controller. */
}
