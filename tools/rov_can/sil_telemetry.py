"""Translate decoded simulator readings for the companion and its dashboard preview.

Callers supply the generated Protobuf module so a single-repo checkout
can still display decoded values without the optional companion schema.
"""

from __future__ import annotations

import math
import time

from .protocol import NavTelemetry


SLOW_STREAM_TIMEOUT_S = 2.5  # Enclosure and power are forwarded at 1 Hz.
# The navigation frame has no accelerometer. Keep the bridge's simulated
# gravity vector in both previews and messages.
SIM_GRAVITY_Z = -9.81


def sample_time_us(nav: NavTelemetry) -> int:
    """Preserve Node 2 time. Legacy frames without a clock use receive time."""
    return nav.timestamp_us or time.time_ns() // 1000


def sensor_data(messages, nav: NavTelemetry, temperature_c: float | None, timestamp_us: int):
    """SensorData cannot distinguish a missing scalar field from a measured zero."""
    if not (nav.depth_available and nav.imu_available
            and temperature_c is not None and math.isfinite(temperature_c)):
        return None
    return messages.SensorData(
        timestamp_us=timestamp_us,
        acceleration=messages.Vector3D(x=0.0, y=0.0, z=SIM_GRAVITY_Z),
        angular_velocity=messages.Vector3D(x=nav.gyro_x_rad_s, y=nav.gyro_y_rad_s, z=nav.gyro_z_rad_s),
        depth=nav.depth_meters,
        temperature=temperature_c,
    )
