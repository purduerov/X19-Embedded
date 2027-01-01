"""Offline checks for the CAN profiles and signed throttle CLI."""
import io
import struct
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from tools import can_stimulus
from tools.can_stimulus_pkg.backends import PythonCanBackend
from tools.rov_can import cli, pacing, transport


class TestTransportSelection(unittest.TestCase):
    @staticmethod
    def message(**fields):
        values = dict(arbitration_id=1, data=b"\xaa\x55", is_extended_id=False,
                      is_error_frame=False, is_remote_frame=False, timestamp=0.0)
        return SimpleNamespace(**{**values, **fields})

    def test_receive_rejects_flagged_traffic_and_still_returns_the_next_standard_frame(self):
        socketcan = transport.SocketCanTransport.__new__(transport.SocketCanTransport)
        stimulus = PythonCanBackend()
        for backend, read in ((socketcan, socketcan.receive_message), (stimulus, stimulus.recv_frame)):
            backend._bus = Mock()
            backend._bus.recv.side_effect = [
                self.message(is_error_frame=True), self.message(is_remote_frame=True),
                self.message(is_extended_id=True), self.message(arbitration_id=0x800),
                self.message(arbitration_id=0x7FF, data=b"valid"),
            ]
            with self.subTest(backend=backend):
                self.assertEqual(read(1.0), (0x7FF, b"valid"))

    def test_filtered_frames_do_not_restart_the_timeout_or_count_as_traffic(self):
        socketcan = transport.SocketCanTransport.__new__(transport.SocketCanTransport)
        socketcan._bus = Mock()
        socketcan._bus.recv.return_value = self.message(is_error_frame=True)
        with patch.object(transport.time, "monotonic", side_effect=[0.0, 0.75, 1.25]):
            self.assertIsNone(socketcan.receive_message(1.0))
        self.assertEqual(socketcan._bus.recv.call_args_list, [call(timeout=1.0), call(timeout=0.25)])

    def test_sniff_shows_error_diagnostics_without_counting_a_vehicle_frame(self):
        socketcan = transport.SocketCanTransport.__new__(transport.SocketCanTransport)
        socketcan._bus = Mock()
        socketcan._bus.recv.side_effect = [self.message(is_error_frame=True), KeyboardInterrupt()]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.cmd_sniff(socketcan, 1.0), 1)
        self.assertIn("error frame", out.getvalue().lower())
        self.assertNotIn("EMERGENCY", out.getvalue())
        self.assertIn("0 frame(s)", out.getvalue())

    def test_bad_sil_address_never_selects_the_physical_bus(self):
        parser = cli.build_parser()
        for address in ("", " ", "host:", "host:x", "host:0", "host:65536", "tcp://localhost:8765", "host:1:2"):
            with (
                self.subTest(address=address),
                patch.object(transport, "SocketCanTransport") as physical,
                patch.object(transport, "SilTcpTransport") as simulated,
                redirect_stderr(io.StringIO()) as error,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(cli.run(parser.parse_args(["--sil", address, "pwm", "100", "-t", "0"])), 2)
                self.assertIn("--sil", error.getvalue())
                physical.assert_not_called()
                simulated.assert_not_called()

    def test_transport_selection_is_unambiguous(self):
        with patch.object(transport, "SocketCanTransport") as physical, patch.object(transport, "SilTcpTransport") as tcp:
            transport.open_transport(sil="localhost")
            tcp.assert_called_once_with("localhost", transport.DEFAULT_SIL_PORT)
            transport.open_transport(sil=":12345")
            tcp.assert_called_with("127.0.0.1", 12345)
            with self.assertRaises(ValueError):
                transport.open_transport(sil="")
            with self.assertRaises(ValueError):
                transport.open_transport(interface="")
            for options in (["--sil", "localhost", "-i", "can0"], ["-i", "can0", "--sil", "localhost"]):
                with self.subTest(options=options), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    cli.build_parser().parse_args([*options, "estop"])
            physical.assert_not_called()
            transport.open_transport()
            physical.assert_called_once_with("can0")

    def test_default_interface_only_applies_when_omitted(self):
        parser = cli.build_parser()
        with (
            patch.object(transport, "SocketCanTransport") as physical,
            patch.object(transport, "SilTcpTransport") as tcp,
            redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(cli.run(parser.parse_args(["-i", "", "estop"])), 2)
            physical.assert_not_called()
            self.assertEqual(cli.run(parser.parse_args(["estop"])), 0)
            self.assertEqual(cli.run(parser.parse_args(["--interface", "can1", "estop"])), 0)
            self.assertEqual(physical.call_args_list, [call("can0"), call("can1")])
            tcp.assert_not_called()

    def test_invalid_command_is_refused_before_either_connection(self):
        parser = cli.build_parser()
        cases = (
            ["pwm", "1500"], ["pwm", "5", "6"], ["pwm", "123", "--hz", "0"],
            ["pwm", "100", "--seconds", "nan"], ["sniff", "-t", "-1"],
            ["send", "0x800", "00"], ["send", "0x300", "zzz"], ["send", "0x200", "00" * 65],
        )
        with patch.object(cli, "open_transport", side_effect=AssertionError("transport opened")), redirect_stderr(io.StringIO()):
            for args in cases:
                for prefix in ([], ["--sil", "localhost"]):
                    with self.subTest(command=prefix + args):
                        self.assertEqual(cli.run(parser.parse_args(prefix + args)), 2)

    def test_every_physical_payload_length_is_exact_or_refused(self):
        physical = transport.SocketCanTransport.__new__(transport.SocketCanTransport)
        stimulus = PythonCanBackend()
        for backend, send in ((physical, physical.send_message), (stimulus, stimulus.send_frame)):
            backend._can, backend._bus = Mock(), Mock()
            for size in range(66):
                with self.subTest(backend=type(backend).__name__, size=size):
                    data = bytes(range(size))
                    backend._can.reset_mock()
                    backend._bus.reset_mock()
                    if size <= 8 or size in (12, 16, 20, 24, 32, 48, 64):
                        send(0x321, data)
                        self.assertEqual(backend._can.Message.call_args.kwargs["data"], data)
                        backend._bus.send.assert_called_once()
                    else:
                        with self.assertRaises(ValueError):
                            send(0x321, data)
                        backend._can.Message.assert_not_called()
                        backend._bus.send.assert_not_called()

    def test_short_thrust_cannot_be_padded_by_a_real_can_backend(self):
        parser = cli.build_parser()
        with (
            patch.object(cli, "open_transport", side_effect=AssertionError("connection opened")),
            redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()),
        ):
            for size in (13, 14, 15):
                data = "00" * (size - 1) + "ff"
                with self.subTest(length=size):
                    self.assertEqual(cli.run(parser.parse_args(["send", "0x100", data])), 2)
                    factory = Mock(side_effect=AssertionError("connection opened"))
                    result = can_stimulus.main(
                        ["--mode", "can", "--raw-send", "0x300:00", "--raw-send", "0x100:" + data],
                        backend_factory=factory,
                    )
                    self.assertEqual(result, 2)
                    factory.assert_not_called()

    def test_simulator_can_still_exercise_short_frames(self):
        with patch.object(transport.socket, "create_connection") as connect, redirect_stdout(io.StringIO()):
            args = cli.build_parser().parse_args(["--sil", "localhost", "send", "0x100", "ab" * 15])
            self.assertEqual(cli.run(args), 0)
            data = connect.return_value.sendall.call_args.args[0]
            self.assertEqual(data[8], 15)
            self.assertEqual(data[9:24], b"\xab" * 15)

    def test_invalid_late_frame_is_refused_before_opening_any_stimulus_backend(self):
        for mode in ("sil", "can", "uart"):
            invalid = ["0x001:AA56", "0x005:EF00", "0x20000000:00"]
            if mode == "sil":
                invalid.append("0x800:00")
            for frame in invalid:
                factory = Mock()
                with self.subTest(mode=mode, frame=frame), redirect_stdout(io.StringIO()) as out:
                    status = can_stimulus.main(
                        ["--mode", mode, "--raw-send", "0x300:00", "--raw-send", frame],
                        backend_factory=factory,
                    )
                    self.assertEqual(status, 2, out.getvalue())
                    self.assertIn("--raw-send", out.getvalue())
                    factory.assert_not_called()

    def test_valid_raw_batch_preserves_order_and_backend_specific_identifiers(self):
        for mode, can_id in (("sil", 0x7FF), ("can", 0x1FFFFFFF)):
            factory = Mock()
            with self.subTest(mode=mode), redirect_stdout(io.StringIO()) as out:
                status = can_stimulus.main(
                    ["--mode", mode, "--raw-send", f"{can_id}:00", "--raw-send", "0x001:AA5501"],
                    backend_factory=factory,
                )
                self.assertEqual(status, 0, out.getvalue())
                self.assertEqual(factory.return_value.send_frame.call_args_list,
                                 [call(can_id, b"\x00"), call(1, b"\xaa\x55\x01")])


class TestCanTiming(unittest.TestCase):
    def run_timing(self, *options):
        output = io.StringIO()
        with patch.object(cli, "open_transport") as transport, redirect_stdout(output), redirect_stderr(output):
            status = cli.run(cli.build_parser().parse_args(["timing", *options]))
        transport.assert_not_called()
        return status, output.getvalue()

    def test_separate_buses(self):
        status, text = self.run_timing()
        self.assertEqual(status, 0, text)
        self.assertIn("C542", text)
        self.assertIn("4000000", text)
        self.assertIn("5000000", text)
        self.assertIn("F446", text)
        self.assertIn("incompatible", text)

    def test_shared_bus_is_rejected(self):
        status, text = self.run_timing("--shared-bus")
        self.assertNotEqual(status, 0)
        self.assertIn("incompatible", text)

    def test_configuration_drift(self):
        cases = [
            ("g474_nucleo.ioc", "DataTimeSeg2=4", "DataTimeSeg2=3"),
            ("g474_nucleo.ioc", "DataPrescaler=2", "DataPrescaler=2\nFDCAN1.ClockDivider=FDCAN_CLOCK_DIV2"),
            ("g474_nucleo.ioc", "RCC.PLLM=RCC_PLLM_DIV4", "RCC.PLLM=RCC_PLLM_DIV8"),
            ("g474_nucleo.ioc", "RCC.PLLN=85", "RCC.PLLN=80"),
            ("node2_control_board.ioc", "RCC.FDCANFreq_Value=170000000", "RCC.FDCANFreq_Value=160000000"),
            ("boards/g474_nucleo/Core/Src/main.c", "NominalPrescaler = 10", "NominalPrescaler = 9"),
            ("node2_control_board/Core/Src/main.c", "PLL.PLLN = 85", "PLL.PLLN = 80"),
            ("stm32c5_mx2.ioc2", '"data_prescaler": 1', '"data_prescaler": 2'),
            ("mx_fdcan1.c", "HAL_RCC_FDCAN_CLK_SRC_PCLK1", "HAL_RCC_FDCAN_CLK_SRC_HSE"),
            ("mx_fdcan1.c", "data_time_seg1 = 26", "data_time_seg1 = 25"),
            ("mx_rcc.c", "PSI_OUT_144MHZ", "PSI_OUT_128MHZ"),
            ("mx_rcc.c", "PSI_REF_24MHZ", "PSI_REF_16MHZ"),
            ("stm32c5_mx2/platform/platform_can.c", "tx_delay_comp_offset = 27", "tx_delay_comp_offset = 26"),
            ("stm32c5_mx2/platform/platform_can.c", "tx_delay_comp_win_length = 0", "tx_delay_comp_win_length = 1"),
            ("g474_nucleo/platform/platform_can.c", "FDCAN_BRS_ON", "FDCAN_BRS_OFF"),
            ("g474_nucleo/platform/platform_can.c", "(&hfdcan1, 26, 0)", "(&hfdcan1, 25, 0)"),
            ("testing_and_rnd/Src/can.c", "CAN_BS1_12TQ", "CAN_BS1_11TQ"),
            ("testing_and_rnd/Src/main.c", "PLL.PLLN = 180", "PLL.PLLN = 160"),
            ("f411_nucleo/Core/Src/main.c", "APB1CLKDivider = RCC_HCLK_DIV4", "APB1CLKDivider = RCC_HCLK_DIV8"),
        ]
        read = Path.read_text
        for suffix, old, new in cases:
            def changed(path, *args, **kwargs):
                text = read(path, *args, **kwargs)
                if path.as_posix().endswith(suffix):
                    self.assertIn(old, text)
                    return text.replace(old, new, 1)
                return text

            with self.subTest(file=suffix, field=old), patch.object(Path, "read_text", changed):
                status, text = self.run_timing()
                self.assertNotEqual(status, 0, text)
                self.assertIn("timing check failed", text)

    def test_inexact_rates_are_rejected_even_if_sources_agree(self):
        from tools.rov_can.timing import _phase

        with self.assertRaisesRegex(ValueError, "does not give"):
            _phase(144000001, 1, 26, 9, 9, 4000000)
        with self.assertRaisesRegex(ValueError, "jump width"):
            _phase(144000000, 1, 26, 9, 10, 4000000)


class TestCanDeadlines(unittest.TestCase):
    def test_darwin_timer_can_be_interrupted(self):
        stop = pacing.ControlStop()
        with patch.object(pacing.sys, "platform", "darwin"), patch.object(pacing, "select") as select:
            queue = select.kqueue.return_value
            select.KQ_EV_ADD, select.KQ_EV_ONESHOT = 1, 16

            def wake(events, maximum, timeout):
                if maximum:
                    stop.set()
                return []

            queue.control.side_effect = wake
            self.assertTrue(stop.wait(0.05))
            self.assertEqual(queue.control.call_count, 2)
            queue.close.assert_called_once_with()
            self.assertTrue(stop.wait(0.05))
            self.assertEqual(queue.control.call_count, 2)

    def test_darwin_unavailable_timer_falls_back_to_interruptible_wait(self):
        stop = pacing.ControlStop()
        with patch.object(pacing.sys, "platform", "darwin"), patch.object(pacing, "select") as select, patch(
            "threading.Event.wait", return_value=False
        ) as wait:
            select.kqueue.side_effect = OSError("unavailable")
            self.assertFalse(stop.wait(0.05))
            wait.assert_called_once()
            self.assertGreater(wait.call_args.args[0], 0)
            self.assertLessEqual(wait.call_args.args[0], 0.05)

    def test_short_command_does_not_wait_a_full_slow_period_before_stop(self):
        transport = Mock()
        now = 0.0

        def sleep(seconds):
            nonlocal now
            now += seconds

        with patch.object(cli, "time") as clock, patch.object(cli, "command_sleep", sleep), redirect_stdout(io.StringIO()):
            clock.monotonic.side_effect = lambda: now
            cli.cmd_pwm(transport, [1], hz=1, seconds=0.05)
        self.assertAlmostEqual(now, 0.05)
        self.assertEqual(transport.send_message.call_args_list, [
            call(0x100, struct.pack("<8h", *([1] * 8))), call(0x100, bytes(16))
        ])

    def test_interrupt_still_attempts_a_stop(self):
        transport = Mock()
        with patch.object(cli, "command_sleep", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            cli.cmd_pwm(transport, [1], hz=1, seconds=1)
        self.assertEqual(transport.send_message.call_count, 2)
        transport.send_message.assert_called_with(0x100, bytes(16))

    def test_short_sniff_caps_receive_timeout(self):
        transport = Mock()
        transport.receive_message.return_value = None
        with patch.object(cli.time, "monotonic", side_effect=[0.0, 0.0, 0.05]), redirect_stdout(io.StringIO()):
            self.assertEqual(cli.cmd_sniff(transport, 0.05), 1)
        transport.receive_message.assert_called_once_with(0.05)

    def test_invalid_sniff_duration_does_not_start_an_unbounded_capture(self):
        for seconds in (-1, float("nan"), float("inf")):
            transport = Mock()
            transport.receive_message.side_effect = AssertionError("unexpected capture")
            with self.subTest(seconds=seconds), redirect_stderr(io.StringIO()):
                self.assertEqual(cli.cmd_sniff(transport, seconds), 2)
