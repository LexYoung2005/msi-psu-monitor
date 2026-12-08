#!/usr/bin/env python3
"""Install the desktop monitor, launcher and login autostart for this user."""
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    source = Path(__file__).resolve().parent
    destination = Path.home() / '.local/share/msi-psu-monitor/app'
    destination.mkdir(parents=True, exist_ok=True)
    files = ('msi_psu_monitor.py', 'monitor_core.py', 'read_msi_psu.py', 'monitor.css',
             'msi-psu-monitor.svg', 'install_device_access.py', 'device_access_terminal.sh')
    for name in files:
        if (source / name).resolve() != (destination / name).resolve():
            shutil.copy2(source / name, destination / name)
    # Generate launcher paths from the installed module, not the source checkout.
    sys.path.insert(0, str(destination))
    from monitor_core import desktop_entry, set_autostart, CONFIG_DIR, atomic_json, load_settings
    applications = Path.home() / '.local/share/applications'
    applications.mkdir(parents=True, exist_ok=True)
    launcher = applications / 'io.local.MsiPsuMonitor.desktop'
    launcher.write_text(desktop_entry())
    os.chmod(launcher, 0o644)
    set_autostart(True)
    atomic_json(CONFIG_DIR / 'settings.json', load_settings())
    subprocess.run(['desktop-file-validate', str(launcher)], check=True)
    subprocess.run(['update-desktop-database', str(applications)], check=True)
    print('Installed:', destination)
    print('Application launcher:', launcher)
    print('Login autostart: enabled (background)')


if __name__ == '__main__':
    main()
