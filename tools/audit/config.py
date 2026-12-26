"""Configuration for the audit system."""

from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent.parent

# Tool paths
CLANG_TIDY = "/opt/homebrew/opt/llvm/bin/clang-tidy"
CLANG_FORMAT = "/opt/homebrew/opt/llvm/bin/clang-format"

# clang-tidy checks
CHECKS = "bugprone-*,cert-*,clang-analyzer-*,readability-*"

# Directories to audit
AUDIT_DIRS = [
    "boards/stm32c5_mx2/platform",
    "boards/g474_nucleo/platform",
    "boards/f411_nucleo/platform",
    "drivers/src",
    "drivers/include",
    "shared/src",
    "shared/include",
    "services/src",
    "services/include",
    "tests",
    "tools/pi_gateway",
    "tools/rov_can",
    "tools/rov_cli",
    "SIL",
    "bootloader/src",
    "bootloader/include",
    "nodes/node1_pi_shield/Core/Src",
    "nodes/node2_control_board/Core/Src",
]

# File exclusions
EXCLUDE_PATTERNS = ["*/Drivers/*", "*/build/*", "main.c", "syscalls.c",
                    "stm32*.c", "hal*.c", "cmsis*.c"]

# Compiler flags for clang-tidy
INCLUDE_FLAGS = (
    "-I drivers/include -I shared/include -I boards/stm32c5_mx2/platform "
    "-I boards/f411_nucleo/Core/Src -I boards/g474_nucleo/platform "
    "-I boards/f411_nucleo/Core/Inc -I services/include "
    "-I boards/node1_pi_shield/Core/Src -I boards/node2_control_board/Core/Src"
)

# Test directory
TEST_DIR = REPO_DIR / "build-native" / "tests"
