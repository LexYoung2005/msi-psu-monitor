# Read-only protocol notes

Target: MSI MPG Ai1300TS PCIE5, USB `0db0:aa6f`, `hid-generic`, unnumbered 64-byte Input/Output reports.
Linux writes prepend the zero Report ID byte; reads are exactly 64 on-wire bytes without this prefix.

## Initialization and queries

Each row below is the start of a 64-byte packet, zero-padded to the end.
Linux `write()` sends an additional leading `00`, for 65 bytes total.

| Purpose | Packet prefix | Source |
| --- | --- | --- |
| Product identification / initialization | `fa 51` | RTXLens; verified live |
| Telemetry | `51 e0` | Both original USBPcap captures; verified live |
| Temperature | `51 30` | RTXLens; verified live |
| Fan RPM | `51 40` | RTXLens; verified live |

The handshake response contains the ASCII model, `MPG Ai1300TS`, starting at byte 2.
Do not omit initialization: a fresh uninitialized session returned `00 fe` on this device.
All four complete packets are fixed in `read_msi_psu.py`. No arbitrary register/command option is exposed.

## E0 layout

All offsets are zero-based from the on-wire `51`, not from Linux's added prefix.

| Bytes | Value | Encoding |
| --- | --- | --- |
| 2–7 | +12 V / +5 V / +3.3 V currents | Three little-endian LINEAR11 words, amperes |
| 8–19 | Connector 1, pins 1–6 | Six little-endian LINEAR11 words, amperes |
| 20–31 | Connector 2, pins 1–6 | Six little-endian LINEAR11 words, amperes |
| 32–33 | Total output power | Little-endian LINEAR11, watts |
| 34–35 | Efficiency | Little-endian LINEAR11, percent |
| 36–37 | Temperature | Little-endian uint16, °C; independently compared with `51 30` |
| 38–39 | Candidate fan field | Preserve raw word; LINEAR11 interpretation checked for stopped fan |

LINEAR11 uses a signed 5-bit exponent and signed 11-bit mantissa: `mantissa × 2**exponent`.
The separate `51 30` and `51 40` readings use the word at bytes 2–3 and are the authoritative live temperature / fan outputs.
The stopped-fan word `00 10` is `0x1000`: LINEAR11 gives zero, not 4096 RPM.
Spinning E0 fan values have not been paired with a synchronized screenshot; the application uses `51 40` instead.

The issue's literal E0 example decodes to 230 W, 88%, 52°C, rather than the different values in its adjacent screenshot.
Capture 2 frame 4511 decodes to 236 W, 90%, 50°C and rail currents 17.25 / 5.0625 / 0.9375 A,
agreeing with the second dashboard screenshot after rounding.
Bytes 40 onward are not exposed as energy or lifetime counters.

## Connector power

There is no independently verified per-connector voltage in this implementation.
The displayed estimate is `12.0 × sum(six measured pin currents)` for that connector only.
It is not a division of the total PSU power and is not an independently read power register.

## References and optional capture reproduction

- [LibreHardwareMonitor #2647](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/issues/2647)
- [Capture 1](https://github.com/user-attachments/files/35388794/msi_ai1300ts3.zip)
- [Capture 2](https://github.com/user-attachments/files/35399979/msi_ai1300ts_capture2.zip)
- [RTXLens protocol at the reviewed commit](https://github.com/Codeh4ck/RTXLens/blob/55c7ab9636e8d761233458d1f73c0f86ae46eba6/src/Plugins/Msi/Plugin/Protocol/MsiProtocol.cs)
- [RTXLens reader at the reviewed commit](https://github.com/Codeh4ck/RTXLens/blob/55c7ab9636e8d761233458d1f73c0f86ae46eba6/src/Plugins/Msi/Plugin/Device/MsiPsuReader.cs)

The independent Python implementation uses protocol observations; no upstream source files or archives are bundled.
To reproduce the optional 201-pair validation, download and unpack the original archives under
`captures/msi_ai1300ts3/` and `captures/msi_ai1300ts_capture2/`, then run `python3 verify_captures.py`.
The standard unit tests do not require these archives.
