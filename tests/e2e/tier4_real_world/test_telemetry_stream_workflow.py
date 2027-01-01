"""Decode independent firmware-layout fixtures through the real host codecs."""

import struct
import unittest

from tests.e2e.e2e_context import pack_sil_can_frame
from tools.rov_can import protocol


class TestTelemetryStreamWorkflow(unittest.TestCase):
    def decode(self, can_id, payload, expected_id, decoder):
        frame = pack_sil_can_frame(can_id, payload)
        actual_id, data = protocol.unpack_sil_can_frame(frame)
        self.assertEqual(actual_id, expected_id)
        return decoder(data)

    def test_nav_telemetry_stream_encoding_and_decoding(self):
        payload = struct.pack("<Q8fBB6x", 123456789, 1, 0, 0, 0, .5, -.25, .125, 10.5, 1, 1)
        self.assertEqual(len(payload), 48)
        nav = self.decode(0x200, payload, protocol.CAN_ID_NAV_TELEMETRY, protocol.NavTelemetry.unpack)
        self.assertEqual(nav.timestamp_us, 123456789)
        self.assertEqual((nav.q_w, nav.gyro_y_rad_s, nav.depth_meters), (1, -.25, 10.5))
        self.assertEqual((nav.imu_status, nav.depth_status), (1, 1))
        self.assertTrue(nav.depth_available)

    def test_env_telemetry_stream_encoding_and_decoding(self):
        payload = struct.pack("<fffBHHB2x", 1013.25, 35.0, 24.5, 2, 5070, 1234, 3)
        self.assertEqual(len(payload), 20)
        env = self.decode(0x210, payload, protocol.CAN_ID_ENV_TELEMETRY, protocol.EnvTelemetry.unpack)
        self.assertEqual((env.pressure_hpa, env.humidity_pct, env.temperature_c), (1013.25, 35, 24.5))
        self.assertEqual((env.leak_flags, env.rail_voltage_mv, env.rail_current_ma, env.vacuum_state),
                         (2, 5070, 1234, 3))

    def test_power_telemetry_stream_encoding_and_decoding(self):
        payload = struct.pack("<8HhH", 48200, 12500, 5050, 650, 100, 200, 300, 400, -17, 0x100)
        self.assertEqual(len(payload), 20)
        power = self.decode(0x300, payload, protocol.CAN_ID_POWER_TELEMETRY, protocol.PowerTelemetry.unpack)
        self.assertEqual((power.tether_voltage_mv, power.tether_current_ma), (48200, 12500))
        self.assertEqual((power.v5_voltage_mv, power.v5_current_ma), (5050, 650))
        self.assertEqual(power.v12_current_ma, [100, 200, 300, 400])
        self.assertEqual((power.pcb_temp_c_tenths, power.status_flags), (-17, 0x100))


if __name__ == "__main__":
    unittest.main()
