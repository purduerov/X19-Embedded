#include "transport.hpp"

#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <thread>
#include <utility>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
typedef SOCKET socket_handle_t;
#define IS_INVALID_SOCKET(s) ((s) == INVALID_SOCKET)
#define CLOSE_SOCKET(s)      closesocket(s)
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>
typedef int socket_handle_t;
#define INVALID_SOCKET       (-1)
#define IS_INVALID_SOCKET(s) ((s) < 0)
#define CLOSE_SOCKET(s)      ::close(s)
#endif

#ifdef __linux__
#include <linux/can.h>
#include <linux/can/raw.h>
#include <net/if.h>
#endif

namespace rov {
namespace {

// Set nonblocking mode before connecting. An unreachable endpoint must not
// leave a one-shot stop request stuck in the OS TCP retry loop.
bool connect_sil(socket_handle_t sock, const sockaddr_in &address) {
#ifdef _WIN32
    u_long mode = 1;
    if (ioctlsocket(sock, FIONBIO, &mode) != 0) {
        return false;
    }
#else
    int mode = 1;
    if (ioctl(sock, FIONBIO, &mode) != 0) {
        return false;
    }
#ifdef SO_NOSIGPIPE
    const int enabled = 1;
    if (setsockopt(sock, SOL_SOCKET, SO_NOSIGPIPE, &enabled, sizeof(enabled)) != 0) {
        return false;
    }
#endif
#endif
    if (connect(sock, reinterpret_cast<const sockaddr *>(&address), sizeof(address)) == 0) {
        return true;
    }

    int error = 0;
#ifdef _WIN32
    if (WSAGetLastError() != WSAEWOULDBLOCK) {
        return false;
    }
    fd_set ready, failed;
    FD_ZERO(&ready);
    FD_ZERO(&failed);
    FD_SET(sock, &ready);
    FD_SET(sock, &failed);
    timeval timeout{2, 0};
    if (select(0, nullptr, &ready, &failed, &timeout) <= 0 || FD_ISSET(sock, &failed)) {
        return false;
    }
    int size = sizeof(error);
    return getsockopt(sock, SOL_SOCKET, SO_ERROR, reinterpret_cast<char *>(&error), &size) == 0 && error == 0;
#else
    pollfd pending{sock, POLLOUT, 0};
    if (errno != EINPROGRESS || poll(&pending, 1, 2000) <= 0) {
        return false;
    }
    socklen_t size = sizeof(error);
    return getsockopt(sock, SOL_SOCKET, SO_ERROR, &error, &size) == 0 && error == 0;
#endif
}

ReceiveResult read_error(bool partial = false) {
#ifdef _WIN32
    const int error = WSAGetLastError();
    const bool interrupted = error == WSAEINTR;
    const bool empty = error == WSAEWOULDBLOCK;
#else
    const bool interrupted = errno == EINTR;
    const bool empty = errno == EAGAIN || errno == EWOULDBLOCK;
#endif
    if (interrupted) {
        return ReceiveResult::Pending;
    }
    if (!empty) {
        return ReceiveResult::Error;
    }
    return partial ? ReceiveResult::Pending : ReceiveResult::Idle;
}

#pragma pack(push, 1)
struct SilPacket {
    uint32_t magic;
    uint32_t id;
    uint8_t len;
    uint8_t data[64];
};
#pragma pack(pop)
static_assert(sizeof(SilPacket) == 73);
constexpr uint32_t SIL_MAGIC = 0x524F5643;
constexpr uint32_t LEGACY_SIL_MAGIC = 0x58313943;

class SilTcpTransport final : public ICanTransport {
    std::string host;
    uint16_t port;
    socket_handle_t sock{INVALID_SOCKET};
#ifdef _WIN32
    bool winsock_started{false};
#endif
    uint8_t rx_buf[sizeof(SilPacket) * 4]{};
    size_t rx_len{0};
    bool wrote_packet{false};

