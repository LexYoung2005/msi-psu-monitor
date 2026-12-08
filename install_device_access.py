#!/usr/bin/env python3
"""Install only an owner-specific udev rule for this PSU; requires root."""
import argparse
import os
from pathlib import Path
import pwd
import subprocess

RULE_NAME = '70-msi-ai1300ts-monitor.rules'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--uid', type=int, required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('This installer needs administrator authentication (sudo or pkexec).')
    if args.uid < 1000:
        parser.error('Specify the desktop user UID, not root.')
    owner = pwd.getpwuid(args.uid)
    if owner.pw_dir in ('/', '/root'):
        parser.error('Invalid desktop user.')
    rule = ('# MSI PSU Monitor: this device and this desktop user only.\n'
            f'SUBSYSTEM=="hidraw", ATTRS{{idVendor}}=="0db0", ATTRS{{idProduct}}=="aa6f", OWNER="{args.uid}", MODE="0600"\n')
    path = Path('/etc/udev/rules.d') / RULE_NAME
    path.write_text(rule)
    os.chmod(path, 0o644)
    subprocess.run(['/usr/bin/udevadm', 'control', '--reload-rules'], check=True)
    for entry in Path('/sys/class/hidraw').glob('hidraw*'):
        if 'HID_ID=0003:00000DB0:0000AA6F' in (entry / 'device/uevent').read_text().upper():
            subprocess.run(['/usr/bin/udevadm', 'trigger', '--action=change', str(entry.resolve())], check=True)
    print(f'Installed {path} for {owner.pw_name}')


if __name__ == '__main__':
    main()
