"""Conservative telemetry readers. No proprietary VUEROID decoding is claimed."""
import csv
import math
import re
import struct
from dataclasses import dataclass
from bisect import bisect_right

@dataclass
class Point:
    seconds: float
    latitude: float
    longitude: float
    speed_kmh: float | None = None

def validate(p):
    values = [p.seconds, p.latitude, p.longitude]
    if not all(math.isfinite(v) for v in values) or p.seconds < 0:
        raise ValueError('Times must be finite and nonnegative.')
    if not -90 <= p.latitude <= 90 or not -180 <= p.longitude <= 180:
        raise ValueError('Coordinates are outside geographic bounds.')
    if p.speed_kmh is not None and (not math.isfinite(p.speed_kmh) or p.speed_kmh < 0):
        raise ValueError('Speed must be finite and nonnegative.')
    return p

def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        rows = csv.DictReader(f)
        if not {'seconds', 'latitude', 'longitude'} <= set(rows.fieldnames or []):
            raise ValueError('Required columns: seconds,latitude,longitude. Optional: speed_kmh.')
        result = []
        for row in rows:
            p = validate(Point(float(row['seconds']), float(row['latitude']), float(row['longitude']),
                               float(row['speed_kmh']) if row.get('speed_kmh', '').strip() else None))
            if result and p.seconds <= result[-1].seconds:
                raise ValueError('CSV times must be strictly increasing.')
            result.append(p)
        if not result:
            raise ValueError('CSV contains no points.')
        return result

def lookup(points, seconds, offset=0):
    """Hold the latest sample for at most 2 seconds; never fill long GPS gaps."""
    t = seconds - offset
    i = bisect_right([p.seconds for p in points], t) - 1
    if i < 0 or t - points[i].seconds > 2:
        return None
    return points[i]

def parse_rmc(raw):
    body, checksum = raw[1:].split(b'*', 1)
    actual = 0
    for byte in body:
        actual ^= byte
    if actual != int(checksum[:2], 16):
        return None
    f = body.decode('ascii').split(',')
    if len(f) < 10 or f[2] != 'A':
        return None
    def coord(v, direction, degree_digits):
        if direction not in ('N', 'S', 'E', 'W'):
            raise ValueError('Invalid hemisphere')
        minutes = float(v[degree_digits:])
        if not 0 <= minutes < 60:
            raise ValueError('Invalid minutes')
        return (float(v[:degree_digits]) + minutes / 60) * (-1 if direction in ('S', 'W') else 1)
    from datetime import datetime
    stamp = datetime.strptime(f[9] + f[1].split('.')[0], '%d%m%y%H%M%S')
    timestamp = stamp.toordinal() * 86400 + stamp.hour * 3600 + stamp.minute * 60 + stamp.second
    if '.' in f[1]:
        timestamp += float('0.' + f[1].split('.')[1])
    p = Point(0, coord(f[3], f[4], 2), coord(f[5], f[6], 3), float(f[7]) * 1.852 if f[7] else None)
    return timestamp, validate(p)

def scan_nmea(path):
    pattern = re.compile(rb'\$(?:GP|GN)RMC,[\x20-\x7e]{1,150}?\*[0-9A-Fa-f]{2}')
    found, first, last, tail = [], None, None, b''
    with open(path, 'rb') as f:
        f.seek(0,2); length=f.tell(); f.seek(0); head=f.read(8)
        regions=[]
        if head[4:8]==b'ftyp':
            pos=0
            while pos+8<=length:
                f.seek(pos); size,kind=struct.unpack('>I4s',f.read(8)); header=8
                if size==1:
                    raw=f.read(8)
                    if len(raw)!=8:break
                    size=struct.unpack('>Q',raw)[0];header=16
                if size==0:size=length-pos
                if size<header or pos+size>length:break
                # Free-space padding can contain old, unrelated recordings.
                if kind not in (b'free',b'skip',b'ftyp'):regions.append((pos+header,size-header))
                pos+=size
        else:
            regions=[(0,length)]
        for start,size in regions:
            f.seek(start); remaining=size;tail=b''
            while remaining:
                chunk = f.read(min(1024 * 1024,remaining));remaining-=len(chunk)
                if not chunk:break
                data = tail + chunk
                for match in pattern.finditer(data):
                    try:
                        parsed = parse_rmc(match.group())
                        if parsed is None:continue
                        stamp, p = parsed
                        if first is None:first = stamp
                        if last is not None and stamp <= last:continue
                        p.seconds = stamp - first
                        found.append(p);last = stamp
                    except (ValueError, IndexError, UnicodeError):
                        continue
                tail = data[-200:]
    return found

def write_csv(path, points, start=0, end=float('inf'), offset=0):
    with open(path, 'w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['seconds', 'latitude', 'longitude', 'speed_kmh'])
        for p in points:
            t = p.seconds + offset
            if start <= t < end:
                writer.writerow([round(t-start, 6), p.latitude, p.longitude,
                                 '' if p.speed_kmh is None else p.speed_kmh])
