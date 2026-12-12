#!/usr/bin/env python3
import binascii
from pathlib import Path
import random
import struct
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from vibe3d import *
from serial_demo import cube, clip_polygon

class ProtocolTests(unittest.TestCase):
    def test_roundtrip(self):
        rng=random.Random(741)
        for size in range(257):
            for payload in (bytes(size),bytes([255])*size,bytes(rng.randrange(256) for _ in range(size))):
                packet=encode_packet(0x11,size,payload)
                self.assertLessEqual(len(packet),267)
                self.assertEqual(decode_packet(packet),(0x11,size,payload))
        for data in (bytes(range(256))*3,b'\0',b'\xff'*254,b'\xff'*255,b'\xff'*508):
            self.assertEqual(cobs_decode(cobs_encode(data)),data)
    def test_reject_bad_packets(self):
        for packet in (b'',b'\0',b'\xff\x01',b'\x02\0'):
            with self.assertRaises(ValueError): decode_packet(packet)
        raw=bytearray(cobs_decode(encode_packet(1,2)[:-1])); raw[0]=2
        with self.assertRaises(ValueError): decode_packet(cobs_encode(raw))
        with self.assertRaises(ValueError): encode_packet(1,0,bytes(257))
    def test_cube_full_cycle(self):
        previous=None
        for frame in range(512):
            records=pack_triangles(cube(frame/59.94006))
            self.assertGreater(len(records),0)
            self.assertLessEqual(len(records),12)
            self.assertNotEqual(records,previous)
            previous=records
            for record in records:
                self.assertEqual(len(record),50)
                p=[struct.unpack_from('<hhIII',record,2+16*i) for i in range(3)]
                for x,y,q,u,v in p:
                    self.assertTrue(0<=x<=11520 and 0<=y<=7680 and 4<=q<=262143 and 0<=u<=q and 0<=v<=q)
                self.assertGreaterEqual((p[1][0]-p[0][0])*(p[2][1]-p[0][1])-(p[2][0]-p[0][0])*(p[1][1]-p[0][1]),0)
    def test_cube_gradients_between_frames(self):
        # Wall-clock animation can hit poses between the old 512 sampled angles.
        for step in range(51200):
            for record in pack_triangles(cube(step/(100*59.94006))):
                self.assert_record_gradients_fit(record)

    def assert_record_gradients_fit(self, record):
        points=[struct.unpack_from('<hhIII',record,2+16*i) for i in range(3)]
        (x0,y0),(x1,y1),(x2,y2)=[p[:2] for p in points]
        area=(x1-x0)*(y2-y0)-(x2-x0)*(y1-y0)
        if area<16:
            return
        for column in range(2,5):
            values=[p[column] for p in points]
            for n in ((values[1]-values[0])*(y2-y0)-(values[2]-values[0])*(y1-y0),
                      (x1-x0)*(values[2]-values[0])-(x2-x0)*(values[1]-values[0])):
                g=(abs(n)*65536//area)*(-1 if n<0 else 1)
                self.assertTrue(-(1<<31)<=g<(1<<31),(area,g))

    def test_gradient_rescaling_is_scene_wide(self):
        triangles=cube(.0915914999084085)
        records=pack_triangles(triangles)
        self.assertEqual(len(records),len(triangles))
        low,high=0.,float('inf')
        for triangle,record in zip(triangles,records):
            self.assert_record_gradients_fit(record)
            sources={(round(v.x*16),round(v.y*16)):v for v in triangle.vertices}
            for i in range(3):
                x,y,q,uq,vq=struct.unpack_from('<hhIII',record,2+16*i)
                v=sources[x,y]
                low=max(low,(q-.5)/v.inv_z)
                high=min(high,(q+.5)/v.inv_z)
        self.assertLessEqual(low,high)
        self.assertLess(high,262144.)

    def test_invalid_vertices(self):
        for vertex in (Vertex(-1,0,.2,0,0),Vertex(0,0,0,0,0),Vertex(float('nan'),0,.2,0,0)):
            with self.assertRaises(ValueError): pack_triangles([Triangle((vertex,)*3)])
        with self.assertRaises(ValueError): pack_triangles([Triangle((Vertex(0,0,.2,0,0),)*3,3)])
    def test_common_depth_scale(self):
        records=pack_triangles([Triangle((Vertex(0,0,1,0,0),Vertex(100,0,.5,1,0),Vertex(0,100,.25,0,1)))])
        depths=[struct.unpack_from('<I',records[0],6+16*i)[0] for i in range(3)]
        self.assertEqual(depths,[262143,131072,65536])
    def test_clipping(self):
        polygon=clip_polygon([(-1,0),(1,0),(1,1)],lambda p:p[0])
        self.assertTrue(all(x>=0 for x,y in polygon))
        self.assertEqual(len(polygon),4)
    def test_retry_uses_identical_sequence(self):
        class FakeSerial:
            port='test'
            def __init__(self): self.writes=[]; self.buffer=bytearray()
            def write(self,data):
                self.writes.append(data)
                op,seq,payload=decode_packet(data[1:])
                if len(self.writes)==2: self.buffer.extend(encode_packet(op|0x80,seq,b'\0'))
            def read(self,count):
                if not self.buffer: return b''
                value=bytes(self.buffer[:count]); del self.buffer[:count]; return value
        client=Client.__new__(Client)
        client.serial=FakeSerial(); client.sequence=123; client.timeout=.001; client.retries=3
        self.assertEqual(client.command(HELLO),b'\0')
        self.assertEqual(client.serial.writes[0],client.serial.writes[1])
        self.assertEqual(client.sequence,124)

if __name__=='__main__': unittest.main()
