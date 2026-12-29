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

// A quiet bus is normal. EOF and I/O faults must end the command stream.
enum class ReceiveResult { Frame, Idle, Error };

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
