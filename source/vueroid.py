"""Sample-verified S1-4K V1.6.0 TXET reader, not a universal camera decoder.

Reads sample offsets and presentation times from MP4 tables. Never searches
unused disk padding, which can contain remnants of unrelated recordings.
"""
import math
import struct
from pathlib import Path
from telemetry import Point, validate

def boxes(data, start=0, end=None):
    end = len(data) if end is None else end
    while start+8 <= end:
        size, kind = struct.unpack_from('>I4s', data, start)
        header = 8
        if size == 1:
            if start+16 > end: raise ValueError('Truncated MP4 box')
            size = struct.unpack_from('>Q', data, start+8)[0]; header = 16
        if size == 0: size = end-start
        if size < header or start+size > end: raise ValueError('Invalid MP4 box size')
        yield kind, data[start+header:start+size]
        start += size

def child(data, name):
    return next((payload for kind,payload in boxes(data) if kind == name), None)

def table(data, width):
    if data is None or len(data)<8: raise ValueError('Missing MP4 sample table')
    count=struct.unpack_from('>I',data,4)[0]
    if count>1000000 or len(data)!=8+count*width*4: raise ValueError('Invalid MP4 sample table')
    return [struct.unpack_from('>'+'I'*width,data,8+i*width*4) for i in range(count)]

def decode_record(raw, seconds):
    if len(raw)!=72: return None
    # Observed flags: 0x40 on front footage; 0x41/0x42 on both samples.
    # These are not treated as an ASCII GPS-validity indicator. All records
    # still require valid coordinates, speed, clock and MP4 sample timing.
    if not 3 <= struct.unpack_from('<H',raw,52)[0] <= 64 or raw[54:56] not in (b'@\x00',b'A\x00',b'B\x00'):
        return None
    speed, lat, lon, stamp=struct.unpack_from('<fffI',raw,56)
    if not all(math.isfinite(v) for v in (speed,lat,lon)) or not 0<=speed<=400:
        return None
    if not 946684800<=stamp<=4102444800: return None
    def degrees(value):
        v=abs(value); whole=int(v//100); minutes=v-whole*100
        if minutes>=60: raise ValueError('Invalid degrees/minutes')
        return (whole+minutes/60)*(-1 if value<0 else 1)
    try:
        point=validate(Point(seconds,degrees(lat),degrees(lon),speed))
        if point.latitude==0 and point.longitude==0:return None
        return point,stamp
    except ValueError:
        return None

def read_vueroid(path):
    path=Path(path); length=path.stat().st_size
    moov=None; media=[]; branded=False
    with path.open('rb') as f:
        pos=0
        while pos+8<=length:
            f.seek(pos); size,kind=struct.unpack('>I4s',f.read(8)); header=8
            if size==1:
                size=struct.unpack('>Q',f.read(8))[0];header=16
            if size==0:size=length-pos
            if size<header or pos+size>length: raise ValueError('Invalid top-level MP4 box')
            if kind==b'moov':
                if size>16*1024*1024: raise ValueError('MP4 metadata exceeds supported size')
                moov=f.read(size-header)
            if kind==b'mdat':media.append((pos+header,pos+size))
            if kind==b'free' and pos<4096 and size<4096:
                header_data=f.read(size-header)
                branded |= b'VUEROID' in header_data and b'S1-4K' in header_data
            pos+=size
        if not moov or not branded:return []
        for kind,track in boxes(moov):
            if kind!=b'trak':continue
            mdia=child(track,b'mdia')
            if mdia is None:continue
            hdlr=child(mdia,b'hdlr')
            if hdlr is None or hdlr[8:12]!=b'tvxt' or b'TXET' not in hdlr:continue
            if child(track,b'edts') is not None:
                raise ValueError('S1 track edit lists are not supported; import CSV instead')
            mdhd=child(mdia,b'mdhd')
            if mdhd is None or mdhd[0]!=0:raise ValueError('Unsupported S1 timescale layout')
            timescale=struct.unpack_from('>I',mdhd,12)[0]
            if not timescale:raise ValueError('Invalid S1 timescale')
            minf=child(mdia,b'minf');stbl=child(minf,b'stbl') if minf else None
            if stbl is None:raise ValueError('Missing S1 sample table')
            stsd=child(stbl,b'stsd');stsz=child(stbl,b'stsz')
            if stsd is None or stsd[12:16]!=b'mp4s' or stsz is None:return []
            fixed,count=struct.unpack_from('>II',stsz,4)
            if fixed!=72 or not 0<count<=1000000:return []
            mapping=table(child(stbl,b'stsc'),3)
            if mapping!=[(1,1,1)]:raise ValueError('Unsupported S1 chunk mapping')
            offsets=table(child(stbl,b'stco'),1)
            timings=table(child(stbl,b'stts'),2)
            if len(offsets)!=count or sum(n for n,d in timings)!=count:
                raise ValueError('Inconsistent S1 sample tables')
            points=[];index=0;ticks=0;anchor=None
            for n,delta in timings:
                if delta==0:raise ValueError('Zero S1 sample duration')
                for _ in range(n):
                    offset=offsets[index][0];seconds=ticks/timescale
                    if not any(a<=offset and offset+72<=b for a,b in media):
                        raise ValueError('S1 sample outside media data')
                    f.seek(offset);result=decode_record(f.read(72),seconds)
                    if result:
                        p,stamp=result
                        if anchor is None:anchor=stamp-seconds
                        if abs(stamp-seconds-anchor)>2:
                            raise ValueError('S1 GPS clock disagrees with sample timing')
                        points.append(p)
                    ticks+=delta;index+=1
            return points
    return []
