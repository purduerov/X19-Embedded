/**
 * @file sil_bridge_server.c
 * @brief Software-in-the-Loop (SIL) Cross-Platform CAN Bus TCP Bridge Server.
 * @organization Purdue ROV
 *
 * Runs the X19 subsea vehicle node state machines (Node 1 Pi Shield,
 * Node 2 Control Board, Node 3 Power Slab) at 100 Hz virtual or real-time clock.
 * Exposes a lightweight TCP framing protocol on 127.0.0.1:8765 allowing the
 * Raspberry Pi companion computer software (ZMQ bridges or Python scripts)
 * to transmit CAN ID 0x100 / 0x110 frames and receive 0x200 / 0x210 / 0x300 telemetry.
 *
 * Automatically keeps the simulation running and accepts new client connections
 * when a client reconnects or a dashboard refreshes.
 *
 * CLI flags:
 *   --port <N>            Listen on port N instead of default 8765.
 *   --cycles <N>          Exit after N simulation cycles (0 = run indefinitely).
 *   --quiet               Omit command and periodic tick logs for long runs.
 *   --fast-forward <N>    Run N cycles as fast as possible (no real-time sleep).
 *                         Physics engine is enabled. Useful for CI burn-in.
 *   --realtime            Pace the engine at true 100 Hz wall clock (default).
 *   --logical             Run the engine as fast as the host allows (no sleep).
 *                         Timing-sensitive checks (arming gate, slew ramps) are
 *                         unobservable at speed; the 3000 ms gate closes in
 *                         ~11 ms of wall time.
 */

#include "mocks/mock_bme280.h"
#include "mocks/mock_bsp.h"
#include "mocks/mock_can.h"
#include "mocks/mock_physics.h"
#include "mocks/mock_sensors.h"
#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/*
 * Nominal enclosure conditions for the modelled BME280, and the address the
 * model is placed at. tests/sil_stimulus/test_stimulus_flows.py asserts against
 * these through the 0x210 stream, so they are shared deliberately rather than
 * duplicated as literals in the server.
 */
#define SIL_BME280_I2C_ADDR     0x76u
#define SIL_BME280_PRESSURE_HPA 1013.25f
#define SIL_BME280_HUMIDITY_PCT 35.0f
#define SIL_BME280_TEMP_C       24.0f

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
typedef SOCKET socket_t;
#define IS_INVALID_SOCKET(s) ((s) == INVALID_SOCKET)
#define CLOSE_SOCKET(s)      closesocket(s)
#else
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
typedef int socket_t;
#define INVALID_SOCKET       (-1)
#define IS_INVALID_SOCKET(s) ((s) < 0)
#define CLOSE_SOCKET(s)      close(s)
#endif

/* Centralised node lifecycle table (init/step for all vehicle nodes) */
#include "harness/sil_vehicle.h"

#define SIL_BRIDGE_DEFAULT_PORT  8765
#define SIL_CAN_ID_OUTPUT_STATUS 0x7FEU     /* SIL-only snapshot of mocked BSP outputs */
#define SIL_MAGIC_HEADER_LEGACY  0x58313943 /* "X19C" in ASCII */
#define SIL_MAGIC_HEADER         0x524F5643 /* "ROVC" in ASCII */

/* Frame packet: 4 bytes magic, 4 bytes id, 1 byte len, up to 64 bytes data */
#pragma pack(push, 1)
typedef struct {
    uint32_t magic;
    uint32_t id;
    uint8_t len;
    uint8_t data[64];
} sil_can_packet_t;
#pragma pack(pop)

static bool set_nonblocking(socket_t sock) {
#ifdef _WIN32
    u_long mode = 1;
    return ioctlsocket(sock, FIONBIO, &mode) == 0;
#else
    int flags = fcntl(sock, F_GETFL, 0);
    return flags >= 0 && fcntl(sock, F_SETFL, flags | O_NONBLOCK) == 0;
#endif
}

static uint64_t monotonic_ms(void) {
#ifdef _WIN32
    LARGE_INTEGER ticks, frequency;
    QueryPerformanceFrequency(&frequency);
    QueryPerformanceCounter(&ticks);
    return (uint64_t)(1000.0 * (double)ticks.QuadPart / (double)frequency.QuadPart);
#else
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000U + (uint64_t)now.tv_nsec / 1000000U;
#endif
}

