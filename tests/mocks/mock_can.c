/**
 * @file mock_can.c
 * @brief In-memory Multi-Node CAN FD Bus Simulator Implementation.
 * @organization Purdue ROV
 */

#include "mock_can.h"
#include "bsp.h"
#include "rov_can_protocol.h"
#include <string.h>

typedef struct {
    mock_can_frame_t queue[MOCK_CAN_QUEUE_SIZE];
    uint8_t head;
    uint8_t count;
    bool lost;
} mock_can_fifo_t;

typedef struct {
    mock_can_fifo_t normal;
    mock_can_fifo_t safety;
    can_rx_mode_t rx_mode;
    bool fdcan_depth;
    bool is_bus_off;
    bool rx_fail;
    unsigned reads_until_failure;
    bool tx_fail;
} mock_node_bus_state_t;

static mock_node_bus_state_t g_nodes[MOCK_CAN_MAX_NODES];
static mock_can_frame_t g_bus_history[MOCK_CAN_HISTORY_SIZE];
static uint32_t g_total_tx_count = 0;
static uint32_t g_drop_counter = 0;
static rov_node_id_t g_current_node = ROV_NODE_CONTROL_BOARD;

static uint8_t node_to_index(rov_node_id_t node) {
    switch (node) {
    case ROV_NODE_PI_CORE:
        return 0;
    case ROV_NODE_PI_SHIELD:
        return 1;
    case ROV_NODE_CONTROL_BOARD:
        return 2;
    case ROV_NODE_POWER_SLAB:
        return 3;
    case ROV_NODE_USB_HUB:
        return 4;
    default:
        return 0;
    }
}

void mock_can_reset(void) {
    memset(g_nodes, 0, sizeof(g_nodes));
    memset(g_bus_history, 0, sizeof(g_bus_history));
    g_total_tx_count = 0;
    g_drop_counter = 0;
    g_current_node = ROV_NODE_CONTROL_BOARD;
}

void mock_can_set_current_node(rov_node_id_t node_id) {
    g_current_node = node_id;
}

rov_node_id_t mock_can_get_current_node(void) {
    return g_current_node;
}

void mock_can_use_fdcan_depth(void) {
    g_nodes[node_to_index(g_current_node)].fdcan_depth = true;
}

void mock_can_mark_safety_loss(rov_node_id_t target_node) {
    g_nodes[node_to_index(target_node)].safety.lost = true;
}

static bool enqueue_node_frame(uint8_t node_idx, const mock_can_frame_t *frame) {
    mock_node_bus_state_t *st = &g_nodes[node_idx];
    if (st->is_bus_off)
        return false;
    mock_can_fifo_t *fifo = &st->normal;
    if (st->rx_mode != CAN_RX_ALL_STANDARD) {
        unsigned i = 0;
        while (i < ROV_CONTROL_FILTER_COUNT && frame->id != rov_control_filters[i][0] &&
               frame->id != rov_control_filters[i][1])
            ++i;
        if (i == ROV_SAFETY_FILTER_INDEX)
            fifo = &st->safety;
        else if (i == ROV_CONTROL_FILTER_COUNT || st->rx_mode == CAN_RX_SAFETY_ONLY)
            return false;
    }
    /* Keep the larger queue available for the receive budget stress tests. */
    if (fifo->count >= (fifo == &st->safety || st->fdcan_depth ? 3U : MOCK_CAN_QUEUE_SIZE)) {
        fifo->lost = true;
        return false;
    }
    fifo->queue[(fifo->head + fifo->count) % MOCK_CAN_QUEUE_SIZE] = *frame;
    ++fifo->count;
    return true;
}

static bool valid_frame_arguments(uint32_t id, const uint8_t *data, uint8_t len) {
    /* Keep the exact test length so malformed DLCs can exercise the decoder. */
    return id <= 0x7FFU && data != NULL && len <= MOCK_CAN_MAX_FRAME_SIZE;
}

bool mock_can_inject_node_rx(rov_node_id_t target_node, uint32_t id, const uint8_t *data, uint8_t len) {
    if (!valid_frame_arguments(id, data, len)) {
        return false;
    }
    mock_can_frame_t frame;
    memset(&frame, 0, sizeof(frame));
    frame.id = id;
    frame.len = len;
    frame.sender = ROV_NODE_BROADCAST;
    frame.timestamp_ms = time_get_ms();
    memcpy(frame.data, data, len);
    return enqueue_node_frame(node_to_index(target_node), &frame);
}

bool mock_can_inject_rx(uint32_t id, const uint8_t *data, uint8_t len) {
    return mock_can_inject_node_rx(g_current_node, id, data, len);
}

uint32_t mock_can_get_tx_count(void) {
    return g_total_tx_count;
}

bool mock_can_get_last_tx(uint32_t *id, uint8_t *data, uint8_t *len) {
    if (g_total_tx_count == 0) {
        return false;
    }
    uint32_t idx = (g_total_tx_count - 1) % MOCK_CAN_HISTORY_SIZE;
    if (id)
        *id = g_bus_history[idx].id;
    if (len)
        *len = g_bus_history[idx].len;
    if (data && g_bus_history[idx].len > 0) {
        memcpy(data, g_bus_history[idx].data, g_bus_history[idx].len);
    }
    return true;
}

