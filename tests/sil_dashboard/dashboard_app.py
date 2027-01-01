"""
Purdue ROV Software-in-the-Loop (SIL) Interactive Testing Dashboard.
Powered by Streamlit.

Enables live hardware-free testing and end-to-end verification strictly within X19-Embedded:
- SIL pilot controls: 6-DOF inputs mapped to simulated CAN commands.
- End-to-End Message Pipeline Tracer:
    Downlink: Dashboard controls -> SIL CAN injection -> native C application logic
    Uplink:   Native C telemetry -> SIL CAN frames -> dashboard packet decoder and gauges
- Raw CAN Bus Monitor & Packet Inspector (Tab 6): Live frame stream, hex inspector, and filtering.
- Live C Firmware Console & Code Verification (Tab 7): Real-time stdout from sil_bridge_server.exe.
- Direct Thruster & Solenoid Control (Tab 2).
- Real-time live gauges: 100 Hz Navigation (Tab 3), Environmental & Leak (Tab 4), Power Slab (Tab 5).
"""

import os
import sys
import time
import weakref

import streamlit as st

dashboard_dir = os.path.dirname(os.path.abspath(__file__))
if dashboard_dir not in sys.path:
    sys.path.insert(0, dashboard_dir)

from sil_dashboard_client import (
    CAN_ID_NAV_TELEMETRY,
    CAN_ID_ENV_TELEMETRY,
    CAN_ID_POWER_TELEMETRY,
    CAN_ID_SIL_OUTPUT_STATUS,
    ControlState,
    SilDashboardClient,
    environment_available,
    output_status_is_current,
    stream_age_label,
    stream_is_current,
)
from tools.rov_can.protocol import SOLENOID_VALVES, ThrusterCommand, solenoid_channel_label

# --- Control-surface handlers ------------------------------------------------
# Every action that can put a command on the wire, or decide that the command
# path is live, lives in a module-level function rather than inline in main().
# main() is Streamlit code: it cannot be imported and called without a running
# Streamlit server, so inlining these would make the safety wiring untestable.
# tests/sil_stimulus/test_dashboard_app.py drives them directly.
#
# None of these helpers hold a Streamlit reference and none of them may transmit
# on their own except through the client: the 20 Hz control worker owns the
# command cadence, and the UI only decides *what* is held.

# Colour, label, and operator-facing explanation for each deadman state.
# RUNNING and ESTOP are visually separated from the two safe idle states
# (ARMED, STOPPED) because they are the states in which the vehicle can move.
_CONTROL_STATE_PRESENTATION = {
    ControlState.RUNNING: (
        "RUNNING",
        "green",
        "The 20 Hz control worker is transmitting heartbeat refreshes. "
        "Check output readback to see how the simulated board responded.",
    ),
    ControlState.ARMED: (
        "ARMED",
        "blue",
        "Transport up, no command held. The heartbeat is not refreshed, "
        "so the firmware watchdog can lapse and release the solenoids.",
    ),
    ControlState.STOPPED: (
        "STOPPED",
        "orange",
        "Explicit stop or worker fault. No command is being transmitted. "
        "Check output readback for neutral.",
    ),
    ControlState.ESTOP: (
        "ESTOP",
        "red",
        "Emergency break latched. Every command is refused until the SIL engine "
        "is explicitly restarted.",
    ),
    ControlState.DISCONNECTED: (
        "DISCONNECTED",
        "gray",
        "No SIL transport. Nothing is transmitted and the control path is dead.",
    ),
}

_UNKNOWN_STATE_PRESENTATION = (
    "UNKNOWN",
    "red",
    "The client reported a control state this dashboard does not recognise. "
    "Treat the control path as unsafe.",
)


def all_stop(client) -> bool:
    """
    Operator STOP: cancel the held command and drive the outputs neutral.

    This must be ``request_stop()`` and not a neutral PWM command.  A neutral
    command goes to ARMED and stops the worker, which is safe, but it leaves the
    operator in the same state as merely releasing the stick.  ``request_stop()``
    is also the transition that keeps the dashboard's slider diffs quiet: it
    leaves the client's record of the operator's commanded values alone, so the
    next render finds nothing to re-send.
    """
    return bool(client.request_stop())


def stop_engine(client) -> None:
    """
    Operator "Stop Engine": shut the SIL engine down.

    Intentionally does *not* clear a latched E-stop -- see :func:`ensure_transport`.
    Shutting the engine down is the operator asking for less, never for the
    emergency break to be disarmed.
    """
    client.stop_server_process()


def restart_engine(client, settle_s: float = 0.3) -> bool:
    """
    Operator "Restart Engine": the explicit action that clears a latched E-stop.

    The new child has to confirm its own listener before the dashboard
    connects. A failed launch could mean somebody else owns the port.
    """
    return client.restart_engine(settle_s)


def trip_emergency_break(client) -> bool:
    """
    Trip the authorized emergency break and latch ESTOP.

    Uses the canonical ``request_emergency_break()``.  ``trigger_emergency_break``
    is a zero-argument alias for the same method in sil_dashboard_client, so
    either name sends the identical 0xAA 0x55 0x01 frame and latches the same
    way; the canonical name is preferred because the alias exists only for
    backwards compatibility.
    """
    return bool(client.request_emergency_break())


def auto_refresh_due(client, auto_refresh: bool, refresh_rate: float) -> bool:
    """
    True when the render loop should sleep and re-run.

    Deliberately transmits nothing.  The 20 Hz control worker owns the command
    cadence; a second sender here would emit an extra command frame at whatever
    rate the operator's browser happened to poll.
    """
    return bool(auto_refresh) and bool(client.connected)


# --- Display targets ---------------------------------------------------------
# The DISPLAY TARGET is what a control panel shows; the DIFF BASELINE (above) is
# what it compares against to decide the operator moved something. They are
# separate records on purpose, and confusing them is how the panel came to read
# 0.0 while four thrusters were held forward.
#
# A preset button publishes a command and holds it, but it does not drag a
# slider, and Streamlit seeds a keyed widget once and then owns it. So the panel
# kept showing the pre-preset axes for as long as the command was held. Writing
# the display target the preset just commanded fixes that without touching the
# baseline: the veto still sees "the axes already show the command" and stays
# quiet, and the operator finally sees what the vehicle is doing.
PILOT_SLIDER_KEYS = ("slider_surge", "slider_sway", "slider_heave", "slider_yaw")


