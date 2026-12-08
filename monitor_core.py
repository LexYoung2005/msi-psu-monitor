"""Persistence and background sampling for the read-only MSI PSU monitor."""
import datetime as dt
import json
import logging
import os
from pathlib import Path
import sqlite3
import threading
import time
from zoneinfo import ZoneInfo

from read_msi_psu import locate, open_device, read_one

TZ = ZoneInfo('Asia/Shanghai')
APP_ID = 'io.local.MsiPsuMonitor'
APP_DIR = Path(__file__).resolve().parent
CONFIG_DIR = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'msi-psu-monitor'
DATA_DIR = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share')) / 'msi-psu-monitor'
CACHE_DIR = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache')) / 'msi-psu-monitor'
AUTOSTART = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'autostart/msi-psu-monitor.desktop'
SYSTEM_AUTOSTART = Path('/etc/xdg/autostart/msi-psu-monitor.desktop')


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    os.chmod(temp, 0o600)
    os.replace(temp, path)


def load_settings():
    try:
        data = json.loads((CONFIG_DIR / 'settings.json').read_text())
    except (OSError, ValueError):
        data = {}
    return {'interval': data.get('interval') if data.get('interval') in (1, 2, 5) else 1}


def desktop_entry(background=False):
    # Desktop Exec quoting is not shell quoting. Escape according to the spec.
    def quote(value):
        return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('`', '\\`').replace('$', '\\$') + '"'
    command = '/usr/bin/python3 ' + quote(APP_DIR / 'msi_psu_monitor.py')
    if background:
        command += ' --background'
    return ('[Desktop Entry]\nType=Application\nVersion=1.0\n'
            'Name=MSI PSU Monitor\nName[zh_CN]=MSI 电源监控\n'
            'Comment=MPG Ai1300TS 实时功率、温度与风扇监控\n'
            f'Exec={command}\nIcon={APP_DIR / "msi-psu-monitor.svg"}\n'
            'Terminal=false\nCategories=System;Monitor;\n'
            'StartupNotify=true\nStartupWMClass=io.local.MsiPsuMonitor\n'
            'X-GNOME-Autostart-enabled=true\nX-GNOME-Autostart-Delay=5\n')


def autostart_enabled():
    if AUTOSTART.exists():
        content = AUTOSTART.read_text()
        return 'Hidden=true' not in content and 'X-GNOME-Autostart-enabled=false' not in content
    return SYSTEM_AUTOSTART.exists()


def set_autostart(enabled):
    if enabled:
        AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART.write_text(desktop_entry(True))
    elif SYSTEM_AUTOSTART.exists():
        AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART.write_text('[Desktop Entry]\nType=Application\nName=MSI PSU Monitor\nHidden=true\n')
    else:
        AUTOSTART.unlink(missing_ok=True)


def persistent_access_installed():
    try:
        system_rule = Path('/usr/lib/udev/rules.d/70-msi-psu-monitor.rules')
        if system_rule.exists() and 'TAG+="uaccess"' in system_rule.read_text():
            return True
        rule = Path('/etc/udev/rules.d/70-msi-ai1300ts-monitor.rules').read_text()
        return all(token in rule for token in ('"0db0"', '"aa6f"', f'OWNER="{os.getuid()}"', 'MODE="0600"'))
    except OSError:
        return False