static void platform_sleep_ms(uint32_t ms) {
#ifdef _WIN32
    Sleep(ms);
#else
    /* Darwin can coalesce a 10 ms usleep into most of a 100 ms window.
     * A timeout with no descriptors also keeps this wait interruptible. */
    (void)poll(NULL, 0, (int)ms);
#endif
}

/*
 * Result of one non-blocking frame write.
 *
 * SIL_SEND_BACKPRESSURE exists because the client socket is non-blocking:
 * when the peer stops reading (a dashboard re-render, a pause between test
 * checks), send() legitimately returns EWOULDBLOCK. That is flow control,
 * not a dead client. The old code collapsed "would block" and "error" into
 * one false and callers closed the connection, which killed healthy
 * sessions and made every check downstream of the drop fail. Now the frame
 * is dropped and the connection lives.
 */
typedef enum { SIL_SEND_OK = 0, SIL_SEND_BACKPRESSURE, SIL_SEND_ERROR } sil_send_result_t;

static sil_send_result_t send_sil_frame(socket_t sock, uint32_t id, const uint8_t *data, uint8_t len) {
    if (len > 64U) {
        return SIL_SEND_ERROR;
    }

    sil_can_packet_t packet;
    memset(&packet, 0, sizeof(packet));
    packet.magic = SIL_MAGIC_HEADER;
    packet.id = id;
    packet.len = len;
    if (len > 0U && data != NULL) {
        memcpy(packet.data, data, len);
    }

#ifdef _WIN32
    int sent = send(sock, (const char *)&packet, (int)sizeof(packet), 0);
    if (sent == (int)sizeof(packet)) {
        return SIL_SEND_OK;
    }
    if (sent == SOCKET_ERROR) {
        int err = WSAGetLastError();
        if (err == WSAEWOULDBLOCK || err == WSAEINTR) {
            return SIL_SEND_BACKPRESSURE;
        }
    }
#else
    ssize_t sent = send(sock, (const char *)&packet, (int)sizeof(packet), 0);
    if (sent == (ssize_t)sizeof(packet)) {
        return SIL_SEND_OK;
    }
    if (sent < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) {
        return SIL_SEND_BACKPRESSURE;
    }
#endif
    /* sent == 0 cannot happen at this size, and a partial write (0 < sent <
     * sizeof(packet)) would split the frame and desynchronise the client's
     * parser - poison its stream buffer. Treat both as a hard error so the
     * peer reconnects onto a clean stream instead of reading garbage. */
    return SIL_SEND_ERROR;
}

typedef enum { SIL_MODE_LOGICAL, SIL_MODE_REALTIME } sil_scheduler_mode_t;

static void initialize_vehicle(void) {
    mock_bsp_reset();
    mock_bsp_set_auto_advance_delay(false);
    mock_can_reset();
    mock_sensors_reset();
    mock_bme280_present(SIL_BME280_I2C_ADDR);
    mock_bme280_set_reading(SIL_BME280_I2C_ADDR, SIL_BME280_PRESSURE_HPA, SIL_BME280_HUMIDITY_PCT, SIL_BME280_TEMP_C);
    mock_physics_set_enabled(true);

    for (int i = 0; i < sil_vehicle_node_count(); i++) {
        const sil_node_t *node = sil_vehicle_node(i);
        if (node->init) {
            mock_can_set_current_node(node->can_node_id);
            node->init();
        }
    }
}

static void step_vehicle(void) {
    for (int i = 0; i < sil_vehicle_node_count(); i++) {
        const sil_node_t *node = sil_vehicle_node(i);
        if (node->step) {
            mock_can_set_current_node(node->can_node_id);
            node->step();
        }
    }
}

static bool parse_number(const char *arg, int min_value, int max_value, int *result) {
    if (arg == NULL || *arg < '0' || *arg > '9') {
        return false;
    }
    char *end;
    errno = 0;
    long value = strtol(arg, &end, 10);
    if (errno != 0 || *end != '\0' || value < min_value || value > max_value) {
        return false;
    }
    *result = (int)value;
    return true;
}

