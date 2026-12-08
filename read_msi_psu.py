#!/usr/bin/env python3
"""Read MSI MPG Ai1300TS telemetry using Linux hidraw.

Identify with RTXLens's FA 51 handshake, then read captured 51 E0 telemetry
and RTXLens's 51 30 temperature / 51 40 fan RPM registers.
No fan control, OCP or firmware commands. Standard library only.
"""
import argparse
import datetime
import fcntl
import json
import math
import os
import pathlib
import select
import struct
import sys
import time

QUERY = b'\x51\xe0' + bytes(62)
HIDRAW_WRITE = b'\x00' + QUERY  # Linux unnumbered Output report prefix.
IDENTITY_QUERY = b'\xfa\x51' + bytes(62)
TEMPERATURE_QUERY = b'\x51\x30' + bytes(62)
FAN_QUERY = b'\x51\x40' + bytes(62)
READ_ONLY_QUERIES = (IDENTITY_QUERY, QUERY, TEMPERATURE_QUERY, FAN_QUERY)
DESCRIPTOR = bytes.fromhex('0600ff0901a1010901150026ff007508954081020901150026ff00750895409102c0')


def linear11(word):
    exponent = word >> 11
    if exponent & 0x10:
        exponent -= 32
    mantissa = word & 0x7ff
    if mantissa & 0x400:
        mantissa -= 2048
    return mantissa * 2.0 ** exponent


def connector_power_estimates(pin_currents):
    """Estimate each connector's watts from its six measured currents at 12 V.

    This is deliberately not a claimed PSU power-register measurement: the
    per-connector voltage has not been independently verified for this model.
    """
    if len(pin_currents) != 2 or any(len(pins) != 6 for pins in pin_currents):
        raise ValueError('Expected two connectors with six current readings each')
    if any(not math.isfinite(value) or value < 0 for pins in pin_currents for value in pins):
        raise ValueError('Invalid connector current; refusing to estimate power')
    return [sum(pins) * 12.0 for pins in pin_currents]


def decode(raw):
    if len(raw) != 64 or raw[:2] != b'\x51\xe0':
        raise ValueError('Expected exactly 64 bytes starting with 51 e0')
    if raw[2] == 0xfe and not any(raw[3:]):
        raise ValueError('PSU busy/rejected the query')
    word = lambda offset: int.from_bytes(raw[offset:offset + 2], 'little')
    power, efficiency = linear11(word(32)), linear11(word(34))
    temperature = word(36)
    if not (0 <= power <= 2000 and 0 <= efficiency <= 100 and 0 <= temperature <= 125):
        raise ValueError('Implausible E0 power/efficiency/temperature; preserve raw data for diagnosis')
    pins = [[linear11(word(8 + connector * 12 + pin * 2))
             for pin in range(6)] for connector in range(2)]
    return dict(output_power_w=power, temperature_c=temperature,
                efficiency_percent=efficiency,
                fan_raw_le=f'0x{word(38):04x}',
                fan_rpm_linear11=linear11(word(38)),
                fan_encoding_status='LINEAR11 candidate; spinning RPM not independently matched to a synchronized screenshot',
                rail_current_a=[linear11(word(i)) for i in (2, 4, 6)],
                gpu_pin_current_a=pins,
                connector_power_estimate_w=connector_power_estimates(pins),
                connector_power_voltage_v=12.0,
                connector_power_source='Estimated: sum of six measured pin currents × nominal 12 V')


def locate():
    devices = []
    for entry in sorted(pathlib.Path('/sys/class/hidraw').glob('hidraw*')):
        props = dict(line.split('=', 1) for line in (entry / 'device/uevent').read_text().splitlines() if '=' in line)
        if props.get('HID_ID', '').upper() == '0003:00000DB0:0000AA6F':
            devices.append(entry)
    if len(devices) != 1:
        raise RuntimeError(f'Expected exactly one 0db0:aa6f hidraw device; found {len(devices)}')
    entry = devices[0]
    if (entry / 'device/report_descriptor').read_bytes() != DESCRIPTOR:
        raise RuntimeError('Unexpected HID descriptor; refusing to send a query')
    return '/dev/' + entry.name


