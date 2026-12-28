# X19 CAN FD host and G474 application builds

**There is no device bootloader in this repository.** The Python tool implements
the proposed version 2 host protocol below. A compatible device must check the
partition, acknowledge each write, verify the image and implement the jump.
An old two-byte acknowledgment cannot get the host past its first ping.
The transfer ID filters stale traffic. It provides no authentication.

## Build an application for an offset partition

Run these commands at the repository root with the ARM toolchain installed.

~~~sh
cmake --preset arm-m4-debug
cmake --build --preset arm-m4-debug --target g474_node2_control_board_app
~~~

The explicit targets are `g474_node1_pi_shield_app`,
`g474_node2_control_board_app` and `g474_node3_power_slab_app`. Each produces
a `.bin` and `.elf` in `build/arm-m4-debug/boards/g474_nucleo/`. The G474
linker reserves the first 16 KiB of its 512 KiB flash. SystemInit sets VTOR
to `0x08004000`. The normal SWD images remain at `0x08000000`. These builds
do not establish the layout of a custom C542 board.

## Host interface

Install `python-can` and configure the SocketCAN adapter for the same timing
as the receiver. The G474 bench configuration uses 1 Mbit/s arbitration and
5 Mbit/s data. The following syntax is for a future compatible receiver.

~~~sh
python bootloader/tools/can_flash.py --interface can0 --target control_board --bin build/arm-m4-debug/boards/g474_nucleo/g474_node2_control_board_app.bin
~~~

`--channel`, `--node-id` and a positional binary path are also supported. The
host checks the image size, stack pointer and Thumb reset vector before opening
the bus. These checks cannot establish board identity or authenticity. A zero
exit status means the device acknowledged verification and the jump request.
The application still needs to be observed after boot.

## Protocol v2

All frames use standard identifiers, CAN FD with bit-rate switching and
little-endian integers. The host pads the image **once** to a 16-byte boundary
with `0xFF`. The advertised size and CRC32 (zlib) cover exactly those bytes.

On `0x700`, control frames are 16 bytes in `<BBBBIII` order. Fields are
opcode, target node, version (2), reply-to (zero in requests), random
transfer ID, argument 0 and argument 1. Only one request may be outstanding.

| Opcode | Argument 0 | Argument 1 | Required device action |
| --- | --- | --- | --- |
| 1 PING | App start | Padded size | Validate the node, version, address and capacity before authorizing erase |
| 2 ERASE | App start | Padded size | Erase only the accepted application range |
| 3 START | Padded size | CRC32 | Begin a new sequential transfer |
| 8 WRITE response | Chunk index | CRC16 | Acknowledge only after programming the specified bytes |
| 4 VERIFY | Padded size | CRC32 | Verify the programmed image |
| 5 JUMP | App start | 0 | Validate the vector table and acknowledge before handoff |

A response uses opcode 6 (ACK) or 7 (NACK). It identifies the original
opcode in reply-to and echoes the node, version, transfer ID and both
arguments. A matching NACK or timeout stops the transfer. The host ignores
unrelated traffic, stale responses and malformed frames.

On `0x701`, the 64-byte data layout is `<BBHI48s6xH`. The fields are node,
valid length (16, 32 or 48), zero-based index, transfer ID, a 48-byte data
slot, six zero bytes and a CRC16-CCITT (initial `0xFFFF`) over bytes 0 through
61. The receiver must ignore other nodes and sessions and reject out-of-order
or out-of-range writes. Program only the declared length at
`app_start + 48 * index`. Extra `0xFF` bytes in the last wire slot are
excluded from the programmed image and CRC32.
