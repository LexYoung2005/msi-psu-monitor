"""Inspect the built .deb without installing it or running maintainer scripts."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest


@unittest.skipUnless(shutil.which('dpkg-deb'), 'dpkg-deb is required for packaging checks')
class DebianPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.repo = Path(__file__).resolve().parent
        subprocess.run([sys.executable, str(cls.repo / 'scripts/build_deb.py'), '--output', str(cls.root / 'dist')],
                       check=True, capture_output=True, env=dict(os.environ, SOURCE_DATE_EPOCH='1796688000'))
        cls.package = next((cls.root / 'dist').glob('*.deb'))
        subprocess.run(['dpkg-deb', '-R', str(cls.package), str(cls.root / 'extracted')], check=True, capture_output=True)
        cls.extracted = cls.root / 'extracted'

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_package_identity_and_executable(self):
        info = subprocess.check_output(['dpkg-deb', '-f', str(self.package), 'Package', 'Version', 'Architecture'], text=True)
        self.assertIn('msi-psu-monitor', info)
        self.assertIn('1.1.0', info)
        self.assertIn('all', info)
        self.assertTrue(os.access(self.extracted / 'usr/bin/msi-psu-monitor', os.X_OK))
        self.assertIn('"$@"', (self.extracted / 'usr/bin/msi-psu-monitor').read_text())

    def test_package_has_desktop_autostart_and_specific_device_rule(self):
        desktop = self.extracted / 'usr/share/applications/io.local.MsiPsuMonitor.desktop'
        if shutil.which('desktop-file-validate'):
            subprocess.run(['desktop-file-validate', str(desktop)], check=True, capture_output=True)
        self.assertIn('--background', (self.extracted / 'etc/xdg/autostart/msi-psu-monitor.desktop').read_text())
        rule = (self.extracted / 'usr/lib/udev/rules.d/70-msi-psu-monitor.rules').read_text()
        for token in ('"0db0"', '"aa6f"', 'TAG+="uaccess"'):
            self.assertIn(token, rule)
        self.assertNotIn('OWNER="1000"', rule)

    def test_checksums_and_source_archive_do_not_include_local_data(self):
        for line in (self.root / 'dist/SHA256SUMS').read_text().splitlines():
            checksum, name = line.split('  ', 1)
            self.assertEqual(checksum, hashlib.sha256((self.root / 'dist' / name).read_bytes()).hexdigest())
        source = next((self.root / 'dist').glob('*source.tar.gz'))
        with tarfile.open(source) as archive:
            names = archive.getnames()
        self.assertTrue(any(name.endswith('/scripts/build_deb.py') for name in names))
        self.assertFalse(any('/.git/' in name or '/dist/' in name or 'live_telemetry' in name for name in names))

    def test_maintainer_scripts_are_shell_valid(self):
        for script in ('postinst', 'postrm'):
            path = self.extracted / 'DEBIAN' / script
            self.assertTrue(os.access(path, os.X_OK))
            subprocess.run(['/bin/sh', '-n', str(path)], check=True, capture_output=True)


if __name__ == '__main__':
    unittest.main()
