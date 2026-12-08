"""Offline checks for power integration and safety; no USB device is opened."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from monitor_core import Store, TZ
from monitor_core import autostart_enabled, set_autostart
from read_msi_psu import exchange, connector_power_estimates


def sample(power):
    return dict(output_power_w=power, efficiency_percent=90, temperature_c=54, fan_rpm=0)


class EnergyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / 'history.sqlite3')
        self.wall = dt.datetime(2026, 12, 8, 12, tzinfo=TZ).timestamp()

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_trapezoid_and_persistent_history(self):
        self.store.record(sample(400), 10, self.wall)
        self.store.record(sample(600), 20, self.wall + 10)
        summary = self.store.summary(self.wall + 10)
        self.assertAlmostEqual(summary['total_kwh'], 5000 / 3600000)
        self.assertEqual(summary['valid_seconds'], 10)
        self.assertEqual(summary['average_power'], 500)
        self.assertEqual(summary['peak_power'], 600)
        reopened = Store(Path(self.temp.name) / 'history.sqlite3')
        self.assertAlmostEqual(reopened.summary(self.wall)['total_kwh'], summary['total_kwh'])
        reopened.close()

    def test_no_energy_across_disconnect_or_long_gap(self):
        self.store.record(sample(500), 0, self.wall)
        self.store.record(sample(500), 60, self.wall + 60)
        self.store.disconnect()
        self.store.record(sample(500), 61, self.wall + 61)
        self.assertEqual(self.store.summary(self.wall)['total_kwh'], 0)

    def test_midnight_split(self):
        midnight = dt.datetime(2026, 12, 9, tzinfo=TZ).timestamp()
        self.store.record(sample(1000), 0, midnight - 5)
        self.store.record(sample(1000), 10, midnight + 5)
        days = {item['day']: item['kwh'] for item in self.store.summary(midnight + 5)['days']}
        self.assertAlmostEqual(days['2026-12-08'], 5000 / 3600000)
        self.assertAlmostEqual(days['2026-12-09'], 5000 / 3600000)

    def test_clock_change_does_not_create_energy(self):
        self.store.record(sample(500), 0, self.wall)
        self.store.record(sample(500), 1, self.wall + 3601)
        self.assertEqual(self.store.summary(self.wall)['valid_seconds'], 0)


class ProtocolSafetyTests(unittest.TestCase):
    def test_connector_power_uses_each_ports_six_currents(self):
        self.assertEqual(connector_power_estimates([[1] * 6, [2] * 6]), [72, 144])
        self.assertEqual(connector_power_estimates([[0] * 6, [.5] * 6]), [0, 36])

    def test_invalid_connector_current_does_not_become_a_power_reading(self):
        for bad in ([[1] * 5, [1] * 6], [[float('nan')] * 6, [1] * 6], [[-1] * 6, [1] * 6]):
            with self.assertRaises(ValueError):
                connector_power_estimates(bad)

    def test_control_command_is_rejected_before_io(self):
        with patch('read_msi_psu.os.write') as write:
            with self.assertRaises(ValueError):
                exchange(-1, b'\x50\x41' + bytes(62), 1, verbose=False)
            write.assert_not_called()


class AutostartTests(unittest.TestCase):
    def test_disable_overrides_package_autostart_without_changing_system_file(self):
        with tempfile.TemporaryDirectory() as folder:
            user = Path(folder) / 'user/monitor.desktop'
            system = Path(folder) / 'system/monitor.desktop'
            system.parent.mkdir()
            system.write_text('[Desktop Entry]\nType=Application\nName=Monitor\n')
            with patch('monitor_core.AUTOSTART', user), patch('monitor_core.SYSTEM_AUTOSTART', system):
                self.assertTrue(autostart_enabled())
                original = system.read_text()
                set_autostart(False)
                self.assertFalse(autostart_enabled())
                self.assertIn('Hidden=true', user.read_text())
                self.assertEqual(system.read_text(), original)
                set_autostart(True)
                self.assertTrue(autostart_enabled())
                self.assertIn('--background', user.read_text())

    def test_source_install_can_disable_autostart_by_removing_its_entry(self):
        with tempfile.TemporaryDirectory() as folder:
            user, system = Path(folder) / 'user.desktop', Path(folder) / 'missing-system.desktop'
            with patch('monitor_core.AUTOSTART', user), patch('monitor_core.SYSTEM_AUTOSTART', system):
                set_autostart(True)
                self.assertTrue(autostart_enabled())
                set_autostart(False)
                self.assertFalse(autostart_enabled())
                self.assertFalse(user.exists())


if __name__ == '__main__':
    unittest.main()