def open_device(node):
    try:
        fd = os.open(node, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        raise RuntimeError(f'{node}: device node is not visible in this execution environment') from None
    except PermissionError:
        raise RuntimeError(f'{node}: node exists but opening it was denied (EACCES); grant this user rw access on the host') from None
    try:
        info = bytearray(8)
        fcntl.ioctl(fd, 0x80084803, info, True)  # HIDIOCGRAWINFO, read-only.
        bus, vendor, product = struct.unpack('=IHH', info)
        if (bus, vendor, product) != (3, 0x0db0, 0xaa6f):
            raise RuntimeError('Opened device identity changed; refusing to send a query')
        return fd
    except BaseException:
        os.close(fd)
        raise


def exchange(fd, payload, timeout, *, verbose=True):
    if payload not in READ_ONLY_QUERIES:
        raise ValueError('Command is not in the fixed identification/telemetry allowlist')
    # Discard queued reports before the transaction; bound the drain.
    for _ in range(64):
        try:
            if not os.read(fd, 64):
                raise RuntimeError('Device disconnected while draining input')
        except BlockingIOError:
            break
    else:
        raise RuntimeError('Input queue remains busy; no query sent')
    packet = b'\x00' + payload
    if verbose:
        print('TX ' + packet.hex(' '), file=sys.stderr)
    if os.write(fd, packet) != 65:
        raise RuntimeError('Short hidraw write')
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], max(0, deadline - time.monotonic()))
        if not ready:
            break
        try:
            raw = os.read(fd, 64)
        except BlockingIOError:
            continue
        if not raw:
            raise RuntimeError('Device disconnected while awaiting reply')
        if verbose:
            print('RX ' + raw.hex(' '), file=sys.stderr)
        if len(raw) == 64 and raw[1] == 0xfe and not any(raw[2:]):
            raise RuntimeError('PSU rejected command (FE reply); identification handshake may be required')
        if raw[:2] == payload[:2]:
            if len(raw) != 64:
                raise ValueError('Truncated HID reply')
            if raw[2] == 0xfe and (payload == IDENTITY_QUERY or not any(raw[3:])):
                raise RuntimeError('PSU busy/rejected the query')
            return raw
    raise TimeoutError(f'No matching {payload[:2].hex(" ")} reply within {timeout:g} seconds')


def read_one(fd, timeout, *, verbose=True):
    transactions = []

    def query(payload):
        raw = exchange(fd, payload, timeout, verbose=verbose)
        transactions.append(dict(observed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                 request_hidraw_hex=(b'\x00' + payload).hex(), response_hex=raw.hex()))
        return raw

    # A fresh PSU session can answer an uninitialized E0 query with 00 FE.
    # FA 51 returns the model and enables subsequent reads; it sets no controls.
    identity = query(IDENTITY_QUERY)
    model = identity[2:].split(b'\x00', 1)[0].decode('ascii').strip()
    if model != 'MPG Ai1300TS':
        raise RuntimeError(f'Unexpected PSU model {model!r}; stopping before telemetry queries')
    raw = query(QUERY)
    values = decode(raw)
    temperature_raw = query(TEMPERATURE_QUERY)
    fan_raw = query(FAN_QUERY)
    temperature = linear11(int.from_bytes(temperature_raw[2:4], 'little'))
    rpm = linear11(int.from_bytes(fan_raw[2:4], 'little'))
    if not (0 <= temperature <= 125 and 0 <= rpm <= 10000):
        raise ValueError('Implausible independent temperature/fan RPM response')
    values.update(model=model, temperature_e0_c=values['temperature_c'],
                  temperature_c=temperature, temperature_source='51 30 LINEAR11',
                  fan_rpm=rpm, fan_source='51 40 LINEAR11',
                  fan_e0_matches_register=values['fan_rpm_linear11'] == rpm,
                  transactions=transactions)
    return raw, values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Locate/open/verify device only; send no query')
    parser.add_argument('--timeout', type=float, default=2, help='Reply timeout in seconds (default: 2)')
    args = parser.parse_args()
    if not 0 < args.timeout <= 30:
        parser.error('--timeout must be > 0 and <= 30')
    node = locate()
    print('Located 0db0:aa6f at ' + node, file=sys.stderr)
    fd = open_device(node)
    try:
        if args.check:
            print(json.dumps(dict(device=node, open='ok', identity='0db0:aa6f', query_sent=False)))
            return
        raw, values = read_one(fd, args.timeout)
        result = dict(source='live_hidraw', observed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                      device=node, request_hidraw_hex=HIDRAW_WRITE.hex(), response_hex=raw.hex(), **values)
        print(json.dumps(result, indent=2))
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        sys.exit(1)