def THRUSTER_SLIDER_KEY(channel: int) -> str:
    """The session-state key of one thruster slider; shared by the tab and the presets."""
    return f"thruster_slider_tab2_{channel}"


def write_display_targets(state, keys, values) -> None:
    """
    Publish ``values`` as what the widgets named by ``keys`` should display.

    Assigning to a widget's session-state key before that widget is created is
    Streamlit's supported way to set it programmatically, and it is the only one:
    the same assignment after the widget has been instantiated in this run raises
    ``StreamlitWidgetAlreadyInstantiatedError``.  That is why each preset block in
    ``main()`` is rendered BEFORE the sliders it moves, and why ``main()``'s pilot
    column is filled before its slider column.  The two column blocks are
    independent containers, so the order they are written in does not change the
    layout.

    Read and write only: this is the display target, never the diff baseline.
    """
    for key, value in zip(keys, values):
        state[key] = value


def pilot_preset(client, surge: float, sway: float, heave: float, yaw: float, state=None) -> bool:
    """
    Operator flight preset: publish the axes, then show them.

    The command is the client's, and it is held at 20 Hz until the operator stops
    the vehicle or moves an axis.  The display target is written only when the
    client ACCEPTED the command: ``send_surface_pilot_command`` returns False when
    the E-stop is latched or the transport is down, and showing a target the board
    was never told is the same stale display pointing the other way.
    """
    if not client.send_surface_pilot_command(surge, sway, heave, yaw):
        return False
    write_display_targets(
        st.session_state if state is None else state,
        PILOT_SLIDER_KEYS,
        (surge, sway, heave, yaw),
    )
    return True


def thruster_preset(client, pwms, state=None) -> bool:
    """Operator thruster preset: publish the eight targets, then show them."""
    targets = [int(value) for value in pwms]
    if not client.send_pwms(targets):
        return False
    write_display_targets(
        st.session_state if state is None else state,
        [THRUSTER_SLIDER_KEY(channel) for channel in range(len(targets))],
        targets,
    )
    return True


# --- Per-tab diff baselines -------------------------------------------------
# Streamlit renders every tab on every run, and each control tab diffs its
# slider widgets against a baseline to decide "did the operator move something?".
#
# The baseline must be owned by the tab that published it.  A shared client field
# cannot do that job: ``send_surface_pilot_command()`` ends in ``send_pwms()``,
# which writes the shared ``client.pwms``, so the thruster tab's diff would read
# the pilot's allocation as a slider move and re-send the thruster tab's stale
# target -- with no operator action on that tab, at 20 Hz, vertical bank
# included.  Symmetrically, a thruster command must not make the pilot tab
# re-send.  One baseline per tab closes both directions.
#
# One baseline per *client* is not enough on its own: ``st.cache_resource`` hands
# every browser session the same client, so a second session inherits the first
# session's baseline while its own sliders are seeded from the client's current
# command.  Comparing those two values re-arms thrust on the new session's very
# first render.  :func:`publish_tab_baseline` therefore seeds a tab's first
# baseline from :func:`tab_seed_value` -- the same source its widgets seed from --
# and the predicates additionally treat "the sliders already show the command" as
# nothing to send. main() attaches the browser's own dictionary on each script
# run. The predicates are also callable outside the Streamlit runtime.
#
# Keyed weakly by client so a replaced client cannot leak baselines, and held in
# the UI rather than the client because these are dashboard-owned records of
# what the operator last dialled in, not protocol state.

_TAB_BASELINES = weakref.WeakKeyDictionary()

#: Stable identifiers for the two slider-diff baselines.
TAB_PILOT = "pilot"
TAB_THRUSTER = "thruster"


def tab_baseline(client, tab: str):
    """
    Return the last value *this tab* published, or None if it never has.
    """
    return _TAB_BASELINES.get(client, {}).get(tab)


def tab_seed_value(client, tab: str):
    """
    The value a tab's sliders are seeded from on a render with no widget state.

    Must stay identical to the ``value=`` / ``float(...)`` source of the matching
    ``st.slider`` in main(), because that equality is what makes a fresh session's
    first render a no-op.  Pilot sliders read ``client.pipeline_surface_cmd``;
    thruster sliders read ``client.pwms``.
    """
    if tab == TAB_PILOT:
        command = client.pipeline_surface_cmd
        return (command["surge"], command["sway"], command["heave"], command["yaw"])
    if tab == TAB_THRUSTER:
        return tuple(int(value) for value in client.pwms)
    raise ValueError(f"unknown control tab: {tab!r}")


def publish_tab_baseline(client, tab: str, values) -> None:
    """
    Record what a tab is now showing, so its next diff finds no change.

    Called once per tab per render, after the send decision: it records the
    transmitted value when a send happened and the unchanged widget value when it
    did not, which are the same thing in both cases.

    The FIRST publish for a client adopts :func:`tab_seed_value` instead of the
    widget value -- the same source the sliders were seeded from -- so a fresh
    session's baseline and its seeded slider values agree by construction.  Without
    that, a second session sharing the cached client would hold the *previous*
    session's widget values as its baseline while its own sliders were seeded from
    the client's current command, see a difference that no operator caused, and
    re-arm thrust on its first render.
    """
    stored = _TAB_BASELINES.get(client, {}).get(tab)
    _TAB_BASELINES.setdefault(client, {})[tab] = (
        tuple(values) if stored is not None else tab_seed_value(client, tab)
    )


def forget_tab_baselines(client) -> None:
    """Drop a client's per-tab baselines, e.g. when a session's controls reset."""
    _TAB_BASELINES.pop(client, None)


def pilot_axes_changed(client, surge: float, sway: float, heave: float, yaw: float) -> bool:
    """
    True when the 6-DOF sliders differ from the last axes *this tab* published
    *and* differ from the command the client is already holding.

    Both conditions are needed.  The first is the operator's intent, and reading
    only its own baseline is what keeps the two tabs from fighting.  The second
    covers a session whose baseline predates the current command: a fresh session's
    sliders are seeded from the client's command, so "the sliders already show the
    command" means there is nothing to send, however stale the baseline is.

    Read-only.  It never reads a field the thruster tab writes.
    """
    axes = (surge, sway, heave, yaw)
    baseline = tab_baseline(client, TAB_PILOT)
    if baseline is None:
        return False
    if axes == tuple(baseline):
        return False
    return axes != tab_seed_value(client, TAB_PILOT)


