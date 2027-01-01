# Software-in-the-Loop (SIL) Architecture & Co-Simulation Guide

> **Purdue ROV — X19 Embedded Software-in-the-Loop (SIL) Framework**  
> *Seamless co-simulation of STM32 subsea node firmware and Raspberry Pi 5 ZeroMQ/Protobuf companion software without physical hardware.*

---

## Navigation depth status

Navigation frame `0x200` remains 48 bytes. Byte 41 (zero-based) was reserved
and now carries `depth_status`. All other field offsets are unchanged.

| Value | Meaning | Consumer behavior |
|---|---|---|
| 0 | Legacy sender, status unknown | Accept plausible readings for compatibility. Zero may also mean sensor failure. |
| 1 | Measured | Zero is a valid surface measurement. |
| 2 | Waiting for first measurement | Wait for a completed pressure and temperature conversion. |
| 3 | Sensor unavailable | Ignore the placeholder depth until a good measurement arrives. |

Python clients also read older 33- and 41-byte records as legacy. They
discard truncated frames and treat unknown status codes as unavailable.
The stimulus check fails on unavailable data or a stream that ends while
pending. A failed startup is retried every five seconds. A busy conversion
retains the previous status.

The companion bridge waits for usable depth, a valid IMU sample and an
enclosure temperature received on the current connection within 2.5 s.
`SensorData` has no presence bits for depth and temperature. A real reading
of 0 °C is valid. A missing reading pauses the combined message. The
optional IMU topic remains independent of depth and temperature. Consumers
must detect stale samples.

Node 2 sends IMU status zero with an identity quaternion and zero rates if
acquisition fails. The host treats status zero, a degenerate quaternion or
non-finite rates as unavailable. Valid depth remains visible separately.
The dashboard and bridge both use a fixed simulated Z acceleration of
−9.81 m/s² because `0x200` has no acceleration fields.

## Navigation timestamps

The bridge and dashboard preview preserve the vehicle timestamp. A legacy
frame without a timestamp uses host receive time. The simulator clock has
no common epoch with the host, so `latest_latency_us` stays unset (`None`).

Node 2 timestamps `0x200` with its local microsecond timer until a valid
`0x010` arrives. The first sync sets the offset to the master time plus
estimated link delay minus the local reception time. A stale sequence,
overflowing timestamp or unrepresentable offset cannot refresh the lock.

While locked, each sync can correct at most 50 microseconds. A downward
correction repeats one microsecond every 2 ms until the correction is
complete. This keeps readings from going backward with an advancing
local timer. After an invalid master status, local timer rollback or
more than one second without a valid update, timestamps revert to
local time. Treat a loss of lock or a restart as a change of time base.
Run `python rov.py test --preset sil-sanitize -R "^test_timesync$"`
to check the arithmetic and the transition between updates on a host
with sanitizer support.

## Enclosure pre-dive check

