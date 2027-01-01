"""Run the linked F4 device guard from main up to HAL_Init in virtual memory."""

import argparse
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from unicorn import (
    UC_ARCH_ARM, UC_MODE_MCLASS, UC_MODE_THUMB, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE, Uc, UcError,
)
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_PRIMASK, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_M4

FLASH = 0x08000000
RAM = 0x20000000
DBGMCU_IDCODE = 0xE0042000
DEVICE_IDS = {"f411": 0x431, "f446": 0x421}


def check_device(elf: Path, expected: int) -> None:
    table = subprocess.check_output(["arm-none-eabi-nm", "--defined-only", str(elf)], text=True)
    symbols = {
        row[2]: int(row[0], 16) for line in table.splitlines() if len(row := line.split()) == 3
    }
    with tempfile.TemporaryDirectory() as folder:
        binary = Path(folder) / "image.bin"
        subprocess.run(["arm-none-eabi-objcopy", "-O", "binary", str(elf), str(binary)], check=True)
        image = binary.read_bytes()
    sp, reset = struct.unpack_from("<II", image)
    if sp != RAM + 128 * 1024 or reset != (symbols["Reset_Handler"] | 1):
        raise ValueError("Invalid F4 initial stack or reset vector")

    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    cpu.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M4)
    cpu.mem_map(FLASH, 512 * 1024, UC_PROT_READ | UC_PROT_EXEC)
    cpu.mem_write(FLASH, image)
    cpu.mem_map(RAM, 128 * 1024, UC_PROT_READ | UC_PROT_WRITE)
    # No other peripherals are mapped. Even the chip ID is read-only to firmware.
    cpu.mem_map(DBGMCU_IDCODE, 4096, UC_PROT_READ)
    cpu.reg_write(UC_ARM_REG_SP, sp)
    initial = cpu.context_save()
    for chip in range(4096):
        cpu.context_restore(initial)
        # Set nonzero revision bits so an accidental full-word comparison fails.
        cpu.mem_write(DBGMCU_IDCODE, struct.pack("<I", 0xABCD0000 | chip))
        cpu.emu_start(symbols["main"] | 1, symbols["HAL_Init"], count=128)
        reached_hal = cpu.reg_read(UC_ARM_REG_PC) == symbols["HAL_Init"]
        irq_masked = bool(cpu.reg_read(UC_ARM_REG_PRIMASK))
        if reached_hal != (chip == expected) or irq_masked != (chip != expected):
            raise ValueError(
                f"ID {chip:#05x}, expected {expected:#05x}, reached HAL_Init={reached_hal}, IRQ masked={irq_masked}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", choices=DEVICE_IDS)
    parser.add_argument("images", type=Path, nargs="+")
    args = parser.parse_args()
    for path in args.images:
        try:
            check_device(path, DEVICE_IDS[args.board])
        except (OSError, KeyError, ValueError, struct.error, subprocess.CalledProcessError, UcError) as exc:
            print(f"{path}: {exc}", file=sys.stderr)
            return 1
    print(f"{args.board}: checked all 4096 device IDs on {len(args.images)} image(s) up to HAL_Init")
    return 0


if __name__ == "__main__":
    sys.exit(main())
