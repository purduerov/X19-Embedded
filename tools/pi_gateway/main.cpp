/**
 * @file main.cpp
 * @brief X19 telemetry monitor and single-sample command client.
 *
 * Choose a private SIL endpoint or a Linux SocketCAN interface explicitly.
 * A successful write only confirms local submission to the transport.
 */

#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include "rov_types.h"
#include "transport.hpp"

#include <algorithm>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cmath>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <iostream>
#include <string>
#include <thread>

namespace rov {

struct JoystickInput {
    float forward{0.0f};   // Surge [-1.0, 1.0]
    float strafe{0.0f};    // Sway [-1.0, 1.0]
    float vertical{0.0f};  // Heave [-1.0, 1.0]
    float roll{0.0f};      // [-1.0, 1.0]
    float pitch{0.0f};     // [-1.0, 1.0]
    float yaw{0.0f};       // Heading [-1.0, 1.0]
};

class ThrusterKinematics {
  public:
    static float clamp_axis(float val) {
        if (std::isnan(val) || std::isinf(val)) {
            return 0.0f;
        }
        return std::max(-1.0f, std::min(1.0f, val));
    }

    /**
     * @brief Mix 6-DOF normalized joystick inputs into 8 signed throttle values.
     *
     * Four horizontal thrusters (FR, FL, RR, RL): Surge, sway, and yaw.
     * Four vertical thrusters (FR, FL, RR, RL): Heave, roll, and pitch.
     *
     * Employs vector saturation scaling: when a composite axis request exceeds
     * 1.0, the entire group is scaled down proportionally to preserve vehicle
     * direction rather than clipping individual actuators.
     */
    static rov_thruster_cmd_t mix(const JoystickInput &input) {
        rov_thruster_cmd_t cmd;
        for (int i = 0; i < 8; ++i) {
            cmd.throttle[i] = ROV_THROTTLE_STOP;
        }

        const float fwd = clamp_axis(input.forward);
        const float strf = clamp_axis(input.strafe);
        const float vert = clamp_axis(input.vertical);
        const float yaw = clamp_axis(input.yaw);
        const float roll = clamp_axis(input.roll);
        const float pitch = clamp_axis(input.pitch);

        // Horizontal layout (T1..T4: FR, FL, RR, RL)
        float horiz[4] = {fwd - strf - yaw, fwd + strf + yaw, fwd + strf - yaw, fwd - strf + yaw};

        float max_h = 1.0f;
        for (int i = 0; i < 4; ++i) {
            max_h = std::max(max_h, std::abs(horiz[i]));
        }
        if (max_h > 1.0f) {
            for (int i = 0; i < 4; ++i) {
                horiz[i] /= max_h;
            }
        }

        // Vertical layout (T5..T8: FR, FL, RR, RL)
        float vertical_vals[4] = {vert - roll - pitch, vert + roll - pitch, vert - roll + pitch, vert + roll + pitch};

        float max_v = 1.0f;
        for (int i = 0; i < 4; ++i) {
            max_v = std::max(max_v, std::abs(vertical_vals[i]));
        }
        if (max_v > 1.0f) {
            for (int i = 0; i < 4; ++i) {
                vertical_vals[i] /= max_v;
            }
        }

        // Map [-1.0, 1.0] to signed throttle [-1000, 1000] around 0 (stop)
        constexpr float THROTTLE_SCALE = static_cast<float>(ROV_THROTTLE_MAX);
        for (int i = 0; i < 4; ++i) {
            const int thr = static_cast<int>(horiz[i] * THROTTLE_SCALE);
            cmd.throttle[i] = static_cast<int16_t>(std::max(ROV_THROTTLE_MIN, std::min(ROV_THROTTLE_MAX, thr)));
        }
        for (int i = 0; i < 4; ++i) {
            const int thr = static_cast<int>(vertical_vals[i] * THROTTLE_SCALE);
            cmd.throttle[4 + i] = static_cast<int16_t>(std::max(ROV_THROTTLE_MIN, std::min(ROV_THROTTLE_MAX, thr)));
        }

        return cmd;
    }
};

// A failed acquisition leaves an identity pose and zero rates on the wire.
// Keep valid depth available independently, as in the Python monitors.
static bool imu_available(const rov_nav_telemetry_t &nav) {
    const float norm = std::hypot(std::hypot(nav.q_w, nav.q_x), std::hypot(nav.q_y, nav.q_z));
    return nav.imu_status != 0 && std::isfinite(norm) && norm > 1e-5f && std::isfinite(nav.gyro_x_rad_s) &&
           std::isfinite(nav.gyro_y_rad_s) && std::isfinite(nav.gyro_z_rad_s);
}

static volatile std::sig_atomic_t interrupted = 0;
static void interrupt_handler(int) {
    interrupted = 1;
}

class PiGateway {
    ICanTransport &transport;
    bool verbose;
    bool inhibited{false};

