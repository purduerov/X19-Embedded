"""Check the checked-in CAN clocks, bit timing and delay compensation offline."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:
    import tomli as tomllib

from tools.rov_params import (
    ROV_CAN_ARBITRATION_BITRATE_BPS as NOMINAL,
    ROV_CAN_DATA_BITRATE_BPS as C542_DATA,
    ROV_CAN_G474_DATA_BITRATE_BPS as G474_DATA,
)

ROOT = Path(__file__).resolve().parents[2]


def _ioc(path):
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)


def _source(path):
    text = path.read_text(encoding="utf-8")
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)


def _one(text, pattern):
    matches = re.findall(pattern, text)
    if len(matches) != 1:
        raise ValueError(f"expected one match for {pattern}, found {len(matches)}")
    return matches[0]


def _expect(actual, expected, field):
    if actual != expected:
        raise ValueError(f"{field} is {actual}, expected {expected}")


def _phase(clock, prescaler, seg1, seg2, sjw, expected):
    # One synchronization quantum precedes both programmable segments.
    if min(prescaler, seg1, seg2, sjw) <= 0 or sjw > seg2:
        raise ValueError("invalid prescaler, segment length or jump width")
    ticks = prescaler * (1 + seg1 + seg2)
    if clock != ticks * expected:
        raise ValueError(f"{clock} Hz / {ticks} ticks does not give {expected} bit/s")
    return prescaler * (1 + seg1)


def _number(source, field, prefix=""):
    return int(_one(source, rf"\.{field}\s*=\s*{prefix}(\d+)U?\s*;"))


def _pclk1(cfg, main, hal_conf, pll_output):
    """Validate the HSI -> PLL -> SYSCLK -> HCLK -> PCLK1 chain in both M4 families."""
    hsi = int(_one(_source(hal_conf), r"#define\s+HSI_VALUE\s+\((?:\(uint32_t\))?(\d+)U?L?\)"))
    _expect(int(cfg.get("RCC.HSI_VALUE", hsi)), hsi, "HSI")
    _one(main, r"\.PLLSource\s*=\s*RCC_PLLSOURCE_HSI\s*;")
    _one(main, r"\.SYSCLKSource\s*=\s*RCC_SYSCLKSOURCE_PLLCLK\s*;")
    _expect(cfg["RCC.SYSCLKSource"], "RCC_SYSCLKSOURCE_PLLCLK", "system clock source")
    for field, default in (("PLLM", None), ("PLLN", None), ("AHBCLKDivider", "RCC_SYSCLK_DIV1"),
                           ("APB1CLKDivider", "RCC_HCLK_DIV1")):
        _expect(_one(main, rf"\.{field}\s*=\s*(\w+)\s*;"), cfg.get("RCC." + field, default), field)
    m = _number(main, "PLLM", "(?:RCC_PLLM_DIV)?")
    n = _number(main, "PLLN")
    out = _number(main, pll_output, "RCC_" + pll_output + "_DIV")
    sysclk = int(cfg["RCC.SYSCLKFreq_VALUE"])
    hclk = int(cfg["RCC.AHBFreq_Value"])
    pclk1 = int(cfg["RCC.APB1Freq_Value"])
    _expect(hsi * n, sysclk * m * out, "PLL clock product")
    _expect(sysclk, hclk * _number(main, "AHBCLKDivider", "RCC_SYSCLK_DIV"), "SYSCLK")
    _expect(hclk, pclk1 * _number(main, "APB1CLKDivider", "RCC_HCLK_DIV"), "HCLK")
    return pclk1


def _g474(directory, project):
    cfg = _ioc(directory / project)
    main = _source(directory / "Core/Src/main.c")
    msp = _source(directory / "Core/Src/stm32g4xx_hal_msp.c")
    _one(msp, r"\.FdcanClockSelection\s*=\s*RCC_FDCANCLKSOURCE_PCLK1\s*;")
    _expect(cfg.get("FDCAN1.ClockDivider", "FDCAN_CLOCK_DIV1"), "FDCAN_CLOCK_DIV1", "CubeMX clock divider")
    _one(main, r"\.ClockDivider\s*=\s*FDCAN_CLOCK_DIV1\s*;")
    _one(main, r"\.FrameFormat\s*=\s*FDCAN_FRAME_FD_BRS\s*;")
    _expect(cfg["FDCAN1.FrameFormat"], "FDCAN_FRAME_FD_BRS", "frame format")

    clock = _pclk1(cfg, main, directory / "Core/Inc/stm32g4xx_hal_conf.h", "PLLR")
    _expect(int(cfg["RCC.FDCANFreq_Value"]), clock, "FDCAN clock")
    _expect(int(cfg["FDCAN1.CalculateBaudRateNominal"]), NOMINAL, "CubeMX nominal rate")
    offsets = {}
    for phase, expected in (("Nominal", NOMINAL), ("Data", G474_DATA)):
        fields = [phase + key for key in ("Prescaler", "TimeSeg1", "TimeSeg2", "SyncJumpWidth")]
        values = [int(cfg["FDCAN1." + key]) for key in fields]
        _expect([_number(main, key) for key in fields], values, f"generated {phase} timing")
        offsets[phase] = _phase(clock, *values, expected)

    platform = _source(ROOT / "boards/g474_nucleo/platform/platform_can.c")
    _one(platform, r"\.BitRateSwitch\s*=\s*FDCAN_BRS_ON\s*;")
    _one(platform, r"HAL_FDCAN_EnableTxDelayCompensation\s*\(&hfdcan1\)")
    tdc = _one(platform, r"HAL_FDCAN_ConfigTxDelayCompensation\(&hfdcan1,\s*(\d+)U?,\s*0U?\)")
    _expect(int(tdc), offsets["Data"], "transmitter delay compensation offset")
    return clock, G474_DATA, offsets["Data"]


def _c542():
    board = ROOT / "boards/stm32c5_mx2"
    project = tomllib.loads((board / "stm32c5_mx2.ioc2").read_text(encoding="utf-8"))
    clocks = json.loads(project["File: .settings/clock.store.json"])["userSettings"]
    settings = {entry["id"]: entry for entry in clocks}
    clock = settings["FDCAN1_Input_Clock"]["outFrequency"]
    _expect(settings["PSI_Clock_Mux"]["value"], "HSE_inputid", "PSI source")
    _expect(settings["PSI"]["outFrequency"], clock, "PSI output")
    _expect(settings["FDCAN_Clock_Source"]["value"], "APB1_Peripheral_Clock_inputid", "clock source")
    _expect(settings["APB1_Peripheral_Clock"]["outFrequency"], clock, "PCLK1")
    model = json.loads(project["File: project/.settings/sw-configuration.store.json"])["software"]["model"]
    instance, = [item for group in model.values() for item in group if item.get("entity") == "peripheral.fdcan"]
    basic = instance["settings"]["parameters"]["basic"]
    _expect(basic["frame_format"], "FD_BRS", "frame format")
    timings = basic["timings"]
    _expect(timings["clock_divider"], 1, "FDCAN divider")
    rcc = _source(board / "generated/hal/mx_rcc.c")
    _one(rcc, r"\.psi_source\s*=\s*HAL_RCC_PSI_SRC_HSE\s*;")
    ref = int(_one(rcc, r"\.psi_ref\s*=\s*HAL_RCC_PSI_REF_(\d+)MHZ\s*;"))
    _expect(ref * 1000000, settings["HSE"]["outFrequency"], "HSE reference")
    _one(rcc, r"HAL_RCC_SetSYSCLKSource\(HAL_RCC_SYSCLK_SRC_PSIS\)")
    _one(rcc, r"\.hclk_prescaler\s*=\s*HAL_RCC_HCLK_PRESCALER1;")
    _one(rcc, r"\.pclk1_prescaler\s*=\s*HAL_RCC_PCLK_PRESCALER1;")
    _expect(int(_one(rcc, r"\.psi_out\s*=\s*HAL_RCC_PSI_OUT_(\d+)MHZ;")) * 1000000, clock, "PSI clock")
    source = _source(board / "generated/hal/mx_fdcan1.c")
    _one(source, r"HAL_RCC_FDCAN_SetKernelClkSource\(HAL_RCC_FDCAN_CLK_SRC_PCLK1\)")
    _one(source, r"HAL_FDCAN_SetClockDivider\(&hFDCAN1,\s*HAL_FDCAN_CLOCK_DIV_1\)")
    _one(source, r"\.frame_format\s*=\s*HAL_FDCAN_FRAME_FORMAT_FD_BRS;")
    offsets = {}
    for phase, expected in (("nominal", NOMINAL), ("data", C542_DATA)):
        cfg = timings["bit_timing"][phase + "_bit_timing"]
        _expect(cfg["desired_bitrate_kbps"] * 1000, expected, phase + " requested rate")
        keys = [phase + "_" + key for key in ("prescaler", "time_seg1", "time_seg2", "jump_width")]
        values = [cfg[key] for key in keys]
        generated = [_number(source, key) for key in keys]
        _expect(generated, values, f"generated {phase} timing")
        offsets[phase] = _phase(clock, *values, expected)
    platform = _source(board / "platform/platform_can.c")
    _one(platform, r"\.bit_rate_switch\s*=\s*HAL_FDCAN_BIT_RATE_SWITCH_ON;")
    _one(platform, r"HAL_FDCAN_EnableTxDelayCompensation\(bus\)")
    _one(platform, r"HAL_FDCAN_SetConfigTxDelayCompensation\(bus,\s*&tdc_cfg\)")
    _expect(int(_one(platform, r"\.tx_delay_comp_offset\s*=\s*(\d+)U?")), offsets["data"], "TDC offset")
    _one(platform, r"\.tx_delay_comp_win_length\s*=\s*0U?\s*}")
    return clock, C542_DATA, offsets["data"]


def _f446(directory, project, sources):
    cfg = _ioc(directory / project)
    source = _source(directory / sources / "can.c")
    main = _source(directory / sources / "main.c")
    # The root builds both F4 parts. Only its F446 branch drives CAN1.
    # The standalone research project is always an F446.
    f446 = _one(main, r"(?s)#if defined\(STM32F411xE\).*?#else(.*?)#endif") if sources == "Core/Src" else main
    clock = _pclk1(cfg, f446, directory / sources / "../Inc/stm32f4xx_hal_conf.h", "PLLP")
    _expect(int(cfg["CAN1.CalculateBaudRate"]), NOMINAL, "CubeMX nominal rate")
    values = []
    for field, name in (("Prescaler", "Prescaler"), ("BS1", "TimeSeg1"), ("BS2", "TimeSeg2"), ("SJW", "SyncJumpWidth")):
        value = cfg["CAN1." + field]
        _expect(_one(source, rf"\.Init\.{name}\s*=\s*(\w+);"), value, name)
        values.append(int(_one(value, r"(\d+)(?:TQ)?$")))
    _phase(clock, *values, NOMINAL)
    return clock, None, None


def check_timing(shared_bus=False):
    profiles = (
        ("C542", _c542, ()),
        ("G474 root", _g474, (ROOT / "boards/g474_nucleo", "g474_nucleo.ioc")),
        ("G474 standalone", _g474, (ROOT / "nodes/node2_control_board", "node2_control_board.ioc")),
        ("F446 root", _f446, (ROOT / "boards/f411_nucleo", "f411_nucleo.ioc", "Core/Src")),
        ("F446 research", _f446, (ROOT / "nodes/testing_and_rnd", "testing_and_rnd.ioc", "Src")),
    )
    failed = False
    for label, check, args in profiles:
        try:
            clock, data, offset = check(*args)
        except (KeyError, OSError, TypeError, ValueError) as exc:
            print(f"{label} timing check failed: {exc}", file=sys.stderr)
            failed = True
            continue
        detail = f"dbitrate {data}, TDC offset {offset}" if data else "classic CAN only"
        print(f"{label}: {clock} Hz, bitrate {NOMINAL}, {detail}")
    if C542_DATA != G474_DATA:
        print("C542 and G474 data rates are incompatible. Keep the buses separate.")
        failed |= shared_bus
    return int(failed)
