#!/usr/bin/env python3
"""Build an architecture-independent Debian package and a clean source archive.

Requires only Python 3 and dpkg-deb. Does not install packages or modify /etc.
"""
import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
APP_FILES = ('msi_psu_monitor.py', 'monitor_core.py', 'read_msi_psu.py', 'monitor.css',
             'msi-psu-monitor.svg', 'install_device_access.py', 'device_access_terminal.sh')


def write(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(mode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'dist')
    args = parser.parse_args()
    version = (ROOT / 'VERSION').read_text().strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise SystemExit('VERSION must contain a numeric major.minor.patch version')
    epoch = int(os.environ.get('SOURCE_DATE_EPOCH', time.time()))
    destination = args.output.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    deb = destination / f'msi-psu-monitor_{version}_all.deb'
    with tempfile.TemporaryDirectory(prefix='msi-psu-deb-') as temp:
        stage = Path(temp) / 'package'
        app = stage / 'usr/lib/msi-psu-monitor'
        app.mkdir(parents=True)
        for name in APP_FILES:
            shutil.copyfile(ROOT / name, app / name)
            (app / name).chmod(0o644)
        write(stage / 'usr/bin/msi-psu-monitor', '#!/bin/sh\nexec /usr/bin/python3 /usr/lib/msi-psu-monitor/msi_psu_monitor.py "$@"\n', 0o755)
        pairs = {
            'packaging/msi-psu-monitor.desktop': 'usr/share/applications/io.local.MsiPsuMonitor.desktop',
            'packaging/autostart.desktop': 'etc/xdg/autostart/msi-psu-monitor.desktop',
            'packaging/70-msi-psu-monitor.rules': 'usr/lib/udev/rules.d/70-msi-psu-monitor.rules',
            'msi-psu-monitor.svg': 'usr/share/icons/hicolor/scalable/apps/msi-psu-monitor.svg',
            'LICENSE': 'usr/share/doc/msi-psu-monitor/copyright',
            'README.md': 'usr/share/doc/msi-psu-monitor/README.md',
            'README.zh-CN.md': 'usr/share/doc/msi-psu-monitor/README.zh-CN.md',
        }
        for source, target in pairs.items():
            write(stage / target, (ROOT / source).read_text())
        for name in ('postinst', 'postrm'):
            write(stage / 'DEBIAN' / name, (ROOT / 'packaging' / name).read_text(), 0o755)
        size = sum(p.stat().st_size for p in stage.rglob('*') if p.is_file()) // 1024 + 1
        write(stage / 'DEBIAN/control', f'''Package: msi-psu-monitor
Version: {version}
Section: utils
Priority: optional
Architecture: all
Maintainer: LexYoung2005 <141421233+LexYoung2005@users.noreply.github.com>
Installed-Size: {size}
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo, python3-cairo, gir1.2-gtk-3.0, libayatana-appindicator3-1, desktop-file-utils, udev
Recommends: gnome-terminal, gnome-shell-extension-appindicator
Homepage: https://github.com/LexYoung2005/msi-psu-monitor
Description: Read-only Linux monitoring for MSI MPG Ai1300TS PCIE5
 Native GTK dashboard with live panel wattage, per-pin current monitoring,
 per-connector power estimates, temperature, fan RPM and local energy history.
 Includes desktop launchers, login autostart and a device-specific uaccess rule.
''')
        sums = []
        for path in sorted(stage.rglob('*')):
            if path.is_file() and 'DEBIAN' not in path.relative_to(stage).parts:
                sums.append(f'{hashlib.md5(path.read_bytes()).hexdigest()}  {path.relative_to(stage)}')
        write(stage / 'DEBIAN/md5sums', '\n'.join(sums) + '\n')
        write(stage / 'DEBIAN/conffiles', '/etc/xdg/autostart/msi-psu-monitor.desktop\n')
        for path in stage.rglob('*'):
            os.utime(path, (epoch, epoch))
        subprocess.run(['dpkg-deb', '--build', '--root-owner-group', '-Zxz', str(stage), str(deb)], check=True,
                       env=dict(os.environ, SOURCE_DATE_EPOCH=str(epoch)))
    source = destination / f'msi-psu-monitor-{version}-source.tar.gz'
    include = []
    for path in sorted(ROOT.rglob('*')):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in ('.git', '__pycache__', 'dist', 'build', 'captures', 'references') for part in rel.parts):
            continue
        if path.suffix in ('.deb', '.log', '.pyc'):
            continue
        include.append(path)
    with source.open('wb') as output, gzip.GzipFile(filename='', mode='wb', fileobj=output, mtime=epoch) as zipped:
        with tarfile.open(fileobj=zipped, mode='w') as archive:
            for path in include:
                rel = path.relative_to(ROOT)
                data = path.read_bytes()
                info = tarfile.TarInfo(f'msi-psu-monitor-{version}/{rel}')
                info.size = len(data)
                info.mode = 0o755 if path.suffix == '.sh' or path.name in ('postinst', 'postrm') else 0o644
                info.mtime, info.uid, info.gid = epoch, 0, 0
                archive.addfile(info, io.BytesIO(data))
    checksum = destination / 'SHA256SUMS'
    checksum.write_text(''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n' for p in (deb, source)))
    for path in (deb, source, checksum):
        print(f'{path} ({path.stat().st_size} bytes)')


if __name__ == '__main__':
    main()
