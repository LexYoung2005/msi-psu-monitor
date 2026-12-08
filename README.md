# MSI PSU Monitor for Linux

A native GTK desktop monitor for the **MSI MPG Ai1300TS PCIE5** power supply.
Live wattage in the GNOME panel, a dashboard inspired by MSI Center, and local history.

[简体中文](README.zh-CN.md) · [MIT license](LICENSE)

## Features

- PSU output power, efficiency, internal temperature and fan RPM.
- Two GPU connectors, each with six measured pin currents and a separate **estimated wattage** displayed above the connector.
- +12 V, +5 V and +3.3 V rail currents.
- Live power graph, seven-day output-energy history and 24-hour minute averages.
- Background operation, a live `332 W` panel label, application-menu entry and login autostart.
- Automatic reconnect and selectable 1/2/5-second refresh intervals.
- A strict identification/telemetry command allowlist. No fan control, OCP changes or firmware writes.

## Supported environment

Tested on Ubuntu 22.04, GNOME 42/X11 and Python 3.10, with VID:PID `0db0:aa6f`.
Other desktops with a StatusNotifier/AppIndicator host may work but have not been verified.
Ai1600TS and other MSI PSU models are **not claimed as supported**.

## Install

### Debian package (recommended on Ubuntu)

Download `msi-psu-monitor_1.1.0_all.deb` and `SHA256SUMS` from
[GitHub Releases](https://github.com/LexYoung2005/msi-psu-monitor/releases/latest).
The package includes the application launcher, login autostart and a device-specific
udev rule granting the active local desktop session access. No separate permission installer is required.

```bash
sha256sum --ignore-missing -c SHA256SUMS
sudo apt install ./msi-psu-monitor_1.1.0_all.deb
msi-psu-monitor
```

The Python package is architecture-independent (`all`); the supported desktop remains Ubuntu/GNOME.
To remove the package, use `sudo apt remove msi-psu-monitor`; per-user history is retained.
Existing source installs: disable their autostart and quit first. Rename the old per-user
`~/.local/share/applications/io.local.MsiPsuMonitor.desktop` entry and, if present,
`~/.config/autostart/msi-psu-monitor.desktop` so they do not override the system package's entries.

### Install from source

On Ubuntu/Debian, install the native dependencies:

```bash
sudo apt install python3 python3-gi python3-gi-cairo python3-cairo \
  gir1.2-gtk-3.0 libayatana-appindicator3-1 desktop-file-utils gnome-terminal
```

GNOME also needs an enabled AppIndicator extension; Ubuntu's default desktop includes one.
If yours does not, install `gnome-shell-extension-appindicator` and enable it through Extensions.

```bash
git clone https://github.com/LexYoung2005/msi-psu-monitor.git
cd msi-psu-monitor
python3 install_monitor.py
sudo python3 install_device_access.py --uid "$(id -u)"
```

Run the main installer **as your desktop user**, not with sudo. It installs to
`~/.local/share/msi-psu-monitor/app`, adds **MSI PSU Monitor** to the application list,
and enables background startup when you next log into the desktop.
The separate root installer grants only that UID access to this particular USB PSU via a udev rule.

Open the app from the application list, or run:

```bash
python3 ~/.local/share/msi-psu-monitor/app/msi_psu_monitor.py
```

Closing the window hides it; sampling and the panel label continue. Use the panel menu's **退出监控** to quit.
The current interface is Chinese, with English metric labels. Settings include the autostart switch.

## Reading values correctly

**Overall output power** is read directly from the PSU's E0 report.
**Per-connector wattage is an estimate:** the sum of that connector's six measured pin currents multiplied by **nominal 12 V**.
It is displayed with `≈` and a visible estimate label. The per-connector voltage has not been independently verified.
The two connector estimates do not include CPU, motherboard or other rail loads and therefore need not add up to total PSU output.

Energy is integrated from valid, continuous **DC output** readings after installation; it is not wall-socket AC energy or a PSU lifetime counter.
Disconnected intervals are not extrapolated. Daily buckets currently use Asia/Shanghai time.

## CLI / protocol

The standard-library-only reader also works without GTK:

```bash
python3 read_msi_psu.py --check  # locate, open and check identity; no query sent
python3 read_msi_psu.py          # one sample as JSON; wire trace goes to stderr
```

The session starts with `FA 51` identification, followed by `51 E0` telemetry,
`51 30` temperature and `51 40` fan RPM. The script validates the descriptor and opened VID:PID.
Each USB report is 64 bytes; Linux hidraw writes include the leading zero Report ID byte, for 65 bytes total.
An E0-only query before the handshake can return `00 FE`.
See [protocol notes](docs/PROTOCOL.md) for offsets, sources and the E0 fan caveat.

## Data and removal

- History: `~/.local/share/msi-psu-monitor/telemetry.sqlite3`
- Latest sample / rotating log: `~/.cache/msi-psu-monitor/`
- Settings: `~/.config/msi-psu-monitor/settings.json`
- Autostart: `~/.config/autostart/msi-psu-monitor.desktop`
- Device rule: `/etc/udev/rules.d/70-msi-ai1300ts-monitor.rules`

To uninstall, disable autostart in Settings and quit the app. Remove its installed `app` directory and
`~/.local/share/applications/io.local.MsiPsuMonitor.desktop`. History may be kept separately.
To revoke persistent hardware access, remove the device rule with administrator privileges and reload udev rules.

## Tests

```bash
python3 -m unittest discover -v
```

Tests run without a USB device or display. They cover energy integration, midnight boundaries, clock changes,
disconnects, connector isolation and rejection of control commands. Capture validation additionally used 201 E0
request/reply pairs from the upstream issue; the original archives are not redistributed here.

## Build a release

```bash
python3 scripts/build_deb.py
```

Requires `dpkg-deb`, provided by `dpkg` on Ubuntu/Debian. This creates the `.deb`,
a clean source archive and `SHA256SUMS` in `dist/`, without installing anything or requiring root.
Set `SOURCE_DATE_EPOCH` to a fixed Unix timestamp for reproducible release artifacts.

## Credits and license

[RTXLens](https://github.com/Codeh4ck/RTXLens) and
[LibreHardwareMonitor issue #2647](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/issues/2647)
provided protocol references. Third-party source snapshots, screenshots and captures are not included.
This is an independent project, not an official MSI application. MSI names belong to their respective owners.
Project code: [MIT](LICENSE).