int main(int argc, char **argv) {
    int port = SIL_BRIDGE_DEFAULT_PORT;
    bool quiet = false;
    int max_cycles = 0;   /* 0 = run indefinitely */
    int fast_forward = 0; /* 0 = disabled; > 0 = run N cycles headless and exit */
    /* Default to REALTIME: every launcher (tests, dashboards, hand-runs) starts
     * this binary without a mode flag and expects the 100 Hz wall-clock pace the
     * checks are timed against. LOGICAL races at hundreds of x real time, which
     * closes the 3000 ms arming gate (app.c:24) in ~11 ms of wall time - before
     * a client can even connect - and starves every sim-time-budgeted check. */
    static sil_scheduler_mode_t s_mode = SIL_MODE_REALTIME;

    for (int i = 1; i < argc; i++) {
        const char *option = argv[i];
        if (strcmp(option, "--port") == 0) {
            if (!parse_number(argv[++i], 1, 65535, &port)) {
                fprintf(stderr, "SIL Bridge: --port needs a number from 1 through 65535\n");
                return 2;
            }
        } else if (strcmp(option, "--cycles") == 0) {
            if (!parse_number(argv[++i], 0, INT_MAX, &max_cycles)) {
                fprintf(stderr, "SIL Bridge: --cycles needs a nonnegative cycle count\n");
                return 2;
            }
        } else if (strcmp(option, "--fast-forward") == 0) {
            if (!parse_number(argv[++i], 1, INT_MAX, &fast_forward)) {
                fprintf(stderr, "SIL Bridge: --fast-forward needs a positive cycle count\n");
                return 2;
            }
        } else if (strcmp(option, "--logical") == 0) {
            s_mode = SIL_MODE_LOGICAL;
        } else if (strcmp(option, "--realtime") == 0) {
            s_mode = SIL_MODE_REALTIME;
        } else if (strcmp(option, "--quiet") == 0) {
            quiet = true;
        } else if (strcmp(option, "--help") == 0 || strcmp(option, "-h") == 0) {
            puts("Usage: sil_bridge_server [--port N] [--cycles N] [--quiet] [--realtime|--logical]\n"
                 "       sil_bridge_server --fast-forward N  (headless, no TCP)");
            return 0;
        } else {
            fprintf(stderr, "SIL Bridge: unknown option '%s'. Try --help.\n", option);
            return 2;
        }
    }

    /* --fast-forward mode: headless, no TCP, full physics, no real-time sleep */
    if (fast_forward > 0) {
        printf("================================================================\n");
        printf(" X19 SIL Fast-Forward Mode: %d cycles (no TCP, no real-time)\n", fast_forward);
        printf("================================================================\n");
        fflush(stdout);

        initialize_vehicle();

        for (int ff = 0; ff < fast_forward; ff++) {
            mock_bsp_advance_time_ms(10);
            step_vehicle();

            if ((ff + 1) % 10000 == 0) {
                printf("[FF] Cycle %d / %d | SimTime=%u ms | PWMs: [%u, %u, %u, %u, %u, %u, %u, %u]\n", ff + 1,
                       fast_forward, time_get_ms(), mock_bsp_get_pwm_us(0), mock_bsp_get_pwm_us(1),
                       mock_bsp_get_pwm_us(2), mock_bsp_get_pwm_us(3), mock_bsp_get_pwm_us(4), mock_bsp_get_pwm_us(5),
                       mock_bsp_get_pwm_us(6), mock_bsp_get_pwm_us(7));
                fflush(stdout);
            }
        }

        printf("[FF] Done: %d cycles in %u ms virtual time. TX frames: %u\n", fast_forward, time_get_ms(),
               mock_can_get_tx_count());
        return 0;
    }

#ifdef _WIN32
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
        fprintf(stderr, "SIL Bridge: WSAStartup failed.\n");
        return 1;
    }
#else
    /* A departing client must not take the simulator down with it.
     *
     * The observable failure this prevents: the engine streams 0x7FE and 0x200
     * at 100 Hz, so any client that stops reading accumulates a backlog in its
     * receive buffer.  If such a client then goes away, the kernel sends RST
     * rather than FIN, and on Linux the next send() to that peer fails *and*
     * raises SIGPIPE, whose default action is to terminate this process.  The
     * engine therefore died on an ordinary client disconnect -- a browser tab
     * closed mid-session, or a dashboard hitting "Restart Engine" -- and because
     * the listener went with it, the client's next connect() was refused with
     * ECONNREFUSED.  The disconnect handling further down (a send() returning
     * <= 0 closes client_fd and keeps serving) is already correct; it simply
     * never got to run.
     *
     * Ignoring the signal process-wide is preferred over MSG_NOSIGNAL on the two
     * send() calls because those are not the only descriptors at risk: if stdout
     * is ever a pipe whose reader has gone, a plain printf() would kill the
     * engine the same way.  Windows has no SIGPIPE at all -- send() there just
     * returns SOCKET_ERROR/WSAECONNRESET -- which is why this defect only ever
     * appeared on the Linux CI runner.
     */
    signal(SIGPIPE, SIG_IGN);