    bool send_throttle(const rov_thruster_cmd_t &command) {
        uint8_t bytes[sizeof(command)]{};
        size_t len = 0;
        if (rov_can_pack_thruster_cmd(&command, bytes, sizeof(bytes), &len) != ROV_OK ||
            !transport.send(ROV_CAN_ID_THRUSTER_CMD, bytes, static_cast<uint8_t>(len))) {
            std::cerr << "[PiGateway] Failed to write throttle request. Output state unknown.\n";
            return false;
        }
        return true;
    }

    void process_incoming_frame(const CanFrame &frame) {
        const bool emergency =
            frame.id == ROV_CAN_ID_EMERGENCY_BREAK && frame.len >= 2 && frame.data[0] == 0xAA && frame.data[1] == 0x55;
        const bool fault = frame.id == ROV_CAN_ID_EFUSE_FAULT_ALERT && frame.len >= 2 && frame.data[0] == 0xEF &&
                           frame.data[1] == 0x01;
        if (emergency || fault) {
            inhibited = true;
            std::cerr << "[PiGateway] Received " << (emergency ? "emergency stop request" : "eFuse fault")
                      << ". Gateway thrust inhibited.\n";
        } else if (!verbose) {
            return;
        } else if (frame.id == ROV_CAN_ID_NAV_TELEMETRY) {
            rov_nav_telemetry_t latest_nav{};
            if (rov_can_unpack_nav_telemetry(frame.data, frame.len, &latest_nav) == ROV_OK) {
                if ((latest_nav.depth_status == ROV_DEPTH_VALID || latest_nav.depth_status == ROV_DEPTH_LEGACY) &&
                    std::isfinite(latest_nav.depth_meters) && latest_nav.depth_meters >= 0.0f) {
                    std::printf("[NAV 0x200] Depth: %5.2fm", static_cast<double>(latest_nav.depth_meters));
                } else {
                    std::printf("[NAV 0x200] Depth: %s",
                                latest_nav.depth_status == ROV_DEPTH_PENDING ? "pending" : "unavailable");
                }
                if (!imu_available(latest_nav)) {
                    std::printf(" | IMU unavailable (status %u)\n", static_cast<unsigned>(latest_nav.imu_status));
                    return;
                }
                std::printf(" | Gyro: (%+5.2f, %+5.2f, %+5.2f) | Quat: (%4.2f, %4.2f, %4.2f, "
                            "%4.2f)\n",
                            static_cast<double>(latest_nav.gyro_x_rad_s), static_cast<double>(latest_nav.gyro_y_rad_s),
                            static_cast<double>(latest_nav.gyro_z_rad_s), static_cast<double>(latest_nav.q_w),
                            static_cast<double>(latest_nav.q_x), static_cast<double>(latest_nav.q_y),
                            static_cast<double>(latest_nav.q_z));
            }
        } else if (frame.id == ROV_CAN_ID_ENV_TELEMETRY) {
            rov_env_telemetry_t latest_env{};
            if (rov_can_unpack_env_telemetry(frame.data, frame.len, &latest_env) == ROV_OK) {
                if (latest_env.vacuum_state != ROV_VAC_UNAVAILABLE && std::isfinite(latest_env.pressure_hpa) &&
                    latest_env.pressure_hpa > 0.0f && latest_env.humidity_pct >= 0.0f &&
                    latest_env.humidity_pct <= 100.0f && std::isfinite(latest_env.temperature_c)) {
                    std::printf("[ENV 0x210] Press: %6.1fhPa | Hum: %4.1f%% | Temp: %4.1fC",
                                static_cast<double>(latest_env.pressure_hpa),
                                static_cast<double>(latest_env.humidity_pct),
                                static_cast<double>(latest_env.temperature_c));
                } else {
                    std::printf("[ENV 0x210] BME280 unavailable");
                }
                std::printf(" | Leak: 0x%02X | 5V Rail: %4.2fV\n", static_cast<unsigned>(latest_env.leak_flags),
                            static_cast<double>(latest_env.rail_voltage_mv) / 1000.0);
            }
        } else if (frame.id == ROV_CAN_ID_POWER_TELEMETRY) {
            rov_power_telemetry_t latest_power{};
            if (rov_can_unpack_power_telemetry(frame.data, frame.len, &latest_power) == ROV_OK) {
                std::printf("[PWR 0x300] Tether: %4.1fV @ %4.1fA | 5V: %4.2fV | Max Temp: %4.1fC | Flags: 0x%04X%s\n",
                            static_cast<double>(latest_power.tether_voltage_mv) / 1000.0,
                            static_cast<double>(latest_power.tether_current_ma) / 1000.0,
                            static_cast<double>(latest_power.v5_voltage_mv) / 1000.0,
                            static_cast<double>(latest_power.pcb_temp_c) / 10.0,
                            static_cast<unsigned>(latest_power.status_flags),
                            (latest_power.status_flags & 1U) ? " | Node 3 fault, zero values may be missing readings"
                                                             : "");
            }
        }
    }

