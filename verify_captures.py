#!/usr/bin/env python3
"""Extract MSI E0 transactions from the two original USBPcap pcapng files.

Standard library only. Offline: never opens a HID device.
"""
import collections
import hashlib
import json
import pathlib
import struct


def packets(path):
    data = path.read_bytes()
    pos = frame = 0
    linktypes = []
    while pos < len(data):
        kind, size = struct.unpack_from('<II', data, pos)
        if size < 12 or pos + size > len(data):
            raise ValueError('Invalid pcapng block')
        assert struct.unpack_from('<I', data, pos + size - 4)[0] == size
        body = data[pos + 8:pos + size - 4]
        pos += size
        if kind == 0x0A0D0D0A:
            assert body[:4] == b'\x4d\x3c\x2b\x1a', 'Only little-endian captures supported'
        elif kind == 1:
            linktypes.append(struct.unpack_from('<H', body)[0])
        elif kind == 6:
            frame += 1
            interface, hi, lo, captured, original = struct.unpack_from('<IIIII', body)
            assert linktypes[interface] == 249, 'Expected USBPcap LINKTYPE 249'
            packet = body[20:20 + captured]
            assert captured == original == len(packet), 'Truncated USB packet'
            header, irp, status, function, info, bus, device, endpoint, transfer, length = struct.unpack_from('<HQIHBHHBBI', packet)
            payload = packet[header:]
            assert len(payload) == length
            yield dict(frame=frame, timestamp_us=(hi << 32) | lo, status=status,
                       function=function, info=info, bus=bus, device=device,
                       endpoint=endpoint, transfer=transfer, payload=payload)


def analyze(path):
    from read_msi_psu import QUERY, decode
    device = None
    queries, replies, transactions = [], [], []
    pending = None
    for p in packets(path):
        raw = p.pop('payload')
        if (len(raw) == 18 and raw[:2] == b'\x12\x01'
                and raw[8:12] == b'\xb0\x0d\x6f\xaa'):
            device = (p['bus'], p['device'])
        if device is None or (p['bus'], p['device']) != device:
            continue
        if p['transfer'] != 1 or raw[:2] != b'\x51\xe0':
            continue
        assert p['status'] == 0 and p['function'] == 9
        p['hex'] = raw.hex()
        if p['endpoint'] == 0x02 and p['info'] == 0:
            assert raw == QUERY, 'Unexpected E0 request payload'
            assert pending is None, 'Overlapping E0 requests'
            pending = p
            queries.append(p)
        elif p['endpoint'] == 0x81 and p['info'] == 1:
            assert pending is not None, 'Unpaired E0 response'
            p['decoded'] = decode(raw)
            replies.append(p)
            transactions.append(dict(request=pending, response=p,
                                     latency_us=p['timestamp_us'] - pending['timestamp_us']))
            pending = None
    assert pending is None and len(queries) == len(replies) > 0
    return dict(file=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                bus_device=device, query_count=len(queries), response_count=len(replies),
                fan_raw_counts=dict(collections.Counter(r['decoded']['fan_raw_le'] for r in replies)),
                transactions=transactions)


def main():
    from read_msi_psu import decode
    results = [analyze(p) for p in sorted(pathlib.Path('captures').glob('*/*.pcapng'))]
    assert [r['query_count'] for r in results] == [75, 126]
    first = results[0]['transactions'][0]['response']['decoded']
    assert first['output_power_w'] == 204 and first['temperature_c'] == 56
    assert first['fan_raw_le'] == '0x1000' and first['fan_rpm_linear11'] == 0
    # Capture 2 frame 4511 agrees with the attached dashboard for power,
    # efficiency, temperature, and all three rail currents. The fan screenshot
    # is not synchronized; do not use its 448 RPM as a paired measurement.
    sample = next(t['response']['decoded'] for t in results[1]['transactions']
                  if t['response']['frame'] == 4511)
    assert sample['output_power_w'] == 236
    assert sample['efficiency_percent'] == 90
    assert sample['temperature_c'] == 50
    assert sample['rail_current_a'] == [17.25, 5.0625, 0.9375]
    assert sample['fan_raw_le'] == '0x1060' and sample['fan_rpm_linear11'] == 384
    # The issue's literal sample is different from its screenshot values.
    issue = bytes.fromhex('51e041f063e013e000e000e000e000e000e000e000e000e000e000e000e000e07308c0ea3400001006d384caaac9000000000000000000000000000000000000')
    parsed = decode(issue)
    assert parsed['output_power_w'] == 230 and parsed['temperature_c'] == 52
    assert parsed['efficiency_percent'] == 88
    assert parsed['fan_rpm_linear11'] == 0
    output = dict(captures=results, issue_literal_sample=parsed)
    pathlib.Path('capture_verification.json').write_text(json.dumps(output, indent=2) + '\n')
    for r in results:
        print(r['file'], 'queries/replies', r['query_count'], r['response_count'], 'fan words', r['fan_raw_counts'])
    print('PASS: 201 complete E0 request/response pairs; fixed request, offsets and sample decodes verified.')
    print('These are offline capture results, not live hardware telemetry.')


if __name__ == '__main__':
    main()