class Store:
    """Integrate valid readings only; never extrapolate through disconnects."""
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS daily (
                day TEXT PRIMARY KEY, watt_seconds REAL NOT NULL DEFAULT 0,
                valid_seconds REAL NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS minutes (
                minute INTEGER PRIMARY KEY, power_sum REAL, efficiency_sum REAL,
                temperature_sum REAL, fan_sum REAL, count INTEGER, peak REAL);
        ''')
        self.previous = None

    def disconnect(self):
        self.previous = None

    def record(self, sample, mono, wall):
        power = sample['output_power_w']
        with self.lock, self.db:
            if self.previous is not None:
                old_mono, old_wall, old_power = self.previous
                elapsed = mono - old_mono
                # Ignore long gaps and clock changes. Only short continuous
                # physical readings are integrated with the trapezoidal rule.
                if 0 < elapsed <= 15 and abs((wall - old_wall) - elapsed) < 2:
                    start, end = old_wall, old_wall + elapsed
                    while start < end:
                        day = dt.datetime.fromtimestamp(start, TZ).date()
                        midnight = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), TZ).timestamp()
                        stop = min(midnight, end)
                        left = old_power + (power - old_power) * (start - old_wall) / elapsed
                        right = old_power + (power - old_power) * (stop - old_wall) / elapsed
                        seconds = stop - start
                        self.db.execute('''INSERT INTO daily VALUES (?, ?, ?)
                            ON CONFLICT(day) DO UPDATE SET watt_seconds=watt_seconds+excluded.watt_seconds,
                            valid_seconds=valid_seconds+excluded.valid_seconds''',
                            (str(day), (left + right) * 0.5 * seconds, seconds))
                        start = stop
            self.previous = (mono, wall, power)
            minute = int(wall // 60) * 60
            self.db.execute('''INSERT INTO minutes VALUES (?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(minute) DO UPDATE SET power_sum=power_sum+excluded.power_sum,
                efficiency_sum=efficiency_sum+excluded.efficiency_sum,
                temperature_sum=temperature_sum+excluded.temperature_sum,
                fan_sum=fan_sum+excluded.fan_sum, count=count+1, peak=max(peak, excluded.peak)''',
                (minute, power, sample['efficiency_percent'], sample['temperature_c'], sample['fan_rpm'], power))
            self.db.execute('DELETE FROM minutes WHERE minute < ?', (wall - 90 * 86400,))

    def summary(self, wall=None):
        today = dt.datetime.fromtimestamp(wall or time.time(), TZ).date()
        with self.lock:
            rows = dict((day, (energy / 3600000, seconds)) for day, energy, seconds in self.db.execute(
                'SELECT day, watt_seconds, valid_seconds FROM daily'))
            total = self.db.execute('SELECT coalesce(sum(watt_seconds),0), coalesce(sum(valid_seconds),0) FROM daily').fetchone()
            aggregate = self.db.execute('SELECT sum(power_sum), sum(efficiency_sum), sum(count), max(peak) FROM minutes').fetchone()
        return dict(today_kwh=rows.get(str(today), (0, 0))[0], total_kwh=total[0] / 3600000,
                    valid_seconds=total[1], average_power=(aggregate[0] or 0) / (aggregate[2] or 1),
                    average_efficiency=(aggregate[1] or 0) / (aggregate[2] or 1), peak_power=aggregate[3] or 0,
                    days=[{'day': str(today - dt.timedelta(days=i)),
                           'kwh': rows.get(str(today - dt.timedelta(days=i)), (0, 0))[0]}
                          for i in range(6, -1, -1)])

    def history(self, hours=24):
        with self.lock:
            return list(self.db.execute('SELECT minute, power_sum/count FROM minutes WHERE minute>=? ORDER BY minute',
                                        (time.time() - hours * 3600,)))

    def close(self):
        with self.lock:
            self.db.close()


class Sampler(threading.Thread):
    def __init__(self, store, publish, interval=1):
        super().__init__(name='MSI-HID-reader', daemon=True)
        self.store, self.publish, self.interval = store, publish, interval
        self.stop_event = threading.Event()

    def run(self):
        fd = None
        error_before = None
        try:
            while not self.stop_event.is_set():
                start = time.monotonic()
                try:
                    if fd is None:
                        fd = open_device(locate())
                    raw, sample = read_one(fd, 1, verbose=False)
                    wall, mono = time.time(), time.monotonic()
                    sample.update(source='live_hidraw', observed_at=dt.datetime.fromtimestamp(wall, TZ).isoformat(),
                                  timestamp=wall, connected=True, response_hex=raw.hex())
                    self.store.record(sample, mono, wall)
                    sample['summary'] = self.store.summary(wall)
                    atomic_json(CACHE_DIR / 'latest.json', sample)
                    self.publish(sample)
                    if error_before:
                        logging.info('PSU reconnected')
                    error_before = None
                except (OSError, RuntimeError, ValueError) as error:
                    if fd is not None:
                        os.close(fd)
                        fd = None
                    self.store.disconnect()
                    message = str(error)
                    if message != error_before:
                        logging.warning('PSU unavailable: %s', message)
                    error_before = message
                    sample = dict(connected=False, timestamp=time.time(), error=message)
                    atomic_json(CACHE_DIR / 'latest.json', sample)
                    self.publish(sample)
                wait = max(0.1, (self.interval if error_before is None else max(2, self.interval)) - (time.monotonic() - start))
                self.stop_event.wait(wait)
        finally:
            if fd is not None:
                os.close(fd)