def thruster_targets_changed(client, pwms) -> bool:
    """
    True when the 8 per-channel sliders differ from the last targets *this tab*
    published *and* differ from the command the client is already holding.

    Deliberately does not treat "differs from ``client.pwms``" as the whole test:
    every sender writes that field, including the pilot tab, and
    ``request_stop()`` deliberately leaves it stale.  Comparing a fresh session's
    seeded sliders against a previous session's baseline -- or against a stale
    ``pwms`` -- is exactly the cross-session re-arm this replaces.
    """
    targets = tuple(pwms)
    baseline = tab_baseline(client, TAB_THRUSTER)
    if baseline is None:
        return False
    if targets == tuple(baseline):
        return False
    return targets != tab_seed_value(client, TAB_THRUSTER)



def control_state_presentation(client):
    """
    Return ``(label, color, help_text)`` for the client's current control state.

    The operator has to be able to tell at a glance whether the control path is
    transmitting, because ARMED and STOPPED are both safe but mean different
    things and neither is what RUNNING or ESTOP is.
    """
    return _CONTROL_STATE_PRESENTATION.get(
        client.control_state, _UNKNOWN_STATE_PRESENTATION
    )


def ensure_transport(client) -> bool:
    """
    Bring up the SIL engine and connect, unless an E-stop is latched.

    Gates on ``client.estop_latched`` and NOT on ``client.control_state``:
    ``disconnect()`` overwrites the state with ``DISCONNECTED`` while leaving the
    latch set, so a state check lets "Stop Engine" -- whose whole intent is to
    shut the engine *down* -- clear a tripped emergency break on the very next
    render by starting another engine.

    Clearing it therefore requires the explicit "Restart Engine" button, which
    calls :func:`restart_engine`.
    """
    if client.connected:
        return True
    if client.estop_latched or client.engine_stopped or client.feedback_error:
        return False
    return bool(client.start_server_process(automatic=True) and client.connect())


def thruster_command_preview(pwms):
    """Show a single operator target using the same encoding as the sender."""
    command = ThrusterCommand(pwm_us=pwms)
    payload = command.pack()
    positions = (
        ("Front-left horizontal", "Surge + Sway + Yaw"),
        ("Front-right horizontal", "Surge - Sway - Yaw"),
        ("Aft-left horizontal", "Surge - Sway + Yaw"),
        ("Aft-right horizontal", "Surge + Sway - Yaw"),
        ("Front-left vertical", "-Heave + Pitch - Roll"),
        ("Front-right vertical", "-Heave + Pitch + Roll"),
        ("Aft-left vertical", "-Heave - Pitch - Roll"),
        ("Aft-right vertical", "-Heave - Pitch + Roll"),
    )
    rows = [
        {
            "Thruster": f"T{index}",
            "Position": position,
            "Pilot mix": formula,
            "Target PWM": f"{command.pwm_us[index]} us",
            "Throttle": command.throttle[index],
            "LE Hex": payload[index * 2:index * 2 + 2].hex(" ").upper(),
        }
        for index, (position, formula) in enumerate(positions)
    ]
    return rows, payload.hex(" ").upper()


# Global client cache
@st.cache_resource
def get_sil_client() -> SilDashboardClient:
    return SilDashboardClient()


def _mark_valve_edit():
    st.session_state["_x19_valve_edit"] = True


