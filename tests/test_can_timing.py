"""Offline checks for the CAN profiles and signed throttle CLI."""
import io
import struct
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

from tools.rov_can import cli, pacing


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