    void finish_writes() {
        // WSACleanup can discard pending data even after closesocket. Send
        // FIN after the last request and let the bridge consume it. A peer
        // close is a transport event, never proof of a brake latch.
#ifdef _WIN32
        constexpr int write_side = SD_SEND;
#else
        constexpr int write_side = SHUT_WR;
#endif
        if (shutdown(sock, write_side) != 0)
            return;

        using Clock = std::chrono::steady_clock;
        const auto deadline = Clock::now() + std::chrono::milliseconds(250);
        char discard[1024];
        while (Clock::now() < deadline) {
            const auto n = ::recv(sock, discard, sizeof(discard), 0);
            if (n == 0 || (n < 0 && read_error() == ReceiveResult::Error))
                return;
            if (n < 0)
                std::this_thread::sleep_for(std::chrono::milliseconds(2));
        }
    }

    bool extract_buffered_frame(CanFrame &frame) {
        // Keep partial frames, discard noise and reject overlong payloads.
        size_t offset = 0;
        while (rx_len - offset >= sizeof(SilPacket)) {
            SilPacket pkt{};
            std::memcpy(&pkt, rx_buf + offset, sizeof(pkt));
            if ((pkt.magic == SIL_MAGIC || pkt.magic == LEGACY_SIL_MAGIC) && pkt.len <= sizeof(pkt.data)) {
                frame.id = pkt.id;
                frame.len = pkt.len;
                std::memcpy(frame.data, pkt.data, frame.len);
                offset += sizeof(pkt);
                rx_len -= offset;
                std::memmove(rx_buf, rx_buf + offset, rx_len);
                return true;
            }
            ++offset;
        }
        if (offset != 0) {
            rx_len -= offset;
            std::memmove(rx_buf, rx_buf + offset, rx_len);
        }
        return false;
    }

  public:
    SilTcpTransport(std::string h, uint16_t p) : host(std::move(h)), port(p) {}

    ~SilTcpTransport() override {
        if (!IS_INVALID_SOCKET(sock)) {
            if (wrote_packet)
                finish_writes();
            CLOSE_SOCKET(sock);
        }
#ifdef _WIN32
        if (winsock_started) {
            WSACleanup();
        }
#endif
    }

    bool open() override {
#ifdef _WIN32
        WSADATA wsa;
        if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
            return false;
        }
        winsock_started = true;
#endif
        const char *ip = host == "localhost" ? "127.0.0.1" : host.c_str();
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_port = htons(port);
        if (inet_pton(AF_INET, ip, &addr.sin_addr) != 1) {
            std::cerr << "[SilTransport] Invalid IPv4 address: " << host << "\n";
            return false;
        }
        sock = socket(AF_INET, SOCK_STREAM, 0);
        if (IS_INVALID_SOCKET(sock) || !connect_sil(sock, addr)) {
            std::cerr << "[SilTransport] Cannot connect to " << host << ":" << port << "\n";
            return false;
        }
        std::cout << "[SilTransport] Connected to SIL Bridge at " << host << ":" << port << "\n";
        return true;
    }

    bool send(uint32_t can_id, const uint8_t *data, uint8_t len) override {
        if (IS_INVALID_SOCKET(sock) || !data || len > 64) {
            return false;
        }
        SilPacket pkt{SIL_MAGIC, can_id, len, {}};
        std::memcpy(pkt.data, data, len);
#ifdef MSG_NOSIGNAL
        constexpr int flags = MSG_NOSIGNAL;
#else
        constexpr int flags = 0;
#endif
        // Never append another packet to a partial write or queue stale commands.
        if (::send(sock, reinterpret_cast<const char *>(&pkt), sizeof(pkt), flags) != sizeof(pkt))
            return false;
        wrote_packet = true;
        return true;
    }

