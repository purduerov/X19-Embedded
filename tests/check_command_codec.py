"""Compare the host codec with the linked firmware and mock DShot output."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.rov_can.protocol import SolenoidCommand, ThrusterCommand


def compare(executable: str) -> None:
    lines = subprocess.check_output([executable], text=True).splitlines()
    if len(lines) != 65536:
        raise AssertionError(f"Expected 65536 reference rows, got {len(lines)}")
    for bits, line in enumerate(lines):
        expected_pwm, expected_mask = map(int, line.split())
        field = bits.to_bytes(2, "little")
        payload = field + bytes(14)

        try:
            thrust = ThrusterCommand.unpack(payload)
        except ValueError:
            pwm = -1
        else:
            pwm = thrust.pwm_us[0]
            if thrust.pack() != payload:
                raise AssertionError(f"Throttle {bits:#06x} changed during round trip")
        if pwm != expected_pwm:
            raise AssertionError(f"Throttle {bits:#06x} gave PWM {pwm}, expected {expected_pwm}")

        try:
            mask = SolenoidCommand.unpack(field).solenoid_mask
        except ValueError:
            mask = -1
        if mask != expected_mask:
            raise AssertionError(f"Solenoid {bits:#06x} decoded to {mask}, expected {expected_mask}")

        # Only transmit masks the receiver accepts without dropping any bits.
        try:
            encoded = SolenoidCommand(bits).pack()
        except ValueError:
            if expected_mask == bits:
                raise AssertionError(f"Valid solenoid mask {bits:#06x} was refused") from None
        else:
            if encoded != field or expected_mask != bits:
                raise AssertionError(f"Invalid or altered solenoid mask {bits:#06x} was accepted")


if __name__ == "__main__":
    compare(sys.argv[1])