Start Node 1 with the enclosure at ambient pressure. The first valid BME280
sample establishes the reference. A drop greater than 100 hPa starts the
check. The intended pump target in [issue 90](https://github.com/purduerov/X19-Embedded/issues/90)
is about 170 hPa below ambient. Firmware checks the rate once per second
and requires 15 consecutive readings below 10 Pa/s in magnitude. It then
requires 60 consecutive ten-second windows with a rise of at most 170 Pa/min.
A higher rate, lost vacuum, leak flag, failed sensor read or missed sampling
interval during the hold fails the check. The assessment continues after
a pass. Start a new assessment at ambient by restarting Node 1.

CAN `0x210` keeps its 20-byte layout. Byte 17 carries the state.

| Value | Meaning |
|---|---|
| 0 | Atmospheric or legacy sender |
| 1 | Pumping or stabilizing |
| 2 | Testing |
| 3 | Passed |
| 4 | Failed for this run |
| 5 | No valid initial pressure measurement |

A slow leak can fail the pre-dive check without triggering an emergency.
The existing emergency path still handles a 15 hPa rebound from minimum
pressure, at least 80% relative humidity and wet floor probes. A humidity
rise of more than 15 percentage points within a continuous minute also sets
the environmental leak bit. Node 1 retains every observed leak bit in
`0x210` until application initialization, even when a probe dries. While
the first emergency submission is pending, retries include the accumulated
causes. After submission, later events update telemetry without sending
another `0x001`. Submission alone cannot confirm delivery.

The existing interrupt fallback also sets bit 0 if neither floor probe
still reads wet in the handler. Bit 0 alone cannot identify which input
triggered the interrupt. A zero pressure reading means unavailable.

The host tests run the register-level sensor model and advance virtual time.
They do not establish enclosure integrity or actual BME280 noise under pump
and temperature changes. Verify both a known hold and an induced leak
before relying on the measured rates.

## 1. Overview

SIL runs the node applications, CAN FD serialization and simulated companion links on a host. Physical peripheral timing and wiring require separate checks.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                             HOST MACHINE (PC / CI)                          │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  [ PILOT STATION (Simulated / Surface UI) ]                                 │
│    - Publishes JoystickCommand over ZeroMQ (tcp://127.0.0.1:5556)          │
│    - Subscribes to SensorData over ZeroMQ (tcp://127.0.0.1:5555)           │
│                                 │                                           │
│                                 ▼                                           │
│  [ PI 5 CORE CAN <-> ZMQ GATEWAY (X19-Core Codebase) ]                     │
│    - Python `src.python.messaging.Publisher` & `Subscriber`                │
│    - Converts Joystick Protobuf -> 8-Thruster CAN Frame (0x100)            │
│    - Unpacks Navigation Telemetry (0x200) -> Protobuf SensorData           │
│                                 │                                           │
│                         TCP Framing Socket                                  │
│                          (127.0.0.1:8765)                                   │
│                                 ▼                                           │
│  [ STM32 MULTI-NODE SIL ENGINE (sil_bridge_server) ]                         │
│    - Discrete 100 Hz Virtual / Wall-Clock Stepping                          │
│    - In-Memory CAN FD Bus Router (`mock_can.c`)                             │
│    - Synthetic Sensor Injection (`mock_sensors.c`)                          │
│                                                                             │
│    ┌────────────────────┬────────────────────┬────────────────────┐        │
│    ▼                    ▼                    ▼                    ▼        │
│  NODE 1 (Pi Shield)   NODE 2 (Control)     NODE 3 (Power Slab)   CAN FD    │
│  - BME280 leak mon    - 8x ESC PWM ramping - 5x PMBus converters Bus Route │
│  - 0x001 E-Break      - 10x Solenoid GPIOs - 0x005 eFuse Alert    History   │
│  - 0x210 Env Stream   - 0x200 Nav (100 Hz) - 0x300 Power Stream   & Drops   │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Components

1. **`sil_bridge_server` (C Native Executable)**:
   - Compiles Node 1 (`nodes/node1_pi_shield/Core/Src/app.c`), Node 2 (`nodes/node2_control_board/Core/Src/app.c`), and Node 3 (`nodes/node3_power_slab/Core/Src/app.c`) with mock BSP and CAN drivers.
   - Listens on TCP `127.0.0.1:8765`.
   - Steps all node state machines concurrently at 100 Hz.
   - Forwards frames between the virtual CAN bus and the TCP client.

2. **`PiCoreSilBridge` (`tests/sil_companion_bridge/pi_core_sil_bridge.py`)**:
   - Imports directly from `X19-Core`:
     - `src.python.messaging.Publisher`
     - `src.python.messaging.Subscriber`
     - `src.protocols.python.telemetry_pb2`
   - Translates topside ZeroMQ messages to signed CAN commands and publishes simulated telemetry.

3. **`test_full_system_sil.py`**:
   - Automated end-to-end regression test:
     - Boots `sil_bridge_server`.
     - Connects `PiCoreSilBridge`.
     - Publishes pilot joystick movements.
     - Verifies the simulated control board's PWM ramp and watchdog release during a stream of neutral pilot samples.
     - Receives simulated navigation telemetry.
     - Checks the simulated brake latch and solenoid outputs after a stop request.

---

## 3. How to Run the Tests

### Fast CTest Unit & Multi-Node Suite

From the repository root, run the native checks and report the outstanding
board I/O contracts separately.

```sh
python rov.py test --compact
python rov.py test --target --compact
```

### Instrumented simulation and endurance tests

For a fast control regression, run the [accelerated burn-in](#5-headless-fast-forward-mode).
Use a timed soak to exercise TCP framing, scheduling and reconnects.

The `sil-sanitize` preset uses a separate Clang build with AddressSanitizer
and UndefinedBehaviorSanitizer. Use a native Clang installation with the
sanitizer runtimes. CI runs the host tests and Python SIL suite against this
build. To select the same engine locally on Linux or macOS, run

```sh
python rov.py test --soak 600 --seed 341 --preset sil-sanitize
```

For an ordinary host build, run `python rov.py test --soak 600`. This
command builds only the simulator and its dependencies. It ignores any
previous `X19_SIL_SERVER` override. The endurance check starts
a new local process, connects only to its loopback listener and checks every
10 ms snapshot. It exercises all eight simulated thrusters, valve interlocks,
heartbeat loss, short and oversized commands, recovery and reconnection. It ends
by challenging the emergency latch after another reconnect. It reports
missing ticks, stalled telemetry and invalid outputs as failures.

The endurance check uses the private simulator's sensor model. It compares
each navigation timestamp with the preceding output tick, allows the first
depth conversion to finish and checks IMU and enclosure health. It matches
the logic readings on Nodes 1 and 3, checks the converter startup order and
compares reported tether current with the modeled loads. After the stop it
requires a new Node 3 report with the fault bit set and zero current on all
four simulated 12 V channels. The JSON counters `power_ready` and
`power_stopped` count reports with all four converters drawing current
and reports with the latch and zero loads, respectively. This evidence
cannot establish the power-up state of the physical outputs.

The bridge can queue snapshots while the client waits. The test sends a
one-microsecond change on a settled simulated channel immediately after a
conflicting valve command. It requires all coils to be off on the first
snapshot showing that change. A separate change marks the last valid
heartbeat. The test checks the outputs at each 10 ms tick through the
250 ms limit and expects a neutral state at 260 ms.

The duration is the minimum exercise time after arming. The final cycle and
stop check add a few seconds. The seed reproduces the sequence of commands.
After verifying the listener and executable, the test writes a
`soak_started` JSON line to stderr. It identifies the binary actually
launched, including any rebuild during configuration. A `soak_progress`
line follows every five minutes with stream counts, elapsed time, drive
time and simulated time. A failed simulation writes a `soak_failed` JSON
line to stderr with the error and counters, followed by readable details.
Only a successful run writes a JSON object to stdout. It includes the absolute server path, SHA-256 digest
at startup, UTC start time, seed, requested and actual drive durations,
total elapsed time, simulated time, stream counts and final brake state.
If you rebuild during a long check, use the digest to identify the tested
binary. The results describe the software model only.

Check `max_wall_gap_ms` for the longest wall-clock interval between output
snapshots and `gap_after_tick_ms` for the preceding simulation tick.
Suspension, scheduling delays, reconnections and wall-clock adjustments
can all affect this measurement. A long gap cannot excuse an output
failure. Keep interrupted runs separate from completed runs. For a
quick repeatable check, use the [virtual burn-in](#5-headless-fast-forward-mode).

To repeat the Linux CI checks after installing the [Python dependencies](#76-running-the-python-sil-suites), run

```sh
python rov.py test --python-sil --preset sil-sanitize --compact
```

For a quicker check, choose a group and optionally filter the test ID.
The default build uses `build-native`. A preset selects its own simulator
even if `X19_SIL_SERVER` points at a different executable.

```sh
python rov.py test --python-sil dashboard -k reconnect --compact
python rov.py test --python-sil protocol --compact
python rov.py test --python-sil gateway --compact
python rov.py test --python-sil stimulus -k EngineOwnership --compact
```

To reproduce the Windows CI selection on any host with the native build
tools, run the following command. It uses the Python standard library and
checks the gateway, companion link, protocol, watchdog, engine ownership
and dashboard control without launching the Streamlit UI.

```sh
python rov.py test --python-sil loopback --preset sil-debug --compact
```

### Pi gateway checks

Use `python rov.py test --suite gateway --compact` for the offline
kinematics self-test. The `--python-sil gateway` group also builds
`pi_gateway` and `sil_bridge_server` from the same configuration. It
captures traffic on private loopback listeners and reads the simulated
brake state from a new client after an emergency stop request.

For manual tests, the gateway now requires an explicit endpoint. Use
`--sil 127.0.0.1:8765` only with a simulator you own. Connecting
displaces its previous client. During replacement the simulator checks the
old socket for queued emergency and eFuse alerts, discards ordinary commands
and never joins partial packets across connections. It allows eight
nonblocking reads (at most 32 packets). If more bytes remain, the simulator
latches a safety stop because a stop request could be hidden in that backlog.
Linux `--can` selects a real SocketCAN interface and is never used by these
tests.

The gateway listens by default. `--thrust` supplies a single six-axis
sample in the range −1 to +1. The sample expires after 250 ms, including
connection time. Each cycle reads at most 32 frames. A full batch, a
partial simulator packet or an interrupted read delays the first command
and any refresh until the gateway observes an empty queue. The gateway
returns 1 if it cannot submit the sample before expiry or exit.
Expiry, a recognized stop or a normal exit releases held thrust with
one neutral frame. Sending neutral continuously would refresh Node 2's
watchdog and could keep solenoid commands active. `--rate` sets the
monitor rate from 1 through 1000 Hz. The gateway refreshes a held sample
at most every 20 ms (50 Hz) and releases without waiting for that interval.
The sample lifetime stays at 250 ms. An empty receive queue suffices for
the initial send, even before the first output snapshot arrives.

`--estop` opens the selected transport, submits one eight-byte
`0x001` request and exits. After writing, the SIL gateway closes its send
side and allows the peer up to 250 ms to finish closing. This happens after
the final frame and never delays the initial stop request. Exit 0 for that
command means the local write succeeded. Only a separate observation can
confirm the result.
Transport errors return 1. Invalid or conflicting arguments return 2
before a connection opens. Never infer physical power cutoff from these
checks.

### Python companion checks

The local bridge checks use private sockets, a native simulator and
stand-in message objects. They run in single-repository CI.

```sh
python rov.py test --python-sil bridge --compact
```

The companion bridge consumes pending stops before joystick input. Motion
requires a fresh `0x7FE` snapshot from this connection. Duplicate simulation
ticks do not renew the 250 ms feedback window. After a corrupt snapshot or
a clock rollback, the next tick must advance past the last accepted value.
The check handles 32-bit rollover. A partial packet suspends
commands until the bridge can identify it. A failed write retires the socket.
An emergency request blocks motion even if the write fails. Reconnecting
the same bridge never clears the stop. A new bridge still has to check the
simulator's brake readback.

Each step uses only the latest queued joystick position, then checks CAN
again for pending stops. After a reconnect, a feedback gap or 64 consecutive
messages without an empty queue, the bridge discards the backlog and waits
for new input. This limits work per step even if the publisher floods the
queue. The check uses local receive order and assumes no shared clock
between machines.

To exercise the real ZeroMQ publishers, subscribers and Protobuf schemas
in a [multi-repository workspace](#76-running-the-python-sil-suites), run

```sh
python -m pip install pyzmq protobuf
python rov.py test --python-sil companion --compact
```

### Interactive Testing Dashboard (Streamlit GUI)
The browser dashboard shows 100 Hz navigation. The simulator forwards
the first enclosure and power samples immediately, then limits each
stream to 1 Hz. Leak flags bypass the enclosure rate limit.

The dashboard hides expired or disconnected sensor readings from its live
tables. It keeps the last reported leak or Node 3 fault visible. In `0x300`
the legacy `pcb_temp_c` field carries the highest valid PCB or converter
temperature. On a fault, zero can also mean a missing reading. The dashboard
shows those values as unknown. A fault flag alone cannot confirm delivery of
the separate `0x005` alert or a change to the simulated brake.

Set `X19_CORE_DIR` to the Core checkout for the optional wire preview. The
dashboard reads the generated `src/protocols/python/telemetry_pb2.py` there
without starting Core or requiring its messaging package. An absent schema
leaves decoded readings available and the serialized preview empty.

```powershell
cd X19-Embedded
python tests/sil_dashboard/run_dashboard.py
```
Or run directly via Streamlit:
```powershell
cd X19-Embedded
streamlit run tests/sil_dashboard/dashboard_app.py
```
The dashboard starts and stops a native SIL engine, plots telemetry and
provides controls for eight simulated thrusters and five double-acting
valves. The PWM sliders display a compatibility view. A value of 1500 µs
maps to signed throttle zero on the wire. Emergency stop tests the simulated
brake latch. The dashboard cannot establish physical cutoff.

The dashboard waits for its own simulator to report a successful bind,
then for a fresh `0x7FE` output snapshot before it accepts commands. If
the local port is occupied, startup fails and leaves that session alone.
**Stop Engine** keeps the simulator off across browser refreshes until
you choose **Restart Engine**.

### Per-Node and Whole-Vehicle Stimulus Checks

[`tools/can_stimulus.py`](../tools/can_stimulus.py) injects CAN frames and
checks the simulated outputs through `0x7FE`. By default the tool starts
a private engine on IPv4 loopback and shuts it down afterwards. It waits
for that process to confirm its own listener. If another process owns
the port, the tool exits 2 without opening a connection. Choose an unused
port with `--port`.

**Attaching to an existing simulator disconnects its current client.**
The bridge serves one connection at a time. Use `--attach-existing` with
individual checks only when that takeover is intentional. It requires a
running engine and cannot be combined with `--auto`. A remote `--host`
requires this explicit option. The emergency check requests thrust and
latches the simulated brake until the engine restarts.

To select an exact executable, set `X19_SIL_SERVER` to its path. Otherwise
the launcher checks `build-native`, the `sil-debug`, `sil-release` and
`sil-sanitize` preset directories under `build`, then older build trees.
The native executable accepts `--help` offline. A TCP port must be in
1–65535. Use a positive `--fast-forward` count to run without TCP.

```powershell
# Build the native engine the checks drive
cmake -B build-native -G Ninja
cmake --build build-native --target sil_bridge_server

# Whole-vehicle smoke sequence: all eight checks, in the only order that is meaningful
python tools/can_stimulus.py --mode sil --auto

# One check at a time (--help lists the rest)
python tools/can_stimulus.py --mode sil --node2-arm
python tools/can_stimulus.py --mode sil --node2-solenoid 0x0001
```

`--auto` runs the arming gate first, because nothing may send a thruster command before it and the 3000 ms window cannot be observed retroactively. It runs the emergency break **last**, because that latch holds for the life of the engine and every check after it would only be observing a permanently disarmed board.

On a fresh simulator, `--node2-solenoid` waits for the arming window to end
before sending a neutral heartbeat and one valve command. It requires an
observed change to the requested mask, followed by an explicit release to
zero within the 250 ms watchdog window. A stale clock, a latched brake or
an unexpected mask fails the check. No hardware is involved in `--mode sil`.

The thruster checks inspect each `0x7FE` frame in a TCP read, including
intermediate frames. A hold starts with the first accepted sample and must
cover **more than 250 ms on the simulator clock**. A stalled clock, a backwards
step or a gap longer than 250 ms invalidates the measurement. The 32-bit
millisecond counter may wrap. For example, a request of 1750 µs represents
+500 on the wire. At 600 units per second its ramp from neutral takes about
833 ms of simulated time before the hold.

All stimulus checks validate the size, pulse widths, brake flag and valve
mask of every output snapshot they use. A brake report requires neutral
pulses and a clear mask. Raw frame capture remains available for diagnosis.

The telemetry monitors check every simulator tick, including intermediate
ticks in one TCP read. A single tick, a repeated tick or a backwards step
cannot establish a rate. The enclosure and power monitors allow a bounded
extension on slow hosts to observe a repeat. Without a simulator clock
the monitors use wall time and label the simulated rate unmeasured.

After a thrust or valve probe sends a command, it requests release even if
readback fails. A release request alone cannot confirm the output state.
The emergency-stop check needs advancing readback after the unauthorized
frame and during the post-stop thrust probe. The brake must stay latched
with all eight channels neutral and the solenoid mask clear.

| Flag | Asserts |
|---|---|
| `--node1-env` | `0x210` enclosure telemetry decodes, with leak flags clear |
| `--node2-arm` | outputs held neutral for the first 3000 ms of sim time against a resent 1700 us command, then took effect and released |
| `--node2-thruster N US` | channel `N` held `US` past the 250 ms watchdog with the other seven neutral, then released |
| `--node2-all US` | all eight channels held `US` past the watchdog, then released |
| `--node2-solenoid MASK` | the board reports the requested nonzero mask (at most one coil per valve), then releases to `0x0000` |
| `--node2-depth S` | `0x200` reaches the 20 Hz minimum for this check and ends with usable depth. The design rate is 100 Hz. |
| `--node3-power` | Repeated `0x300` samples have clear flags and plausible rail, load and peak temperature readings. |
| `--emergency-break` | the authorized `AA 55 01` frame latches the brake, an unauthorized `AA 56 01` is ignored, and a later 1800 us command does not resume thrust |
| `--raw-send ID:HEX` | the write reached the transport; asserts nothing about the vehicle |
| `--sniff S` | Counts standard data frames for `S` seconds, prints up to five examples per ID and excludes the SIL-only `0x7FE` channel. |

Use finite, nonnegative seconds for `--sniff` and `--node2-depth`. An empty
capture cannot pass. The telemetry checks validate samples as they arrive,
keeping counters, the latest reading and the first sample error. An
intermediate fault still fails the check even when the last sample is healthy.

The power check reads current and power limits from `rov_parameters.h`.
It allows for rounding to mV and mA when checking tether and logic rail
power. The frame carries each converter's current but omits its output
voltage, so this check cannot verify individual converter wattage.
The peak temperature has no sensor ID. A converter may legitimately
exceed the lower PCB threshold. A peak at or above both thresholds in
`rov_safety.h` fails the check even with a clear fault bit. A passing
report cannot establish which sensor provided the peak or verify cutoff.

### Migrating Node 2 commands

Use `python tools/can_stimulus.py --mode sil --node2-depth 2`. The old
`node2_stimulus.py` wrapper has been removed. Migrate scripts before use.

| Retired flag | Current flag |
|---|---|
| `--test-thruster`, `--test-all` | `--node2-thruster`, `--node2-all` |
| `--test-arm`, `--test-depth` | `--node2-arm`, `--node2-depth` |
| `--test-solenoid`, `--test-emergency` | `--node2-solenoid`, `--emergency-break` |
| `--serial-port` | `--uart-port` |

Configure CAN bitrates on the interface and use `--interface` to select it.
The emergency check commands thrust before it tests the latch. Run it only
on an isolated simulation you control.

### Unified `rov can` Tooling with SIL Bridge

Use a private SIL bridge for the following commands. Run the emergency stop
last because it latches the simulated brake.

```sh
python rov.py can --sil localhost:8765 sniff -t 2
python rov.py can --sil localhost:8765 pwm 100 0 0 0 0 0 0 0 -t 1
python rov.py can --sil localhost:8765 estop
```

The `pwm` subcommand uses signed throttle from −1000 to +1000 and attempts
a final zero frame. The dashboard and `can_stimulus.py` still display
equivalent pulse widths. For example, 1750 µs maps to +500 throttle units.
At the configured 600 units per second, that ramp takes about 833 ms from
neutral, rounded up to a simulation step. Stimulus checks retain every
decoded output snapshot in a TCP read, including intermediate ticks.

In Python, pass either `throttle` or `pwm_us` to `ThrusterCommand`.
The PWM input requires eight whole values from 1000 to 2000 µs. Neutral
is 1500 µs. Passing zero as a pulse width now fails, as does requesting
both coils of one valve or sending a solenoid mask with reserved bits set.
For received throttle, the simulated pulse-width display rounds odd
magnitudes toward zero. Signed values of −1 and +1 both display as 1500 µs
but keep their original wire values. Only signed zero requests a stop.

The C command packers enforce the same signed throttle and solenoid limits.
Check for `ROV_OK` before sending. On rejection the packed length is zero
and the buffer still holds its previous bytes. Pass only the received
payload to the C and Python decoders. The [CAN database](../shared/can/x19_rov.dbc)
defines exactly **16 bytes for 0x100** and **2 bytes for 0x110**. Stop padding
either command to a larger frame. A wrong-length throttle cannot refresh
the Node 2 watchdog. A wrong-length valve command clears the simulated coils.
Both decoders still ignore reserved bits in a two-byte solenoid capture.

### Node 2 receive queue and valve interlocks

Node 2 makes at most 32 receive polls per step. One poll must see both
queues empty before the node can apply motion. If all 32 polls return
frames, even valid commands in that batch are discarded and the outputs
return to neutral. A later release could still be waiting. Node 2 ignores
motion through the first healthy drain, including across arming or bus-off.
The next fresh thrust command can then restore the heartbeat. Emergency
and eFuse alerts are still handled while draining.

A valve release takes effect immediately. Node 2 waits until the batch
and DShot service succeed before applying a nonzero mask. For example,
a request for coil 1 followed by a release in the same batch leaves coil 1
off for the entire step if it started off. The mock tracks every selected
coil so a brief pulse cannot disappear behind the final output snapshot.

On the step that detects heartbeat expiry, all coils remain off even if
the queue already contains a valid thrust frame and a new valve mask.
The thrust frame can start the next ramp. Reopening a valve requires a
later request while the heartbeat is valid. The limit is inclusive at
250 ms. At 100 Hz the first expired tick is 260 ms.

When the controller reports a pending frame but cannot read it, Node 2
clears thrust and coils and waits for the queue to drain. Node 3 requires
an empty stop queue before requesting another converter enable. The host
tests inject a read failure with a stop still queued and verify that the
stop is handled when reads resume.

The dashboard, stimulus reports and sniffer use the CAN database's valve
numbers 1 through 5. Channels 0 through 9 are bit positions. For example,
0x0201 requests valve 1 extend and valve 5 retract. A decoded command
shows a request. Check the mock output snapshot for the simulated response.

---

## 4. 6-DOF Hydrodynamic & Electrical Plant Simulation

The SIL engine includes a physics plant model ([`tests/mocks/mock_physics.c`](../tests/mocks/mock_physics.c) / [`tests/mocks/mock_physics.h`](../tests/mocks/mock_physics.h)) that simulates closed-loop ROV dynamics:

- **6-DOF Rigid-Body Dynamics**: Linear velocities ($u, v, w$), world coordinates ($x, y, z$), orientation quaternions ($q_w, q_x, q_y, q_z$), and body angular rates ($p, q, r$).
- **Hydrodynamic Forces**:
  - Restoring forces from vehicle mass (18.5 kg) and net positive buoyancy (+2.1 N upward).
  - Non-linear quadratic and linear hydrodynamic drag in surge, sway, and heave.
  - Thruster force allocation matrix for 4 horizontal vectored and 4 vertical thrusters based on T200 PWM-thrust curves.
- **Electrical & Thermal Plant**:
  - Thruster electrical current consumption modeling based on commanded PWM.
  - Current distribution across the 4x 12V 300W DC-DC converter bricks.
  - Converter temperature modeling and 25A eFuse overcurrent trip protection.
  - Device models supply MS5837 conversion data, converter PMBus responses and INA226/INA237 registers.

---

## 5. Headless Fast-Forward Mode

Run the burn-in suite to check all three nodes against the bridge's sensor
and physics models. No sockets, devices or real-time sleeps are involved.

```sh
python rov.py test --suite burnin --preset sil-release --compact
python rov.py test -k burnin_drive --preset sil-sanitize --compact
```

The first command checks 100,000 idle ticks, 10,000 alternating ramp ticks
and seven hours of simulated driving at 100 Hz. The second selects the
driving case alone. Each simulated second exercises a signed ramp, a valve
conflict and an oversized command. At 250 ms after the last valid command
the outputs must still be active. At 260 ms they must be neutral. The test
checks all eight channels and the three telemetry streams on every tick.
It delivers the final emergency stop to the control board first and the
power board two ticks later. This isolates the control board's reaction
before either board can trip the shared mock brake on the other's behalf.
The test challenges the latch with fresh commands. Failures include the
virtual clock and transmitted frame count.

To advance an idle vehicle for a specific number of ticks, use the bridge's
`--fast-forward` mode. It prints progress and leaves the assertions to the
burn-in suite.

```powershell
# Run 10,000 cycles (100 seconds of virtual simulation time) at maximum CPU speed
./build-native/tests/sil_bridge_server --fast-forward 10000
```

---

## 6. CTest suite

CTest registers the following host suites. Section 7.8 covers the additional startup and board-I/O checks.

Use `python rov.py test -R '^test_safety$' --compact` to run the entire safety
executable. Use `python rov.py test -k heartbeat --compact` for the Unity
watchdog cases. CMake derives `case:` labels from `ROV_RUN_TEST` calls.
The CLI selects matching executables first and then filters cases in the
Unity process. A filter that matches no registered case fails. Use `-R`
for standalone executables without Unity cases.

Run `python rov.py test --list --suite safety -k heartbeat` to see the
matching CTest name and its two Unity cases. Use `--list --target` to
inspect the readiness checks. Listing configures a host build tree and
queries its registry. It does not build or run the selected tests. An empty
selection is an error. For the Python suites, `--dry-run` shows the selected
modules or group instead.

Filtered runs ask CTest which tests match after configuring the build.
The CLI builds the targets named by their `build:` labels, including any
helper binary used by a Python test. A script with no compiled dependencies
uses `build:none`. The CLI builds the full tree for unfiltered runs and if
the selected tests lack build metadata. Use `--dry-run` to see the query
without touching the build tree.

| # | Test Target | Description |
|---|---|---|
| 1 | `test_unity_smoke` | Unity framework vendoring smoke check |
| 2 | `test_rov_test_main` | ROV_TEST_MAIN/ROV_RUN_TEST filter harness behaviour |
| 3 | `test_sil_vehicle` | Central node registry count and naming |
| 4 | `test_sil_clock` | Unified SIL virtual clock semantics |
| 5 | `test_can_protocol` | CAN FD frame serialization, unpacking, and validation |
| 6 | `test_pwm_ramp` | PWM pulse-width limits, slew rate in microseconds and curve shaping |
| 7 | `test_safety` | Watchdog timeouts and emergency break triggers |
| 8 | `test_i2c_recovery` | 9-clock bit-bang I2C bus clear routine |
| 9 | `test_rov_i2c` | Injected I2C bus contract and `mem_*` helper semantics |
| 10 | `test_timesync` | Distributed vehicle clock synchronization and time slew |
| 11 | `test_bsp` | Board support package time, PWM bounds, and emergency brake |
| 12 | `test_mock_i2c_bus` | Mock BSP I2C bus, byte and 16-bit word registers, fault injection, and presence probe |
| 13 | `test_driver_bme280` | BME280 driver against the inverse datasheet model |
| 14 | `test_driver_ms5837` | MS5837 pressure sensor driver |
| 15 | `test_driver_ina226` | INA226 die-ID probe, bus/shunt register reads, conversion, and fault propagation |
| 16 | `test_driver_tcan1044` | TCAN1044 CAN transceiver driver |
| 17 | `test_driver_tps25990` | TPS25990 device identity, DIRECT scaling and incomplete transfers |
| 18 | `test_driver_lsm6dsoxtr` | Legacy LSM6DSOXTR pose adapter and gyro normalization |
| 19 | `test_driver_bmi270` | BMI270 pose adapter and multi-step gyro integration |
| 20 | `test_driver_ina237` | INA237 bus/shunt/die-temperature register reads, conversion, and fault propagation |
| 21 | `test_driver_tmp1075` | TMP1075 temperature register read, sign extension, and fault propagation |
| 22 | `test_driver_dshot` | DShot / BDShot ESC protocol and telemetry decoder driver |
| 23 | `test_driver_pmbus_brick` | PMBus brick driver |
| 24 | `test_mock_physics` | Closed-loop 6-DOF hydrodynamic physics and closed-loop depth PID hold |
| 25 | `test_node1_pi_shield` | Pi Shield enclosure pressure, humidity, and leak detection |
| 26 | `test_node2_control_board` | Control board thruster slew rate, solenoid actuation, and 100 Hz nav stream |
| 27 | `test_node3_power_slab` | Power slab PMBus telemetry, current monitoring, and 20 Hz power stream |
| 28 | `test_multi_node_bus` | Full virtual CAN FD bus integration across all 3 nodes and Pi Core |
| 29 | `test_services` | Domain service interfaces unit tests |
| 30 | `test_sil_safety` | Tether watchdog SLA, emergency break virtual-time latency, and pneumatics |
| 31 | `test_sil_power` | Full thruster load current modeling, eFuse protection, and telemetry continuity |
| 32 | `test_sil_fuzz` | 1,000 randomized malformed CAN FD frames and Bus-Off fault recovery |
| 33 | `test_sil_burnin` | Idle stability, alternating ramps and seven simulated hours of motion, watchdog stops and telemetry |
| 34 | `test_sil_bridge_logical` | Logical-clock engine step determinism |
| 35 | `test_registry_consistency` | CMake test registry matches rov.toml (drift guard) |
| 36 | `test_suite_manifest` | Guide suite list matches CTest registrations (drift guard) |
| 37 | `test_pi_gateway_mix` | Pi gateway 6-DOF thruster mixing without a transport |
| 38 | `test_c542_outputs` | C542 GPIO routing, depth transfers, DShot bursts and injected failures with a fake HAL2 |
| 39 | `test_g474_outputs` | Legacy G474 PWM startup, partial failures, brake latch, UART and unmapped solenoids with a fake HAL |
| 40 | `test_imu_hardware_gate` | Firmware without SPI acquisition rejects initialization and reads without linking the SIL provider |
| 41 | `test_spin_bench` | G474 operator guard, tick rollover and timed BDShot reply validation |
| 42 | `test_spin_dma` | G474 timer shutdown and fault latch under injected DMA errors |
| 43 | `test_g474_passive` | Unavailable leak and power inputs, failed DShot initialization and idle timers after PWM and DShot requests |
| 44 | `test_throttle_ramp` | Signed throttle reversals, zero and negative budgets, saturation and integer limits |
| 45 | `test_command_codec` | Python and compiled C command handling across every 16-bit throttle field and coil mask, including mock DShot readback |

`tests/test_suite_manifest.py` and `tests/test_registry_consistency.py` are the two drift guards wired to CTest; the live CTest registry is the source of truth the guide enumerates above via `ctest --test-dir build-native -N`.

---

## 7. Control Contract, Exit Status, and Test Discovery

### 7.1 The dashboard deadman

On macOS, short control waits use a cancelable one-shot timer to reduce timer coalescing. The [timer flags](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/event.h) apply only to that wait. The worker uses the ordinary event wait on other platforms.

The [dashboard worker](../tests/sil_dashboard/sil_dashboard_client.py) resends the last accepted thrust command every **50 ms (20 Hz)**. On the first firmware step more than **250 ms** after the last valid command, Node 2 forces neutral and clears the solenoids. The [timeout constant](../shared/include/rov_parameters.h) also drives the Python checks. After the initial arming period, a fresh valid throttle command resumes ramping from neutral. An emergency break stays latched.

The dashboard also stops transmitting if **250 ms** pass on the host without
an advancing `0x7FE` output snapshot. Repeated timestamps and unrelated CAN
traffic cannot extend that deadline. A backward clock jump or an impossible
output value ends the session immediately. The dashboard marks missing or
stale readbacks unavailable. A local stop request alone cannot confirm a
simulated brake. Choose **Restart Engine** to start a new session after a
feedback fault.

| Operator action | Control state | 20 Hz worker |
| :--- | :--- | :--- |
| Non-neutral thruster or pilot command | `RUNNING` | running; the heartbeat stays refreshed |
| All-neutral command, `send_pwms([1500] * 8)` | `ARMED` | **stopped** |
| **All Stop** button | `STOPPED` | stopped, after one confirming neutral frame |
| **E-Stop** button | `ESTOP` | stops, then sends `0x001` with `AA 55 01` |
| Incoming stop, eFuse trip or active brake readback | `ESTOP` | stops without retransmitting the alert |

The dashboard and companion bridge recognize the same prefixes as Node 2.
An emergency request starts with `AA 55` on `0x001`. An eFuse alert starts
with `EF 01` on `0x005` and carries fault flags in byte 2. These requests
inhibit further thrust and valve commands. Only the SIL output-status
frame confirms the simulated brake state. Disconnecting or reconnecting
preserves a dashboard stop. Use **Restart Engine** to start a fresh
simulation. A failed launch or another stop during startup leaves the
latch set.

**All Stop sends neutral once and stops the worker.** Continuously resending neutral would keep the heartbeat alive and prevent the watchdog from releasing the solenoids. Each browser tab keeps its own command baseline so opening a second tab cannot silently resume held thrust.

### 7.2 Exit status of the stimulus tools

`tools/can_stimulus.py` uses these exit codes.

| Status | Meaning |
| --- | --- |
| `0` | every selected check **observed** what it required |
| `1` | at least one check failed, or the engine could not be reached |
| `2` | usage error: no action selected, an unusable value, an unknown flag, or a refusal to actuate an engine this run did not start (see 3) |

A nonzero exit means a required SIL observation was **missing, malformed, stale, or incorrect**. It never means a crash was swallowed: each check turns its own observation failures into a failed result, a guard converts anything that still escapes into a failed result, and the CLI turns a failure to reach the transport into a nonzero status. The tool cannot report success while a check did not actually run. Every result is also streamed as it completes, so a run killed part way through still leaves per-check evidence in its output.

On CAN and UART, checks that require the simulator's `0x7FE` readback
refuse before writing. **The explicit `--raw-send` action can write to a
physical transport.** Its result says only whether the write succeeded.

The vehicle uses 11-bit identifiers. Both `rov can sniff` and the standalone
sniffer display [python-can error, remote and extended frames](https://python-can.readthedocs.io/en/stable/message.html)
separately. These frames cannot confirm a stop request or count toward
telemetry checks, even when their numeric ID and bytes match a vehicle frame.

The stimulus CLI validates all selected `--raw-send` identifiers and the
required prefixes on `0x001` and `0x005` before connecting. SIL rejects
IDs above `0x7FF`. The explicit Python CAN backend retains extended raw
writes. A transport failure during a valid batch can still leave earlier
frames submitted.

#### Exact CAN FD lengths

`rov can send` on SocketCAN and `can_stimulus.py --mode can --raw-send`
accept 0 through 8, 12, 16, 20, 24, 32, 48 or 64 bytes. The tools
reject other lengths before opening a bus. The stimulus tool checks every
write in the batch first.

The [python-can SocketCAN encoder](https://python-can.readthedocs.io/en/stable/_modules/can/interfaces/socketcan/socketcan.html#build_can_frame)
can pad data up to the next representable size. A 13 to 15 byte frame
could become a 16-byte thrust command. Use the TCP simulator for malformed
frames. Its packet header preserves the supplied byte count.

### 7.3 What the emergency check observes

In SIL, `--emergency-break` requests 1800 µs on all eight channels and
waits for non-neutral readback. It requests neutral and observes the
release before sending `AA 55 01`. It then challenges the latched brake
with a new thrust command. Every sample from the first latched frame must
show a latched brake, neutral thrust and a clear solenoid mask.

### 7.4 The arming check needs a fresh engine

`--node2-arm` checks that the outputs stay neutral during the first 3000 ms
of simulated time while a 1700 µs command repeats, then respond once the
gate opens. The check fails if the first snapshot arrives after the window.

```
[FAIL] node2_arming: the arming gate was already open when the first snapshot arrived
(sim_time_ms=NNNN >= 3000), so the mandatory 3000 ms window could not be observed.
Restart the engine (or let this tool launch one) and run the arming check first.
```

Run it first, against a fresh engine. That is why `--auto` puts it first, why the tool refuses to run against an engine it did not start (3), and why every per-node integration test starts an engine of its own. `NNNN` is whatever the engine's virtual clock had already reached; a real capture on a developer machine read `4090`.

### 7.4a Simulation time and wall time

The TCP bridge defaults to `--realtime`. Its clock advances by 10 ms per
step and it aims for 100 steps per wall-clock second. A busy host can
fall behind. In `--logical` mode the bridge omits the pacing delay, so
the arming window may close before a client can observe it. Use the
default mode for dashboard, arming and watchdog checks.

Check the `sim_time_ms` field in the output snapshots when investigating
low frame counts. A wall-clock timeout may end a check before the expected
number of simulated periods has elapsed. Without snapshots the tool reports
the simulated rate as `UNMEASURED`. The CTest logical-clock case runs
separately from the real-time TCP checks.

### 7.5 Selecting a built simulator

The [stimulus launcher](#per-node-and-whole-vehicle-stimulus-checks), dashboard
and direct Python tests honor `X19_SIL_SERVER`. For example, in PowerShell

```powershell
$env:X19_SIL_SERVER = (Resolve-Path "build-native/tests/sil_bridge_server.exe").Path
python -m tests.sil_stimulus.soak --seconds 60
Remove-Item Env:X19_SIL_SERVER
```

### 7.6 Running the Python SIL suites

Install the dashboard and CAN test dependencies in the active Python
environment. The same commands work in PowerShell and a POSIX shell.

```sh
python -m pip install "streamlit>=1.40,<2" python-can cantools
python rov.py test --python-sil --compact
```

Use `--python-sil` alone for this repository or choose `bridge`, `dashboard`, `protocol`,
`gateway`, `stimulus`, `loopback`, `soak` or `hil`. The `hil` group uses a fake clock and a mock
bus. The `soak` group runs short regression cases. For a timed run, use
the [endurance command](#instrumented-simulation-and-endurance-tests).
Use `-k` with a literal, case-sensitive substring of the Python test ID.
CTest filters such as `-R`, `--suite`, `--node` and `--target` apply to
separate runs. Preview the selection and build commands with `--dry-run`.
Omit `--compact` for full test names and tracebacks.

CI uses Python 3.14. Select `--python-sil companion` separately for the
multi-repository tests. Install `pyzmq` and `protobuf` and make X19-Core
and X19-Surface available. Set `X19_WORKSPACE_ROOT` for a shared parent
or `X19_CORE_DIR` and `X19_SURFACE_DIR` for the individual checkout roots.
An explicit repository path overrides the workspace. The runner checks
for both messaging code and generated `telemetry_pb2.py` and rejects a
missing configured path. Both repositories define `telemetry.proto`.
The integration test loads Surface in a separate descriptor pool, then
serializes commands and telemetry with the sender's schema and decodes them
with the receiver's schema. This checks compatibility of the shared fields
even when Core defines extra messages or joystick options.

### 7.7 Detecting skipped tests

`python rov.py test --python-sil` reads the Python test results directly.
A missing simulator, an empty selection, a failed test or any skip fails
the command. The unfiltered suite requires at least 250 tests and a
result from every required module. The `dashboard`, `stimulus` and
`loopback` groups check their own modules unless you specify a filter.
Direct `unittest` discovery can return success when a missing dependency
skips an entire module. Both local and CI runs use the stricter command.

### 7.8 Startup and hardware readiness

```powershell
ctest --test-dir build-native -E "^target_bsp_" --no-tests=error --output-on-failure
ctest --test-dir build-native -R "^target_bsp_" --no-tests=error --output-on-failure
```

The first command is required in CI. It includes all five startup checks.
Node 1 and Node 3 call fake HAL functions from their real entry points.
The C542 test runs the real Node 2 entry point and generated `mx_system_init`
with fake peripherals. It injects an error at each stage and checks the
successful path reaches `app_main`. The root and standalone G474 checks
scan their respective entry points for ordered calls. The latter two
can catch a deleted call but cannot establish runtime behavior.

The second command reports three outstanding board requirements. CI
shows the failures separately with `continue-on-error`.

| Test | Remaining requirement |
|---|---|
| `target_bsp_node1` | Map both leak probes and the emergency cutoff to verified pins. |
| `target_bsp_node2` | Verify an independent physical stop for both DShot banks. The C542 pin map lacks TIM1_BKIN. |
| `target_bsp_node3` | Provide an independent logic-rail measurement, controllable converter enables and a real diode-status source. |

The active C542 and G474 platform tests exercise output requests with fake
HALs. Physical power removal, pin routing, bus timing and startup on each
board require [target integration and bench checks](target-integration-blockers.md).