#endif

    socket_t server_fd = socket(AF_INET, SOCK_STREAM, 0);
    if (IS_INVALID_SOCKET(server_fd)) {
        fprintf(stderr, "SIL Bridge: Failed to create server socket.\n");
        return 1;
    }

    int opt = 1;
#ifdef _WIN32
    /* Winsock SO_REUSEADDR can bind a second listener over the first. */
    const int bind_option = SO_EXCLUSIVEADDRUSE;
#else
    const int bind_option = SO_REUSEADDR;
#endif
    if (setsockopt(server_fd, SOL_SOCKET, bind_option, (const char *)&opt, sizeof(opt)) < 0) {
        fprintf(stderr, "SIL Bridge: Failed to configure the listener socket.\n");
        CLOSE_SOCKET(server_fd);
        return 1;
    }

    struct sockaddr_in address;
    memset(&address, 0, sizeof(address));
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = htons((uint16_t)port);

    if (bind(server_fd, (struct sockaddr *)&address, sizeof(address)) < 0) {
        fprintf(stderr, "SIL Bridge: Failed to bind to 127.0.0.1:%d\n", port);
        CLOSE_SOCKET(server_fd);
        return 1;
    }

    if (listen(server_fd, 5) < 0) {
        fprintf(stderr, "SIL Bridge: Listen failed on port %d\n", port);
        CLOSE_SOCKET(server_fd);
        return 1;
    }

    if (!set_nonblocking(server_fd)) {
        fprintf(stderr, "SIL Bridge: Failed to make the listener nonblocking.\n");
        CLOSE_SOCKET(server_fd);
        return 1;
    }

    printf("===============================================================\n");
    printf(" X19 Software-in-the-Loop (SIL) Multi-Node Bus Server Active\n");
    printf(" Listening for Dashboard / Pi Companion on 127.0.0.1:%d\n", port);
    printf("===============================================================\n");
    fflush(stdout);

    initialize_vehicle();

    socket_t client_fd = INVALID_SOCKET;
    uint32_t cycle_count = 0;
    uint8_t rx_stream_buf[sizeof(sil_can_packet_t) * 4];
    size_t rx_stream_len = 0;

    static uint32_t s_last_tx_env = 0;
    static uint32_t s_last_tx_pwr = 0;
    static bool s_env_initial_sent = false;
    static bool s_pwr_initial_sent = false;

    uint64_t next_tick_ms = monotonic_ms();
    bool running = true;
    while (running) {
        /* Check for new client connections */
        struct sockaddr_in client_addr;
#ifdef _WIN32
        int addrlen = sizeof(client_addr);
#else
        socklen_t addrlen = sizeof(client_addr);
#endif
        socket_t new_client = accept(server_fd, (struct sockaddr *)&client_addr, &addrlen);
        if (!IS_INVALID_SOCKET(new_client) && !set_nonblocking(new_client)) {
            /* A blocking read would stall the simulation and its watchdog. */
            CLOSE_SOCKET(new_client);
        } else if (!IS_INVALID_SOCKET(new_client)) {
            if (!IS_INVALID_SOCKET(client_fd)) {
                CLOSE_SOCKET(client_fd);
            }
            client_fd = new_client;
            rx_stream_len = 0;
            s_env_initial_sent = false;
            s_pwr_initial_sent = false;
            char peer[INET_ADDRSTRLEN];
            const char *ip = inet_ntop(AF_INET, &client_addr.sin_addr, peer, sizeof(peer));
            printf("SIL Bridge: Client connected from %s:%d\n", ip ? ip : "unknown", ntohs(client_addr.sin_port));
            fflush(stdout);
        }

        /* 1. Advance discrete simulation clock by 10 ms (100 Hz tick) */
        mock_bsp_advance_time_ms(10);

        /* 2. Read any incoming CAN packets from companion client */
        if (!IS_INVALID_SOCKET(client_fd)) {
            int bytes_read = recv(client_fd, (char *)(rx_stream_buf + rx_stream_len),
                                  (int)(sizeof(rx_stream_buf) - rx_stream_len), 0);
            if (bytes_read > 0) {
                rx_stream_len += (size_t)bytes_read;
                while (rx_stream_len >= sizeof(sil_can_packet_t)) {
                    sil_can_packet_t pkt;
                    memcpy(&pkt, rx_stream_buf, sizeof(pkt));
                    if (pkt.magic == SIL_MAGIC_HEADER || pkt.magic == SIL_MAGIC_HEADER_LEGACY) {
                        /* Security: Validate payload length to prevent buffer over-read */
                        if (pkt.len > 64) {
                            printf(
                                "SIL Bridge: WARNING: Dropped malformed packet with length %u (exceeds maximum 64)\n",
                                pkt.len);
                            fflush(stdout);
                            memmove(rx_stream_buf, rx_stream_buf + 1, rx_stream_len - 1);
                            rx_stream_len--;
                            continue;
                        }

                        mock_can_set_current_node(ROV_NODE_PI_CORE);
                        can_send(pkt.id, pkt.data, pkt.len);

                        /* Log the request. Only the output snapshot confirms its effect. */
                        if (!quiet && pkt.id == ROV_CAN_ID_THRUSTER_CMD && pkt.len >= 16) {
                            int16_t throttles[ROV_NUM_THRUSTERS];
                            memcpy(throttles, pkt.data, sizeof(throttles));
                            printf("[SIL CAN-RX] ID=0x%03X (THRUSTER_CMD) -> Throttles: [%d, %d, %d, %d, %d, %d, "
                                   "%d, %d]\n",
                                   pkt.id, throttles[0], throttles[1], throttles[2], throttles[3], throttles[4],
                                   throttles[5], throttles[6], throttles[7]);
                            fflush(stdout);
                        } else if (!quiet && pkt.id == ROV_CAN_ID_SOLENOID_CMD && pkt.len >= 2) {
                            /* The payload begins at byte 9, which can be unaligned. */
                            unsigned mask = pkt.data[0] | ((unsigned)pkt.data[1] << 8);
                            printf("[SIL CAN-RX] ID=0x%03X (SOLENOID_CMD) -> Mask: 0x%04X\n", pkt.id, mask);
                            fflush(stdout);
                        } else if (pkt.id == ROV_CAN_ID_EMERGENCY_BREAK) {
                            printf("[SIL CAN-RX] ID=0x%03X (EMERGENCY_BREAK) request received\n", pkt.id);
                            fflush(stdout);
                        }

                        size_t consumed = sizeof(sil_can_packet_t);
                        memmove(rx_stream_buf, rx_stream_buf + consumed, rx_stream_len - consumed);
                        rx_stream_len -= consumed;
                    } else {
                        memmove(rx_stream_buf, rx_stream_buf + 1, rx_stream_len - 1);
                        rx_stream_len--;
                    }
                }
            } else if (bytes_read == 0) {
                /* Disconnected */
                CLOSE_SOCKET(client_fd);
                client_fd = INVALID_SOCKET;
                rx_stream_len = 0;
                printf("SIL Bridge: Client disconnected, waiting for reconnection...\n");
                fflush(stdout);
                if (max_cycles > 0) {
                    break;
                }
            }
        }

        step_vehicle();

        /* SIL-only feedback lets integration tests inspect actual mocked outputs. */
        if (!IS_INVALID_SOCKET(client_fd)) {
            uint8_t status[23];
            for (uint8_t channel = 0; channel < ROV_NUM_THRUSTERS; channel++) {
                uint16_t pwm = mock_bsp_get_pwm_us(channel);
                status[channel * 2U] = (uint8_t)(pwm & 0xFFU);
                status[channel * 2U + 1U] = (uint8_t)(pwm >> 8U);
            }
            status[16] = mock_bsp_is_emergency_brake_tripped() ? 1U : 0U;
            uint16_t solenoids = mock_bsp_get_solenoid_mask();
            status[17] = (uint8_t)(solenoids & 0xFFU);
            status[18] = (uint8_t)(solenoids >> 8U);
            uint32_t sim_time_ms = time_get_ms();
            status[19] = (uint8_t)(sim_time_ms & 0xFFU);
            status[20] = (uint8_t)((sim_time_ms >> 8U) & 0xFFU);
            status[21] = (uint8_t)((sim_time_ms >> 16U) & 0xFFU);
            status[22] = (uint8_t)(sim_time_ms >> 24U);
            /* SIL_SEND_BACKPRESSURE drops this snapshot but keeps the session
             * alive; only a real error closes the connection. */
            if (send_sil_frame(client_fd, SIL_CAN_ID_OUTPUT_STATUS, status, sizeof(status)) == SIL_SEND_ERROR) {
                CLOSE_SOCKET(client_fd);
                client_fd = INVALID_SOCKET;
            }
        }

        /* 6. Drain frames addressed to Pi Core and forward over TCP (rate-limited telemetry to avoid flooding) */
        mock_can_set_current_node(ROV_NODE_PI_CORE);
        uint32_t rx_id;
        uint8_t rx_data[64];
        uint8_t rx_len;
        uint32_t now_ms = time_get_ms();

        while (can_receive(&rx_id, rx_data, &rx_len)) {
            if (!IS_INVALID_SOCKET(client_fd)) {
                bool should_send = false;

                if (rx_id == ROV_CAN_ID_EMERGENCY_BREAK || rx_id == ROV_CAN_ID_EFUSE_FAULT_ALERT ||
                    rx_id == ROV_CAN_ID_NAV_TELEMETRY) {
                    /* Critical safety alerts and 100 Hz Nav telemetry: ALWAYS send immediately */
                    should_send = true;
                } else if (rx_id == ROV_CAN_ID_ENV_TELEMETRY) {
                    /* Enclosure telemetry: instant if leak, otherwise 1 Hz (initial frame instant) */
                    if ((rx_len >= sizeof(rov_env_telemetry_t) && rx_data[12] != 0) || !s_env_initial_sent ||
                        (now_ms - s_last_tx_env >= 1000)) {
                        s_last_tx_env = now_ms;
                        s_env_initial_sent = true;
                        should_send = true;
                    }
                } else if (rx_id == ROV_CAN_ID_POWER_TELEMETRY) {
                    /* Power telemetry: initial frame immediately, then 1 Hz */
                    if (!s_pwr_initial_sent || (now_ms - s_last_tx_pwr >= 1000)) {
                        s_last_tx_pwr = now_ms;
                        s_pwr_initial_sent = true;
                        should_send = true;
                    }
                } else {
                    /* Any command, ACK, or other frame: send immediately */
                    should_send = true;
                }

                if (should_send) {
                    /* CAN payloads are capped at 64 B; the clamp matches
                     * sil_can_packet_t.data. Route through send_sil_frame so
                     * backpressure drops the frame instead of killing the
                     * connection, and a partial write can never reach the
                     * wire half-written. */
                    uint8_t copy_len = (rx_len > (uint8_t)64U) ? (uint8_t)64U : rx_len;
                    if (send_sil_frame(client_fd, rx_id, rx_data, copy_len) == SIL_SEND_ERROR) {
                        CLOSE_SOCKET(client_fd);
                        client_fd = INVALID_SOCKET;
                    }
                }
            }
        }

        cycle_count++;
        if (!quiet && cycle_count % 200 == 0) {
            printf("[C Engine Tick] SimTime=%u ms | Active TIMx PWMs: [%u, %u, %u, %u, %u, %u, %u, %u] us\n",
                   time_get_ms(), mock_bsp_get_pwm_us(0), mock_bsp_get_pwm_us(1), mock_bsp_get_pwm_us(2),
                   mock_bsp_get_pwm_us(3), mock_bsp_get_pwm_us(4), mock_bsp_get_pwm_us(5), mock_bsp_get_pwm_us(6),
                   mock_bsp_get_pwm_us(7));
            fflush(stdout);
        }
        if (max_cycles > 0 && (int)cycle_count >= max_cycles) {
            break;
        }

        /* Keep deadlines anchored to the monotonic clock. A relative 10 ms
         * sleep per tick runs at ~64 Hz on Windows with a 15.6 ms timer.
         * After a long pause, rebase instead of replaying a burst of ticks. */
        if (s_mode == SIL_MODE_REALTIME) {
            next_tick_ms += 10U;
            uint64_t now = monotonic_ms();
            if (now < next_tick_ms) {
                platform_sleep_ms((uint32_t)(next_tick_ms - now));
            } else if (now - next_tick_ms >= 100U) {
                next_tick_ms = now;
            }
        }
    }

    printf("SIL Bridge: Server exiting after %u cycles.\n", cycle_count);

    if (!IS_INVALID_SOCKET(client_fd)) {
        CLOSE_SOCKET(client_fd);
    }
    CLOSE_SOCKET(server_fd);

#ifdef _WIN32
    WSACleanup();
#endif

    return 0;
}