  public:
    PiGateway(ICanTransport &t, bool v) : transport(t), verbose(v) {}

    bool request_estop() {
        const uint8_t alert[8] = {0xAA, 0x55, 0x01};
        if (!transport.send(ROV_CAN_ID_EMERGENCY_BREAK, alert, sizeof(alert))) {
            std::cerr << "[PiGateway] Failed to write emergency stop request. Output state unknown.\n";
            return false;
        }
        std::cout << "[PiGateway] Submitted emergency stop request (0x001). No output confirmation.\n";
        return true;
    }

    bool run(int cycles, double rate_hz, const JoystickInput *sample,
             std::chrono::steady_clock::time_point sampled_at) {
        using Clock = std::chrono::steady_clock;
        const auto period = std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(1.0 / rate_hz));
        const auto deadline = sampled_at + std::chrono::milliseconds(ROV_HEARTBEAT_TIMEOUT_MS);
        auto next_refresh = sampled_at;
        const auto command = sample ? ThrusterKinematics::mix(*sample) : rov_thruster_cmd_t{};
        bool moving = false;
        for (int i = 0; i < 8; ++i) {
            moving = moving || command.throttle[i] != ROV_THROTTLE_STOP;
        }
        enum class State { Monitor, Pending, Holding };
        State state = sample ? State::Pending : State::Monitor;
        std::cout << "[PiGateway] " << (sample ? "Single input sample" : "Receive only") << " at " << rate_hz
                  << " Hz\n";
        while (!interrupted) {
            const auto start = Clock::now();
            bool drained = false;
            for (int i = 0; i < 32; ++i) {
                CanFrame frame;
                const auto result = transport.receive(frame);
                if (result == ReceiveResult::Idle) {
                    drained = true;
                    break;
                }
                if (result == ReceiveResult::Pending) {
                    break;
                }
                if (result == ReceiveResult::Error) {
                    std::cerr << "[PiGateway] Transport closed or read failed. Output state unknown.\n";
                    return false;
                }
                process_incoming_frame(frame);
            }

            // Every valid 0x100, even zero throttle, refreshes Node 2's
            // watchdog. Release once and let it expire to clear solenoids.
            if (state != State::Monitor) {
                const bool release = inhibited || interrupted || Clock::now() >= deadline;
                if (release && state == State::Pending) {
                    std::cerr << "[PiGateway] Input inhibited or expired before transmission\n";
                    return false;
                }
                // A stop can be in a partial packet or just past the batch
                // limit. Wait for Idle before starting or refreshing a sample.
                // A fast monitor must not build up stale commands ahead of
                // the release. Never delay a release or catch up missed sends.
                if (release || (drained && Clock::now() >= next_refresh)) {
                    if (!send_throttle(release ? rov_thruster_cmd_t{} : command)) {
                        return false;
                    }
                    next_refresh = Clock::now() + std::chrono::milliseconds(20);
                    state = moving && !release ? State::Holding : State::Monitor;
                }
            }

            // A slow monitor rate must not postpone the one-shot release.
            const auto next = start + period;
            std::this_thread::sleep_until(state == State::Monitor ? next : std::min(next, deadline));
            if (cycles > 0) {
                --cycles;
                if (cycles == 0) {
                    break;
                }
            }
        }
        if (state == State::Pending) {
            std::cerr << "[PiGateway] Exited before transmission\n";
            return false;
        }
        return state != State::Holding || send_throttle({});
    }
};

}  // namespace rov