def main():
    st.set_page_config(
        page_title="Purdue ROV - Embedded SIL Testing Station",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    client = get_sil_client()
    # Streamlit re-executes this module on every widget event. Keep each
    # browser's slider history across those runs, separate from the cached client.
    if st.session_state.get("_x19_client") != id(client):
        if "_x19_client" in st.session_state:
            write_display_targets(st.session_state, PILOT_SLIDER_KEYS, tab_seed_value(client, TAB_PILOT))
            targets = tab_seed_value(client, TAB_THRUSTER)
            keys = [THRUSTER_SLIDER_KEY(i) for i in range(len(targets))]
            write_display_targets(st.session_state, keys, targets)
        st.session_state["_x19_client"] = id(client)
        st.session_state["_x19_baselines"] = {}
        st.session_state.pop("_x19_valve_target", None)
    _TAB_BASELINES[client] = st.session_state["_x19_baselines"]

    # --- SIDEBAR: Master Controls & System State ---
    with st.sidebar:
        st.title("ROV Embedded SIL Master Hub")
        st.markdown("**Subsea Node Firmware Simulation**")

        st.subheader("SIL Server State")
        # A latched E-stop deliberately blocks the automatic reconnect.
        if not ensure_transport(client):
            if client.estop_latched:
                st.error(
                    "Emergency break latched on the dashboard. Automatic reconnect "
                    "is disabled so neither a transport hiccup nor Stop Engine can "
                    "clear the latch. Click **Restart Engine** to start a new SIL "
                    "engine and re-arm the control path."
                )
            elif client.engine_stopped:
                st.info("SIL engine stopped. Choose **Restart Engine** to run a fresh simulation.")
            elif client.feedback_error:
                st.error(
                    f"{client.feedback_error} The dashboard stopped sending commands. "
                    "Output state is unknown. Choose **Restart Engine** to start a fresh simulation."
                )
            else:
                st.error(
                    "No fresh SIL output on 127.0.0.1:8765. Check the simulator build "
                    "and whether another process owns this port before restarting."
                )

        col_srv1, col_srv2 = st.columns(2)
        with col_srv1:
            if st.button("Restart Engine", width="stretch"):
                if restart_engine(client):
                    st.rerun()
                else:
                    # No rerun: a Streamlit error does not survive one, and the
                    # operator needs to read why the engine did not come back.
                    st.error(
                        "Restart Engine failed: the SIL engine did not start, or "
                        "did not accept a connection on 127.0.0.1:8765. Check that "
                        "sil_bridge_server is built and runnable, then try again."
                    )
        with col_srv2:
            if st.button("Stop Engine", width="stretch"):
                stop_engine(client)
                st.rerun()

        status_color = "green" if client.connected else "red"
        st.markdown(f"**Connection Status:** :{status_color}[{'ONLINE (127.0.0.1:8765)' if client.connected else 'OFFLINE'}]")

        # Deadman readout. The two safe idle states (ARMED, STOPPED) are shown
        # differently from each other and from the two states in which the
        # vehicle can move (RUNNING, ESTOP), so the operator never has to guess
        # whether the control path is live.
        state_label, state_color, state_help = control_state_presentation(client)
        st.metric("Control State", client.control_state.value)
        st.markdown(f"**Control State:** :{state_color}[{state_label}]")
        st.caption(state_help)

        st.metric("SIL Virtual Time", f"{client.sim_time_ms / 1000.0:.2f} s")
        frame_cols = st.columns(2)
        frame_cols[0].metric("Received Frames", client.frame_count)
        frame_cols[1].metric("Buffered Records", len(client.packet_log))
        st.caption(f"Mock output snapshot: {stream_age_label(client, CAN_ID_SIL_OUTPUT_STATUS)}")
        st.caption(
            "Stream age — "
            f"NAV {stream_age_label(client, CAN_ID_NAV_TELEMETRY)} · "
            f"ENV {stream_age_label(client, CAN_ID_ENV_TELEMETRY)} · "
            f"PWR {stream_age_label(client, CAN_ID_POWER_TELEMETRY)}"
        )

        st.divider()
        st.subheader("Live Telemetry Streaming")
        auto_refresh = st.toggle("Auto-Refresh Telemetry", value=True, help="Periodically re-renders live gauges.")
        refresh_rate = 0.5
        if auto_refresh:
            refresh_rate = st.select_slider("Refresh Interval", options=[0.2, 0.5, 1.0, 2.0], value=0.5, format_func=lambda x: f"{x}s")

        st.divider()
        st.subheader("Fault & Safety Injection")
        if st.button("TRIP EMERGENCY BREAK (0x001)", type="primary", width="stretch", disabled=not client.connected):
            if not trip_emergency_break(client):
                st.error("The dashboard could not confirm delivery of the stop sequence. Check the SIL output state.")

        output_current = output_status_is_current(client)
        if output_current and client.emergency_break_tripped:
            st.error("SIL board readback: emergency brake latched")
            st.caption("Restart the SIL engine to clear its latch. This display cannot reset target hardware.")
        elif client.emergency_break_requested:
            st.warning("Emergency break requested. Waiting for a fresh snapshot to confirm the simulated latch.")

        st.divider()
        st.markdown("### Subsea Nodes")
        st.markdown("- **Node 1**: Pi Shield (STM32C5)")
        st.markdown("- **Node 2**: Control Board (STM32C5 + FPU)")
        st.markdown("- **Node 3**: Power Slab (STM32C5)")
        st.markdown("- **Node 4**: USB Camera Hub (PCIe)")

    # --- MAIN DASHBOARD INTERFACE ---
    st.title("Purdue ROV — Embedded SIL Testing Station")
    st.caption("Native C application logic with mocked peripherals. Readbacks are simulated outputs, not hardware measurements.")

    tab1, tab2, tab3, tab4, tab5, tab6, tab7 = st.tabs([
        "Surface Pilot & Pipeline Tracer",
        "Direct Thrusters & Solenoids",
        "Navigation & Attitude (100 Hz)",
        "Environmental & Leak (1 Hz)",
        "Power Slab Telemetry (1 Hz)",
        "Raw CAN Bus Monitor & Packet Inspector",
        "Live C Firmware Console & Code Verification"
    ])

    # =========================================================================
    # TAB 1: SURFACE PILOT STATION & END-TO-END PIPELINE TRACER
    # =========================================================================
    with tab1:
        st.subheader("SIL Pilot Controls & Native C Pipeline")
        st.markdown(
            "Inspect the dashboard's local command adapter, simulated CAN traffic, native node application responses, "
            "and mock BSP output readback. Core and Surface processes are covered by the separate bridge test."
        )

        with st.expander("System Architecture Overview (Click to expand)", expanded=False):
            st.markdown(
                """
```
DOWNLINK (dashboard controls to native application):
  [Dashboard axes] -> [Local PWM mapper] -> [simulated CAN 0x100] -> [Native Node 2 app]
                                                              -> [Mock BSP output snapshot]

UPLINK (mock sensors to dashboard views):
  [Mock IMU/depth] -> [Native Node 2] -> simulated CAN 0x200 -> [Dashboard]
  [Mock environment] -> [Native Node 1] -> simulated CAN 0x210 -> [Dashboard]
  [Mock power] -> [Native Node 3] -> simulated CAN 0x300 -> [Dashboard]
```
                """
            )

        st.markdown("### 1. Topside Pilot Flight Deck")
        col_ctrl1, col_ctrl2 = st.columns([1, 1])

        # The preset column is written FIRST, before the sliders it moves.
        # st.columns() hands back independent containers, so this does not change
        # the layout - axes on the left, presets on the right.  The ORDER is what
        # is load bearing: a preset writes the display target into st.session_state,
        # and Streamlit refuses that assignment for a widget already instantiated
        # in the same run, so reversing these two blocks raises instead of taking
        # effect.  TestPresetDisplayTarget pins the order.
        with col_ctrl2:
            st.markdown("**Flight Presets**")

            preset_cols = st.columns(3)
            with preset_cols[0]:
                if st.button("All Stop (Hover)", width="stretch"):
                    all_stop(client)
                    st.rerun()
            with preset_cols[1]:
                if st.button("Forward (+0.5 Surge)", width="stretch"):
                    pilot_preset(client, 0.5, 0.0, 0.0, 0.0)
                    st.rerun()
            with preset_cols[2]:
                if st.button("Reverse (-0.5 Surge)", width="stretch"):
                    pilot_preset(client, -0.5, 0.0, 0.0, 0.0)
                    st.rerun()

            preset_cols2 = st.columns(3)
            with preset_cols2[0]:
                if st.button("Strafe Right (+0.5 Sway)", width="stretch"):
                    pilot_preset(client, 0.0, 0.5, 0.0, 0.0)
                    st.rerun()
            with preset_cols2[1]:
                if st.button("Dive (+0.5 Heave)", width="stretch"):
                    pilot_preset(client, 0.0, 0.0, 0.5, 0.0)
                    st.rerun()
            with preset_cols2[2]:
                if st.button("Yaw Right (+0.5 Yaw)", width="stretch"):
                    pilot_preset(client, 0.0, 0.0, 0.0, 0.5)
                    st.rerun()

        with col_ctrl1:
            st.markdown("**6-DOF Flight Axes** (Drag to pilot vehicle)")
            surge = st.slider("Surge (Forward / Reverse)", -1.0, 1.0, float(client.pipeline_surface_cmd["surge"]), 0.05, key=PILOT_SLIDER_KEYS[0])
            sway = st.slider("Sway (Strafe Right / Left)", -1.0, 1.0, float(client.pipeline_surface_cmd["sway"]), 0.05, key=PILOT_SLIDER_KEYS[1])
            heave = st.slider("Heave (Dive / Ascend)", -1.0, 1.0, float(client.pipeline_surface_cmd["heave"]), 0.05, key=PILOT_SLIDER_KEYS[2])
            yaw = st.slider("Yaw (Turn Right / Left)", -1.0, 1.0, float(client.pipeline_surface_cmd["yaw"]), 0.05, key=PILOT_SLIDER_KEYS[3])

        # Diff against the pilot tab's OWN baseline, then record what the tab is
        # showing.  The thruster tab's sliders keep their own baseline, so a command
        # published by either tab cannot be read as a slider move on the other.
        # Deliberately outside both column blocks: it needs the slider values, which
        # is the other half of why the preset column above is written first.
        pilot_axes = (surge, sway, heave, yaw)
        if pilot_axes_changed(client, *pilot_axes):
            client.send_surface_pilot_command(*pilot_axes)
        publish_tab_baseline(client, TAB_PILOT, pilot_axes)

        st.divider()
        st.markdown("### 2. Live End-to-End Message Flow Inspector")

        # ---------------------------------------------------------------------
        # PART A: DOWNLINK COMMAND PATH
        # ---------------------------------------------------------------------
        st.markdown("#### Part A: Downlink Command Path (Dashboard -> Native Node 2)")
        st.caption("The local dashboard adapter creates the CAN command; this view does not drive physical motors.")

        col_stg1, col_stg2, col_stg3 = st.columns(3)

        # STAGE 1
        with col_stg1:
            st.markdown("##### [Stage 1] Dashboard axes -> SIL adapter")
            st.caption("Dashboard axis controls (local SIL adapter; bypasses the Core process)")
            st.info(
                "**Purpose of Stage 1 (`JoystickCommand`):**\n"
                "The dashboard serializes pilot axes using the shared Protobuf schema for inspection, then its local "
                "SIL adapter converts those axes to simulated CAN commands. The Core ZMQ process is not in this path."
            )

            ts_us = client.pipeline_surface_cmd.get("timestamp_us", 0)
            st.dataframe(
                [
                    {"Field": "forward (Surge)", "Value": f"{client.pipeline_surface_cmd['surge']:+.2f}", "Description": "Forward/Reverse throttle (-1 to +1)"},
                    {"Field": "strafe (Sway)", "Value": f"{client.pipeline_surface_cmd['sway']:+.2f}", "Description": "Lateral strafe Right/Left"},
                    {"Field": "vertical (Heave)", "Value": f"{client.pipeline_surface_cmd['heave']:+.2f}", "Description": "Vertical Dive/Ascend"},
                    {"Field": "yaw", "Value": f"{client.pipeline_surface_cmd['yaw']:+.2f}", "Description": "Heading rotation Right/Left"},
                    {"Field": "timestamp_us", "Value": f"{ts_us}", "Description": "Microsecond timestamp for latency tracking"},
                ],
                width="stretch",
                hide_index=True
            )
            st.markdown("**Protobuf Wire Serialization (Hex):**")
            st.code(client.pipeline_surface_cmd.get("raw_hex") or "No serialized sample", language="text")

        # STAGE 2
        with col_stg2:
            st.markdown("##### [Stage 2] SIL mapper -> simulated CAN")
            st.caption("CAN FD Arbitration ID `0x100` (`THRUSTER_CMD`, 16 payload bytes)")
            st.info(
                "**SIL adapter:** this dashboard maps pilot axes to PWM targets and injects CAN ID 0x100 into the "
                "Embedded simulator. It does not run the X19-Core application or a physical Pi."
            )

            pwms = client.pwms
            matrix_table, payload = thruster_command_preview(pwms)
            st.dataframe(matrix_table, width="stretch", hide_index=True)
            st.markdown("**Last operator target for 0x100 (8 signed 16-bit throttles, little-endian)**")
            st.code(payload, language="text")
            st.caption("The target stays visible after a stop. Check the output snapshot for the simulated response.")

        # STAGE 3
        with col_stg3:
            st.markdown("##### [Stage 3] Native Node 2 C application")
            st.caption("Control Board Node 2 (`Src/app.c`) Native C Execution")
            st.info(
                "**Native Control Board application:** receives CAN ID 0x100, applies application-level checks, and "
                "updates mocked PWM state. The host SIL does not emulate STM32 timers, BDTR hardware, or rail behavior."
            )

            e_status = pwm_readback = "Unavailable"
            if output_current:
                e_status = "SIL brake latch observed" if client.emergency_break_tripped else "No brake latch observed"
                pwm_readback = f"T0={client.actual_pwms[0]} us, T1={client.actual_pwms[1]} us"
            st.dataframe(
                [
                    {"Parameter": "Safety State", "Status": e_status, "Detail": "Emergency Break / Leak Interlock"},
                    {"Parameter": "PWM target", "Status": f"T0={pwms[0]} us, T1={pwms[1]} us", "Detail": "Dashboard-generated command"},
                    {"Parameter": "Mock PWM readback", "Status": pwm_readback, "Detail": "Latest SIL output snapshot"},
                    {"Parameter": "Output snapshot", "Status": stream_age_label(client, CAN_ID_SIL_OUTPUT_STATUS), "Detail": f"Virtual time {client.sim_time_ms} ms"},
                    {"Parameter": "Build type", "Status": "Native host SIL", "Detail": "No STM32 HAL or physical I/O"},
                ],
                width="stretch",
                hide_index=True
            )
            st.caption("Native SIL module `nodes/node2_control_board/Core/Src/app.c`")

        st.divider()

        # ---------------------------------------------------------------------
        # PART B: UPLINK TELEMETRY PATH
        # ---------------------------------------------------------------------
        st.markdown("#### Part B: Uplink Telemetry Path (Mock Sensors -> SIL Views)")
        st.caption("Values come from injected mock sensors and native C telemetry; they are not hardware measurements.")

        col_stg4, col_stg5 = st.columns(2)

        # STAGE 4
        with col_stg4:
            st.markdown("##### [Stage 4] Native nodes -> simulated CAN telemetry")
            st.caption("CAN Arbitration IDs `0x200` (Nav @ 100 Hz), `0x210` (Env @ 1 Hz), `0x300` (Power @ 1 Hz)")
            st.info(
                "The SIL bridge forwards each navigation frame. It sends the first enclosure and power "
                "samples immediately, then forwards each stream at most once per simulated second. "
                "Leak flags bypass the enclosure rate limit."
            )

            nav = client.nav_data if stream_is_current(client, CAN_ID_NAV_TELEMETRY) else None
            imu_ready = nav is not None and nav.imu_available
            env = client.env_data
            env_ready = environment_available(client, env)
            last_power = client.power_data
            pwr = last_power if stream_is_current(client, CAN_ID_POWER_TELEMETRY) else None

            sensor_rows = [
                {"Node & Board": "Node 2: Control Board", "CAN ID": "0x200 (Nav)", "Sensor": "MS5837 Depth", "Live Value": nav.depth_label if nav else "Unavailable"},
                {"Node & Board": "Node 2: Control Board", "CAN ID": "0x200 (Nav)", "Sensor": "IMU Gyro Z", "Live Value": f"{nav.gyro_z_rad_s:.3f} rad/s" if imu_ready else "Unavailable"},
                {"Node & Board": "Node 2: Control Board", "CAN ID": "0x200 (Nav)", "Sensor": "IMU Quaternion", "Live Value": f"({nav.q_w:.2f}, {nav.q_x:.2f}, {nav.q_y:.2f}, {nav.q_z:.2f})" if imu_ready else "Unavailable"},
                {"Node & Board": "Node 1: Pi Shield", "CAN ID": "0x210 (Env)", "Sensor": "BME280 Pressure", "Live Value": f"{env.pressure_hpa:.1f} hPa" if env_ready else "Unavailable"},
                {"Node & Board": "Node 1: Pi Shield", "CAN ID": "0x210 (Env)", "Sensor": "Leak Probes", "Live Value": env.enclosure_status if env and (env_ready or env.leak_flags) else "Unavailable"},
                {"Node & Board": "Node 3: Power Slab", "CAN ID": "0x300 (Pwr)", "Sensor": "Tether Rail", "Live Value": f"{pwr.tether_voltage_mv/1000:.1f} V @ {pwr.tether_current_ma/1000:.1f} A" if pwr and not pwr.faulted else "Unavailable"},
            ]
            st.dataframe(sensor_rows, width="stretch", hide_index=True)

        # STAGE 5
        with col_stg5:
            st.markdown("##### [Stage 5] Surface Protobuf translation preview")
            st.caption("Core/Surface integration contract: ZeroMQ topic `telemetry` on port 5555 (not exercised by this direct-CAN dashboard path).")
            st.info(
                "**What is this supposed to show me?**\n"
                "The Core/Surface repositories define a `SensorData` Protobuf over the `telemetry` topic. This dashboard "
                "shows the SIL-side translation preview; its direct CAN connection does not route packets through the Core "
                "or Surface processes. The separate bridge integration test exercises that cross-repository path."
            )

            p_srf = client.pipeline_core_to_surface
            gyro_ready = imu_ready and all(p_srf.get(f"gyro_{axis}") is not None for axis in "xyz")
            if nav is None or not p_srf.get("timestamp_us"):
                st.info("Waiting for a current navigation sample to preview.")
            else:
                st.dataframe(
                    [
                        {"Field": "depth", "Decoded Value": f"{p_srf['depth']:.2f} meters" if p_srf['depth'] is not None else "Unavailable", "Role on Pilot Heads-Up Display (HUD)": "Vertical depth tape & auto-depth PID target"},
                        {"Field": "temperature", "Decoded Value": f"{p_srf['temp']:.1f} °C" if p_srf["temp"] is not None and env_ready else "Unavailable", "Role on Pilot Heads-Up Display (HUD)": "Hull overheating alarm indicator"},
                        {"Field": "angular_velocity", "Decoded Value": f"X:{p_srf['gyro_x']:.2f}, Y:{p_srf['gyro_y']:.2f}, Z:{p_srf['gyro_z']:.2f} rad/s" if gyro_ready else "Unavailable", "Role on Pilot Heads-Up Display (HUD)": "Rate-of-turn indicator & gyro stabilization"},
                        {"Field": "acceleration", "Decoded Value": f"X:{p_srf['accel_x']:.2f}, Y:{p_srf['accel_y']:.2f}, Z:{p_srf['accel_z']:.2f} m/s²", "Role on Pilot Heads-Up Display (HUD)": "Fixed simulated gravity vector"},
                        {"Field": "timestamp_us", "Decoded Value": f"{p_srf['timestamp_us']}", "Role on Pilot Heads-Up Display (HUD)": "Navigation sample time, or host receive time for legacy frames"},
                    ],
                    width="stretch",
                    hide_index=True
                )
                st.markdown("**Protobuf Wire Serialization (Hex):**")
                raw_hex = p_srf.get("raw_hex") if nav.depth_available and gyro_ready and env_ready else None
                st.code(raw_hex or "No serialized sample", language="text")

    # =========================================================================
    # TAB 2: DIRECT THRUSTERS & SOLENOIDS
    # =========================================================================
    with tab2:
        st.subheader("8-Channel Thruster ESC Command & PWM Monitor")
        st.caption("Sliders map PWM targets to signed throttle over simulated CAN. Readback comes from the mock BSP.")
        st.markdown("#### Native Control Board output readback")
        st.caption(f"{stream_age_label(client, CAN_ID_SIL_OUTPUT_STATUS)} · virtual time {client.sim_time_ms} ms")
        output_cols = st.columns(8)
        output_current = output_status_is_current(client)
        for channel, column in enumerate(output_cols):
            column.metric(
                f"T{channel} actual",
                f"{client.actual_pwms[channel]} µs" if output_current else "Unavailable",
                delta=f"{client.actual_pwms[channel] - client.pwms[channel]:+d} µs vs target" if output_current else None,
            )

        col_all1, col_all2, col_all3 = st.columns([1, 1, 2])
        with col_all1:
            if st.button("All Stop (1500 us)", width="stretch", key="btn_all_stop_tab2"):
                all_stop(client)
                st.rerun()
        with col_all2:
            if st.button("All Forward (1650 us)", width="stretch", key="btn_all_fwd_tab2"):
                thruster_preset(client, [1650] * 8)
                st.rerun()
        with col_all3:
            global_slider = st.slider("Master Sync Throttle", 1000, 2000, 1500, step=10, key="sync_throttle_tab2")
            if st.button("Apply Sync Throttle", key="btn_apply_sync_tab2"):
                thruster_preset(client, [global_slider] * 8)
                st.rerun()

        pwm_cols = st.columns(4)
        new_pwms = list(client.pwms)
        thruster_names = [
            "T0: Front-Left Horiz", "T1: Front-Right Horiz",
            "T2: Aft-Left Horiz",   "T3: Aft-Right Horiz",
            "T4: Front-Left Vert",  "T5: Front-Right Vert",
            "T6: Aft-Left Vert",    "T7: Aft-Right Vert"
        ]

        for i in range(8):
            col = pwm_cols[i % 4]
            with col:
                val = st.slider(
                    f"{thruster_names[i]}",
                    min_value=1000,
                    max_value=2000,
                    value=int(client.pwms[i]),
                    step=5,
                    key=THRUSTER_SLIDER_KEY(i),
                )
                new_pwms[i] = val
                delta = val - 1500
                st.progress((val - 1000) / 1000.0)
                st.caption(f"Effort: {delta:+d} us ({'Forward' if delta > 0 else 'Reverse' if delta < 0 else 'Neutral'})")

        if thruster_targets_changed(client, new_pwms):
            client.send_pwms(new_pwms)
        publish_tab_baseline(client, TAB_THRUSTER, new_pwms)

        st.divider()
        st.subheader("10-Channel Pneumatic Solenoid Drivers (AO3400A)")
        st.caption(
            "CAN 0x110 controls five valve pairs. A selected coil stays on until the command "
            "changes, the thrust heartbeat expires, or a safety stop clears the outputs."
        )

        sol_cols = st.columns(SOLENOID_VALVES)
        # An external release or reconnect wins over stale widget state.
        # Never infer an operator edit from a difference with the shared client.
        target = client.solenoid_mask
        edited = st.session_state.pop("_x19_valve_edit", False)
        resync = st.session_state.get("_x19_valve_target") != target
        new_mask = 0
        for valve in range(SOLENOID_VALVES):
            with sol_cols[valve]:
                st.markdown(f"**Valve {valve + 1}**")
                for channel, key in ((valve * 2, "ext"), (valve * 2 + 1, "ret")):
                    widget = f"sol_{key}_{valve}"
                    active = bool(target & (1 << channel))
                    if resync and widget in st.session_state:
                        st.session_state[widget] = active
                    selected = st.toggle(
                        solenoid_channel_label(channel),
                        value=active,
                        key=widget,
                        on_change=_mark_valve_edit,
                    )
                    if selected:
                        new_mask |= 1 << channel

        if edited and not resync and new_mask != target and target == client.solenoid_mask:
            # Keep the last valid target until the operator resolves a conflict.
            if client.send_solenoids(new_mask):
                target = new_mask
        st.session_state["_x19_valve_target"] = target
        readback = f"0x{client.actual_solenoid_mask:03X}" if output_status_is_current(client) else "unavailable"
        st.caption(
            f"Command target 0x{client.solenoid_mask:03X} · mock readback {readback} · "
            f"{stream_age_label(client, CAN_ID_SIL_OUTPUT_STATUS)}"
        )
        refusal = getattr(client, "last_solenoid_refusal", None)
        if refusal:
            st.warning(f"CAN 0x110 not sent — {refusal}")

    # =========================================================================
    # TAB 3: NAVIGATION & ATTITUDE (100 Hz)
    # =========================================================================
    with tab3:
        st.subheader("100 Hz Navigation Telemetry Stream (CAN ID 0x200)")
        st.caption(f"Stream freshness: {stream_age_label(client, CAN_ID_NAV_TELEMETRY)}")
        if nav:
            col_nav1, col_nav2, col_nav3, col_nav4 = st.columns(4)
            col_nav1.metric("Depth (Hydrostatic)", nav.depth_label)
            if not imu_ready:
                col_nav3.metric("IMU Status", f"Unavailable (state {nav.imu_status})")
                st.info("Waiting for a valid IMU orientation and angular velocity.")
            else:
                col_nav2.metric("Angular Rate (Yaw)", f"{nav.gyro_z_rad_s:.3f} rad/s")
                col_nav3.metric("IMU Status", f"State {nav.imu_status} (High Precision)" if nav.imu_status == 3 else f"State {nav.imu_status}")
                col_nav4.metric("Attitude Norm", f"{(nav.q_w**2 + nav.q_x**2 + nav.q_y**2 + nav.q_z**2)**0.5:.3f}")

                st.markdown("#### Orientation Quaternions & Gyro Rates")
                q_cols = st.columns(4)
                q_cols[0].metric("Q_w", f"{nav.q_w:.4f}")
                q_cols[1].metric("Q_x", f"{nav.q_x:.4f}")
                q_cols[2].metric("Q_y", f"{nav.q_y:.4f}")
                q_cols[3].metric("Q_z", f"{nav.q_z:.4f}")

                gyro_cols = st.columns(3)
                gyro_cols[0].metric("Gyro X (Roll Rate)", f"{nav.gyro_x_rad_s:.4f} rad/s")
                gyro_cols[1].metric("Gyro Y (Pitch Rate)", f"{nav.gyro_y_rad_s:.4f} rad/s")
                gyro_cols[2].metric("Gyro Z (Yaw Rate)", f"{nav.gyro_z_rad_s:.4f} rad/s")

            if len(client.history_depth) > 1:
                st.line_chart(client.history_depth)
        else:
            st.info("Waiting for current navigation data from Node 2.")

    # =========================================================================
    # TAB 4: ENVIRONMENTAL & LEAK (1 Hz)
    # =========================================================================
    with tab4:
        st.subheader("1 Hz Enclosure Environmental & Leak Telemetry (CAN ID 0x210)")
        st.caption(f"Stream freshness: {stream_age_label(client, CAN_ID_ENV_TELEMETRY)}")
        env = client.env_data
        if env:
            if env.leak_flags:
                st.error(f"LEAK DETECTED ON NODE 1 (Flags: 0x{env.leak_flags:02X})")
            if environment_available(client, env):
                col_env1, col_env2, col_env3 = st.columns(3)
                col_env1.metric("Internal Pressure (BME280)", f"{env.pressure_hpa:.1f} hPa")
                col_env2.metric("Relative Humidity", f"{env.humidity_pct:.1f} %")
                col_env3.metric("Enclosure Temperature", f"{env.temperature_c:.1f} °C")
                st.caption(f"Pre-dive vacuum test · {env.vacuum_label}")
                if not env.leak_flags:
                    if env.enclosure_status == "OK":
                        st.success("No ingress reported in the latest sample.")
                    else:
                        st.warning(env.enclosure_status)
            else:
                st.warning("BME280 unavailable or stale. Enclosure conditions are unknown.")
        else:
            st.info("Waiting for Environmental Telemetry from Pi Shield (Node 1)...")

    # =========================================================================
    # TAB 5: POWER SLAB TELEMETRY (1 Hz)
    # =========================================================================
    with tab5:
        st.subheader("1 Hz Power Distribution & PMBus Telemetry (CAN ID 0x300)")
        st.caption(f"Stream freshness: {stream_age_label(client, CAN_ID_POWER_TELEMETRY)}")
        if last_power and last_power.faulted:
            st.error(f"Node 3 fault in the latest power sample (flags 0x{last_power.status_flags:04X}). "
                     "Zeroes may indicate missing readings.")
        if pwr:
            def reading(value, unit, scale=1000, places=2):
                if pwr.faulted and value == 0:
                    return "Unknown"
                return f"{value / scale:.{places}f} {unit}"

            col_pwr1, col_pwr2, col_pwr3, col_pwr4, col_pwr5, col_pwr6 = st.columns(6)
            col_pwr1.metric("48V Tether Voltage", reading(pwr.tether_voltage_mv, "V"))
            col_pwr2.metric("48V Tether Current", reading(pwr.tether_current_ma, "A"))
            col_pwr3.metric("5.2V Logic Rail", reading(pwr.v5_voltage_mv, "V"))
            col_pwr4.metric("5.2V Load", reading(pwr.v5_current_ma, "A"))
            col_pwr5.metric("Max slab temp", reading(pwr.pcb_temp_c_tenths, "°C", scale=10, places=1))
            col_pwr6.metric("Power Status Flags", f"0x{pwr.status_flags:04X}")
            st.caption("Max slab temp is the highest valid PCB or converter reading in this sample.")

            st.markdown("#### Four simulated 12 V converter channels")
            st.caption("Power estimates use a nominal 12 V and the reported current.")
            brick_cols = st.columns(4)
            for b, milliamps in enumerate(pwr.v12_current_ma):
                label = f"Brick {b+1} (ESCs {b*2},{b*2+1})"
                if pwr.faulted and milliamps == 0:
                    brick_cols[b].metric(label, "Unknown")
                    continue
                curr = milliamps / 1000.0
                brick_cols[b].metric(label, f"{curr:.2f} A", f"{curr * 12.0:.1f} W")
                brick_cols[b].progress(min(1.0, curr / 25.0))
        else:
            st.info("Waiting for current power data from Node 3.")

    # =========================================================================
    # TAB 6: RAW CAN BUS MONITOR & PACKET INSPECTOR
    # =========================================================================
    with tab6:
        st.subheader("Raw CAN Bus Monitor & Packet Inspector")
        st.caption("Real-time inspection of all CAN arbitration IDs, payload lengths, hex data, and decoded data flowing across the virtual bus.")

        col_can_filter1, col_can_filter2, col_can_filter3 = st.columns([2, 1, 1])
        with col_can_filter1:
            filter_id = st.selectbox(
                "Filter by CAN ID",
                options=["ALL", "0x001 (EMERGENCY_BREAK)", "0x100 (THRUSTER_CMD)", "0x110 (SOLENOID_CMD)", "0x200 (NAV_TELEMETRY)", "0x210 (ENV_TELEMETRY)", "0x300 (POWER_TELEMETRY)"],
                index=0
            )
        with col_can_filter2:
            st.metric("Total Buffered Frames", len(client.packet_log))
        with col_can_filter3:
            if st.button("Clear Buffer", width="stretch"):
                client.packet_log.clear()
                st.rerun()

        packets = list(client.packet_log)
        if filter_id != "ALL":
            target_id_str = filter_id.split()[0]
            target_id = int(target_id_str, 16)
            packets = [p for p in packets if p.can_id == target_id]

        if packets:
            table_data = []
            for p in reversed(packets[-50:]):
                table_data.append({
                    "Time": p.timestamp,
                    "Direction": p.direction,
                    "ID": f"0x{p.can_id:03X}",
                    "Name": p.name,
                    "Bytes": p.dlc,
                    "Hex Payload": p.hex_data,
                    "Decoded Summary": p.decoded_summary,
                })
            st.dataframe(table_data, width="stretch", height=400)
        else:
            st.info("No packets in buffer matching the selected filter.")

    # =========================================================================
    # TAB 7: LIVE C FIRMWARE CONSOLE & CODE VERIFICATION
    # =========================================================================
    with tab7:
        st.subheader("Firmware console")
        st.markdown(
            "The host bridge runs the three node applications with simulated board I/O, CAN and sensors. "
            "Messages here come from the local `sil_bridge_server` process."
        )
        c_lines = list(client.c_stdout_log)
        if c_lines:
            st.text_area("C engine output", value="\n".join(c_lines[-40:]), height=300, disabled=True)
        else:
            st.info("No C output yet. Check the engine status in the sidebar.")

        st.divider()
        st.markdown("#### Check a firmware change")
        st.markdown(
            """
            Node 2 processes signed throttle commands in `nodes/node2_control_board/Core/Src/app.c`.
            The ramp uses `shared/src/rov_throttle_ramp.c`. The CAN transport runs through
            `tests/mocks/mock_can.c`.

            1. Run `python rov.py test -R 'throttle_ramp|node2_control_board' --compact` from the repository root.
            2. If the dashboard uses a different build directory, rebuild the `sil_bridge_server` target there.
            3. **Restart Engine** starts a new simulation and clears the simulated E-stop latch.
               Check the console for the server startup message and inspect the simulated output.
            """
        )

    # Controlled auto-refresh loop. This sends nothing: the 20 Hz control worker
    # owns the command cadence, and a second sender here would emit an extra
    # command frame at whatever rate the operator's browser happened to poll.
    if auto_refresh_due(client, auto_refresh, refresh_rate):
        time.sleep(refresh_rate)
        st.rerun()

if __name__ == "__main__":
    main()