    ReceiveResult receive(CanFrame &frame) override {
        if (extract_buffered_frame(frame)) {
            return ReceiveResult::Frame;
        }
        const auto n = ::recv(sock, reinterpret_cast<char *>(rx_buf + rx_len), sizeof(rx_buf) - rx_len, 0);
        if (n <= 0) {
            return n < 0 ? read_error(rx_len != 0) : ReceiveResult::Error;
        }
        rx_len += static_cast<size_t>(n);
        return extract_buffered_frame(frame) ? ReceiveResult::Frame : ReceiveResult::Pending;
    }
};

#ifdef __linux__
class SocketCanTransport final : public ICanTransport {
    std::string interface_name;
    int sock{-1};

  public:
    explicit SocketCanTransport(std::string iface) : interface_name(std::move(iface)) {}

    ~SocketCanTransport() override {
        if (sock >= 0) {
            ::close(sock);
        }
    }

    bool open() override {
        if (interface_name.empty() || interface_name.size() >= IFNAMSIZ) {
            std::cerr << "[SocketCAN] Invalid interface name length\n";
            return false;
        }
        sock = socket(PF_CAN, SOCK_RAW, CAN_RAW);
        if (sock < 0) {
            perror("[SocketCAN] socket creation failed");
            return false;
        }
        int canfd_on = 1;
        if (setsockopt(sock, SOL_CAN_RAW, CAN_RAW_FD_FRAMES, &canfd_on, sizeof(canfd_on)) != 0) {
            perror("[SocketCAN] setsockopt CAN_RAW_FD_FRAMES failed");
            return false;
        }
        struct ifreq ifr{};
        std::memcpy(ifr.ifr_name, interface_name.c_str(), interface_name.size() + 1);
        if (ioctl(sock, SIOCGIFINDEX, &ifr) < 0) {
            perror("[SocketCAN] ioctl SIOCGIFINDEX failed");
            return false;
        }
        struct sockaddr_can addr{};
        addr.can_family = AF_CAN;
        addr.can_ifindex = ifr.ifr_ifindex;
        if (bind(sock, reinterpret_cast<struct sockaddr *>(&addr), sizeof(addr)) < 0) {
            perror("[SocketCAN] bind failed");
            return false;
        }
        std::cout << "[SocketCAN] Bound to " << interface_name << " (CAN FD enabled)\n";
        return true;
    }

    bool send(uint32_t can_id, const uint8_t *data, uint8_t len) override {
        if (sock < 0 || !data || len > 64) {
            return false;
        }
        struct canfd_frame frame{};
        frame.can_id = can_id;
        frame.len = len;
        frame.flags = CANFD_BRS;
        std::memcpy(frame.data, data, len);
        return ::send(sock, &frame, sizeof(frame), MSG_DONTWAIT) == sizeof(frame);
    }

    ReceiveResult receive(CanFrame &frame) override {
        struct canfd_frame raw{};
        const auto count = recv(sock, &raw, sizeof(raw), MSG_DONTWAIT);
        if (count < 0) {
            return read_error();
        }
        if ((count != CAN_MTU && count != CANFD_MTU) || raw.len > (count == CAN_MTU ? CAN_MAX_DLEN : CANFD_MAX_DLEN)) {
            return ReceiveResult::Error;
        }
        // Extended, remote and error frames must not masquerade as an 11-bit command.
        frame.id = raw.can_id;
        frame.len = raw.len;
        std::memcpy(frame.data, raw.data, frame.len);
        return ReceiveResult::Frame;
    }
};
#endif
}  // namespace

std::unique_ptr<ICanTransport> make_sil_transport(const std::string &host, uint16_t port) {
    return std::make_unique<SilTcpTransport>(host, port);
}

#ifdef __linux__
std::unique_ptr<ICanTransport> make_socketcan_transport(const std::string &interface_name) {
    return std::make_unique<SocketCanTransport>(interface_name);
}
#endif

}  // namespace rov
