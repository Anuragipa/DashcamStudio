import csv
import os
import tempfile
import unittest
import struct
from pathlib import Path
from telemetry import Point, lookup, parse_rmc, scan_nmea, read_csv, write_csv
from vueroid import decode_record, read_vueroid

class TelemetryTests(unittest.TestCase):
    def test_csv_validation_and_gaps(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'track.csv'
            write_csv(path,[Point(0,25,55,10),Point(5,25.01,55.01,None)])
            points=read_csv(path)
            self.assertEqual(lookup(points,1).speed_kmh,10)
            self.assertIsNone(lookup(points,3))
            self.assertIsNone(lookup(points,0,offset=1))
            self.assertIsNone(lookup(points,5).speed_kmh)
            path.write_text('seconds,latitude,longitude\n0,95,55\n')
            with self.assertRaises(ValueError): read_csv(path)
    def test_rmc_checksum_and_scan(self):
        sentence=b'$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A'
        stamp,p=parse_rmc(sentence)
        self.assertAlmostEqual(p.latitude,48.1173)
        self.assertAlmostEqual(p.speed_kmh,41.4848)
        self.assertIsNone(parse_rmc(sentence[:-2]+b'00'))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'binary.mp4'
            path.write_bytes(b'\x00'*(1024*1024-25)+sentence+b'\x00')
            self.assertEqual(len(scan_nmea(path)),1)
    def test_trimmed_sidecar(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'track.csv'
            write_csv(path,[Point(0,25,55),Point(1,25,55),Point(2,25,55)],start=1,end=3,offset=1)
            self.assertEqual([p.seconds for p in read_csv(path)],[0,1])

    def test_unused_mp4_padding_is_ignored(self):
        def box(kind,payload):return struct.pack('>I4s',len(payload)+8,kind)+payload
        sentence=b'$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A'
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'padded.mp4'
            path.write_bytes(box(b'ftyp',b'mp41')+box(b'mdat',b'abc')+box(b'free',sentence))
            self.assertEqual(scan_nmea(path),[])

    def test_s1_records_and_timing_tables(self):
        def box(kind,payload):return struct.pack('>I4s',len(payload)+8,kind)+payload
        def record(speed,lat,lon,stamp):
            return bytes(40)+struct.pack('<fffHHfffI',.6,0,.3,5,65,speed,lat,lon,stamp)
        raw=record(61,1030.0,2030.0,1700000000)
        point,stamp=decode_record(raw,25)
        self.assertAlmostEqual(point.latitude,10.5)
        self.assertEqual(point.speed_kmh,61)
        front=bytearray(record(85,1045.0,2045.0,1700000010))
        struct.pack_into('<H',front,54,0x40)
        point,stamp=decode_record(bytes(front),0)
        self.assertEqual(point.speed_kmh,85)
        self.assertAlmostEqual(point.latitude,10.75)
        struct.pack_into('<H',front,54,0x43)
        self.assertIsNone(decode_record(bytes(front),0))
        self.assertIsNone(decode_record(bytes(72),0))
        self.assertIsNone(decode_record(record(-1,2500,5500,1700000000),0))
        ftyp=box(b'ftyp',b'mp41');brand=box(b'free',b'VUEROID\x00S1-4K\x00V1.6.0')
        media=box(b'mdat',raw+record(62,1030.0,2030.0,1700000001))
        offset=len(ftyp)+len(brand)+8
        tables=box(b'stsd',bytes(4)+struct.pack('>I',1)+box(b'mp4s',bytes(8)))
        tables+=box(b'stsz',bytes(4)+struct.pack('>II',72,2))
        tables+=box(b'stsc',bytes(4)+struct.pack('>IIII',1,1,1,1))
        tables+=box(b'stco',bytes(4)+struct.pack('>III',2,offset,offset+72))
        tables+=box(b'stts',bytes(4)+struct.pack('>III',1,2,1000))
        mdhd=box(b'mdhd',bytes(12)+struct.pack('>II',1000,2000)+bytes(4))
        hdlr=box(b'hdlr',bytes(8)+b'tvxt'+bytes(12)+b'TXET\x00')
        track=box(b'mdia',mdhd+hdlr+box(b'minf',box(b'stbl',tables)))
        moov=box(b'moov',box(b'trak',track))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'s1.mp4';path.write_bytes(ftyp+brand+media+moov)
            points=read_vueroid(path)
            self.assertEqual([p.seconds for p in points],[0,1])
            self.assertEqual([p.speed_kmh for p in points],[61,62])
            path.write_bytes(ftyp+box(b'free',b'OTHER CAMERA')+media+moov)
            self.assertEqual(read_vueroid(path),[])

if __name__=='__main__': unittest.main()