static void print_usage(const char *prog) {
    std::cout << "Usage: " << prog << " --sil <host:port> [options]\n"
              << "  --sil <host:port>   Use an owned SIL listener. Replaces its previous client.\n"
#ifdef __linux__
              << "  --can <interface>   Use Linux SocketCAN instead of SIL\n"
#endif
              << "  --test-mix          Test the mixer offline and exit\n"
              << "  --thrust <F> <S> <V> <R> <P> <Y>  One input sample [-1 .. 1], expires after "
              << ROV_HEARTBEAT_TIMEOUT_MS << " ms\n"
              << "  --cycles <N>        Exit after N cycles (0 = infinite)\n"
              << "  --rate <Hz>         Monitor at 1 to 1000 Hz (default 50). Thrust refreshes at most 50 Hz.\n"
              << "  --verbose, -v       Log telemetry\n"
              << "  --estop             Submit one emergency stop request and exit\n"
              << "Without --thrust or --estop the gateway only listens.\n";
}

static int run_mix_self_test() {
    std::cout << "Running Thruster Kinematics self-test...\n";

    // Neutral test
    rov::JoystickInput js_zero{};
    auto throttles_zero = rov::ThrusterKinematics::mix(js_zero);
    for (int i = 0; i < 8; ++i) {
        if (throttles_zero.throttle[i] != 0) {
            std::cerr << "FAIL: Zero input did not produce 0 throttle on channel " << i + 1 << "\n";
            return 1;
        }
    }

    // Pure Surge test (forward = 1.0)
    rov::JoystickInput js_fwd{};
    js_fwd.forward = 1.0f;
    auto throttles_fwd = rov::ThrusterKinematics::mix(js_fwd);
    for (int i = 0; i < 4; ++i) {
        if (throttles_fwd.throttle[i] != 1000) {
            std::cerr << "FAIL: Full forward did not produce 1000 throttle on horizontal thruster " << i + 1 << "\n";
            return 1;
        }
    }
    for (int i = 4; i < 8; ++i) {
        if (throttles_fwd.throttle[i] != 0) {
            std::cerr << "FAIL: Horizontal thrust leaked into vertical thruster " << i + 1 << "\n";
            return 1;
        }
    }

    // Saturation test (forward = 1.0, strafe = 1.0, yaw = 1.0)
    // Raw sum would be 3.0, but vector scaling must clamp cleanly to [-1000, 1000]
    rov::JoystickInput js_sat{};
    js_sat.forward = 1.0f;
    js_sat.strafe = 1.0f;
    js_sat.yaw = 1.0f;
    auto throttles_sat = rov::ThrusterKinematics::mix(js_sat);
    for (int i = 0; i < 8; ++i) {
        if (throttles_sat.throttle[i] < -1000 || throttles_sat.throttle[i] > 1000) {
            std::cerr << "FAIL: Throttle out of bounds on saturated input: " << throttles_sat.throttle[i] << "\n";
            return 1;
        }
    }

    std::cout << "PASS: Thruster kinematics mixing self-test succeeded!\n";
    return 0;
}

static bool parse_integer(const std::string &arg, int &value) {
    const char *end = arg.data() + arg.size();
    const auto parsed = std::from_chars(arg.data(), end, value);
    return parsed.ec == std::errc{} && parsed.ptr == end && value >= 0;
}

