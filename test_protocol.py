"""Public protocol examples; no host telemetry, HID device or GUI required."""
import unittest
from read_msi_psu import QUERY, HIDRAW_WRITE, READ_ONLY_QUERIES, decode, linear11


class ProtocolTests(unittest.TestCase):
    def test_literal_upstream_issue_sample(self):
        raw = bytes.fromhex('51e041f063e013e000e000e000e000e000e000e000e000e000e000e000e000e07308c0ea3400001006d384caaac9000000000000000000000000000000000000')
        values = decode(raw)
        self.assertEqual(values['output_power_w'], 230)
        self.assertEqual(values['efficiency_percent'], 88)
        self.assertEqual(values['temperature_c'], 52)
        self.assertEqual(values['fan_rpm_linear11'], 0)
        self.assertEqual(values['connector_power_estimate_w'], [0, 0])

    def test_signed_linear11_and_stopped_fan(self):
        self.assertEqual(linear11(0x1000), 0)
        self.assertEqual(linear11(0x105f), 380)
        self.assertEqual(linear11(0x07ff), -1)
        self.assertEqual(linear11(0xf041), 16.25)

    def test_unumbered_hidraw_framing(self):
        self.assertEqual(QUERY, bytes.fromhex('51 e0') + bytes(62))
        self.assertEqual(HIDRAW_WRITE, b'\x00' + QUERY)
        self.assertTrue(all(len(packet) == 64 for packet in READ_ONLY_QUERIES))
        self.assertEqual(len(HIDRAW_WRITE), 65)

    def test_invalid_and_busy_frames_are_rejected(self):
        for raw in (bytes(64), b'\x51\xe0', b'\x51\xe0\xfe' + bytes(61)):
            with self.assertRaises(ValueError):
                decode(raw)


if __name__ == '__main__':
    unittest.main()