bool mock_can_find_latest_tx(uint32_t target_id, uint8_t *data, uint8_t *len) {
    if (g_total_tx_count == 0) {
        return false;
    }
    uint32_t search_limit = (g_total_tx_count < MOCK_CAN_HISTORY_SIZE) ? g_total_tx_count : MOCK_CAN_HISTORY_SIZE;
    for (uint32_t i = 0; i < search_limit; i++) {
        uint32_t idx = (g_total_tx_count - 1 - i) % MOCK_CAN_HISTORY_SIZE;
        if (g_bus_history[idx].id == target_id) {
            if (len)
                *len = g_bus_history[idx].len;
            if (data && g_bus_history[idx].len > 0) {
                memcpy(data, g_bus_history[idx].data, g_bus_history[idx].len);
            }
            return true;
        }
    }
    return false;
}

uint32_t mock_can_count_tx_by_id(uint32_t target_id) {
    uint32_t count = 0;
    uint32_t search_limit = (g_total_tx_count < MOCK_CAN_HISTORY_SIZE) ? g_total_tx_count : MOCK_CAN_HISTORY_SIZE;
    for (uint32_t i = 0; i < search_limit; i++) {
        uint32_t idx = (g_total_tx_count - 1 - i) % MOCK_CAN_HISTORY_SIZE;
        if (g_bus_history[idx].id == target_id) {
            count++;
        }
    }
    return count;
}

void mock_can_set_bus_off(bool bus_off) {
    uint8_t cur_idx = node_to_index(g_current_node);
    /* New traffic is blocked by enqueue_node_frame. Leave both queues
     * intact so the application has to handle pre-fault traffic. */
    g_nodes[cur_idx].is_bus_off = bus_off;
}

void mock_can_set_rx_fail(bool fail) {
    mock_node_bus_state_t *st = &g_nodes[node_to_index(g_current_node)];
    st->rx_fail = fail;
    st->reads_until_failure = 0;
}

void mock_can_fail_rx_after(unsigned frames) {
    mock_can_set_rx_fail(true);
    g_nodes[node_to_index(g_current_node)].reads_until_failure = frames;
}

void mock_can_set_tx_fail(bool fail) {
    uint8_t cur_idx = node_to_index(g_current_node);
    g_nodes[cur_idx].tx_fail = fail;
}

void mock_can_set_drop_count(uint32_t count) {
    g_drop_counter = count;
}

/* ========================================================================== */
/* Hardware Abstraction Layer Implementation (can_interface.h)               */
/* ========================================================================== */

bool can_init(can_rx_mode_t mode) {
    g_nodes[node_to_index(g_current_node)].rx_mode = mode;
    return true;
}

bool can_send(uint32_t id, const uint8_t *data, uint8_t len) {
    uint8_t cur_idx = node_to_index(g_current_node);
    if (g_nodes[cur_idx].is_bus_off) {
        return false;
    }
    if (g_nodes[cur_idx].tx_fail) {
        return false;
    }
    if (!valid_frame_arguments(id, data, len)) {
        return false;
    }

    /* Simulate dropped frame if drop counter active */
    if (g_drop_counter > 0) {
        g_drop_counter--;
        return true; /* Physical transmission appeared to succeed to the MCU */
    }

    mock_can_frame_t frame;
    memset(&frame, 0, sizeof(frame));
    frame.id = id;
    frame.len = len;
    frame.sender = g_current_node;
    frame.timestamp_ms = time_get_ms();
    memcpy(frame.data, data, len);

    /* Record in bus history */
    uint32_t hist_idx = g_total_tx_count % MOCK_CAN_HISTORY_SIZE;
    g_bus_history[hist_idx] = frame;
    g_total_tx_count++;

    /* Broadcast to all other nodes */
    for (uint8_t i = 0; i < MOCK_CAN_MAX_NODES; i++) {
        if (i != cur_idx) {
            enqueue_node_frame(i, &frame);
        }
    }

    return true;
}

bool can_send_emergency(uint32_t id, const uint8_t *data, uint8_t len) {
    /* In SIL mock, emergency sends directly via can_send */
    return can_send(id, data, len);
}

can_poll_result_t can_poll(uint32_t *id, uint8_t *data, uint8_t *len) {
    if (!id || !data || !len) {
        return CAN_POLL_ERROR;
    }
    uint8_t cur_idx = node_to_index(g_current_node);
    mock_node_bus_state_t *st = &g_nodes[cur_idx];
    /* Stops take priority even when reading a backlog during bus-off. */
    if (st->safety.lost) {
        st->safety.lost = false;
        return CAN_POLL_SAFETY_LOST;
    }
    mock_can_fifo_t *fifo = st->safety.count ? &st->safety : &st->normal;
    if (fifo->count == 0) {
        if (st->normal.lost) {
            st->normal.lost = false;
            return CAN_POLL_ERROR;
        }
        return CAN_POLL_EMPTY;
    }
    if (st->rx_fail) {
        if (st->reads_until_failure == 0)
            return CAN_POLL_ERROR;
        --st->reads_until_failure;
    }

    mock_can_frame_t *frame = &fifo->queue[fifo->head];
    *id = frame->id;
    *len = frame->len;
    memcpy(data, frame->data, frame->len);

    fifo->head = (fifo->head + 1) % MOCK_CAN_QUEUE_SIZE;
    fifo->count--;
    return CAN_POLL_FRAME;
}

/* The mock models bus-off but has no hardware error counters. */
bool can_get_diagnostics(can_diagnostics_t *diag) {
    (void)diag;
    return false;
}

bool can_is_bus_off(void) {
    uint8_t cur_idx = node_to_index(g_current_node);
    return g_nodes[cur_idx].is_bus_off;
}

void can_recover(void) {
    uint8_t cur_idx = node_to_index(g_current_node);
    g_nodes[cur_idx].is_bus_off = false;
}
