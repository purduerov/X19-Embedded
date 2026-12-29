# F446 development bench

The [default project](Inc/bench_config.h) selects the I²C scanner. It uses
PB8 and PB9 for software I²C, so [startup](Src/main.c) skips CAN1. The
scanner does not exchange ping or telemetry frames with a Raspberry Pi.
The other application targets exercise individual node logic.

Select exactly one application in `Inc/bench_config.h` for `testing_and_rnd.elf`.
The three `bench_node*.elf` targets each use a dedicated application entry point.
The F446 bench simulates dry probes, 5.2 V and a healthy diode. It cannot read
logic current, enable a converter or drive DShot. Treat these readings as test
values only.

The F446 supports classic CAN at 1 Mbit/s with at most eight data bytes.
The F411 lacks CAN. Neither can exchange the 16-byte throttle commands or
48-byte navigation frames used on the CAN FD bus.

## Build without programming a board

From the repository root, build the standalone project with Arm GNU and Ninja.

```sh
cmake -S nodes/testing_and_rnd/Projects --preset Debug
cmake --build nodes/testing_and_rnd/Projects/build/Debug
```

The default image is `nodes/testing_and_rnd/Projects/build/Debug/testing_and_rnd.elf`.
For the scanner in the root project, run `python rov.py build rnd -b f446`.

## Separate G474 CAN FD development bench

The [CAN FD diagnostic](../../sandbox/multinode_can.c) requires the G474.
It sends simulated telemetry for one role and reports received traffic and
controller diagnostics. It defaults to the Node 2 role. Keep these synthetic
frames off a vehicle bus.

```sh
python rov.py build sandbox/multinode_can.c -b g474
python rov.py can timing
```

The G474 uses 1 Mbit/s arbitration and 5 Mbit/s data. The C542 uses
1 Mbit/s arbitration and 4 Mbit/s data. Keep them separate. For the
matching Raspberry Pi settings and outstanding electrical checks see
[CAN and FDCAN ownership](../../docs/target-integration-blockers.md#can-and-fdcan-ownership).