static bool parse_number(const char *arg, double low, double high, double &value) {
    char *end = nullptr;
    errno = 0;
    value = std::strtod(arg, &end);
    return errno == 0 && end != arg && *end == '\0' && std::isfinite(value) && value >= low && value <= high;
}

struct Options {
    std::string host;
    int port{8765};
    std::string interface_name;
    int cycles{0};
    double rate_hz{50.0};
    bool verbose{false};
    bool estop{false};
    bool thrust{false};
    rov::JoystickInput sample{};

    bool parse(int argc, char **argv) {
        bool endpoint = false;
        bool rate_set = false;
        bool cycles_set = false;
        for (int i = 1; i < argc; ++i) {
            const std::string arg = argv[i];
            if (arg == "--sil" && !endpoint && i + 1 < argc) {
                const std::string addr = argv[++i];
                const auto colon = addr.find(':');
                host = addr.substr(0, colon);
                if (addr.empty() || addr.front() == '-' ||
                    (colon != std::string::npos &&
                     (!parse_integer(addr.substr(colon + 1), port) || port == 0 || port > 65535))) {
                    return false;
                }
                if (host.empty()) {
                    host = "127.0.0.1";
                }
                endpoint = true;
#ifdef __linux__
            } else if (arg == "--can" && !endpoint && i + 1 < argc) {
                interface_name = argv[++i];
                if (interface_name.empty() || interface_name.front() == '-') {
                    return false;
                }
                endpoint = true;
#endif
            } else if (arg == "--verbose" || arg == "-v") {
                verbose = true;
            } else if (arg == "--cycles" && !cycles_set && i + 1 < argc) {
                if (!parse_integer(argv[++i], cycles)) {
                    return false;
                }
                cycles_set = true;
            } else if (arg == "--rate" && !rate_set && i + 1 < argc) {
                if (!parse_number(argv[++i], 1.0, 1000.0, rate_hz)) {
                    return false;
                }
                rate_set = true;
            } else if (arg == "--estop" && !estop && !thrust) {
                estop = true;
            } else if (arg == "--thrust" && !estop && !thrust && i + 6 < argc) {
                for (float *axis :
                     {&sample.forward, &sample.strafe, &sample.vertical, &sample.roll, &sample.pitch, &sample.yaw}) {
                    double value = 0;
                    if (!parse_number(argv[++i], -1.0, 1.0, value)) {
                        return false;
                    }
                    *axis = static_cast<float>(value);
                }
                thrust = true;
            } else {
                return false;
            }
        }
        return endpoint;
    }
};

int main(int argc, char **argv) try {
    if (argc == 2 && std::string(argv[1]) == "--test-mix") {
        return run_mix_self_test();
    }
    if (argc == 2 && (std::string(argv[1]) == "--help" || std::string(argv[1]) == "-h")) {
        print_usage(argv[0]);
        return 0;
    }
    Options options;
    if (!options.parse(argc, argv)) {
        std::cerr << "[PiGateway] Invalid arguments. Specify one transport and at most one command.\n";
        print_usage(argv[0]);
        return 2;
    }

    const auto sampled_at = std::chrono::steady_clock::now();
    std::unique_ptr<rov::ICanTransport> transport;
#ifdef __linux__
    if (!options.interface_name.empty()) {
        transport = rov::make_socketcan_transport(options.interface_name);
    } else
#endif
    {
        transport = rov::make_sil_transport(options.host, static_cast<uint16_t>(options.port));
    }
    if (!transport->open()) {
        std::cerr << "[PiGateway] Cannot open transport. No request sent.\n";
        return 1;
    }

    rov::PiGateway gateway(*transport, options.verbose);
    if (options.estop) {
        return gateway.request_estop() ? 0 : 1;
    }
    if (std::signal(SIGINT, rov::interrupt_handler) == SIG_ERR ||
        std::signal(SIGTERM, rov::interrupt_handler) == SIG_ERR) {
        std::cerr << "[PiGateway] Cannot install shutdown handlers\n";
        return 1;
    }
    return gateway.run(options.cycles, options.rate_hz, options.thrust ? &options.sample : nullptr, sampled_at) ? 0 : 1;
} catch (const std::exception &error) {
    std::cerr << "[PiGateway] " << error.what() << ". Output state unknown.\n";
    return 1;
}
