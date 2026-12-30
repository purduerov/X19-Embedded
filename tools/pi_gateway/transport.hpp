#pragma once

#include <cstdint>
#include <memory>
#include <string>

namespace rov {

struct CanFrame {
    uint32_t id{0};
    uint8_t len{0};
    uint8_t data[64]{0};
};

// Only Idle means the receive queue was drained. Pending covers an
// interrupted read or a partial frame. EOF and I/O faults end the stream.
enum class ReceiveResult { Frame, Idle, Pending, Error };

class ICanTransport {
  public:
    virtual ~ICanTransport() = default;
    virtual bool open() = 0;
    virtual bool send(uint32_t can_id, const uint8_t *data, uint8_t len) = 0;
    virtual ReceiveResult receive(CanFrame &frame) = 0;
};

std::unique_ptr<ICanTransport> make_sil_transport(const std::string &host, uint16_t port);
#ifdef __linux__
std::unique_ptr<ICanTransport> make_socketcan_transport(const std::string &interface_name);
#endif

}  // namespace rov
