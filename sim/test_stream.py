#!/usr/bin/env python3
"""Lossless frame protocol, recovery, and process preparation regression tests."""
from pathlib import Path
import concurrent.futures
import dataclasses
import multiprocessing
import random
import struct
import sys
import unittest
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from frame_codec import *
from vibe3d import *
from slug_demo import Slug, prepare_frame, _init_prepare_worker, _prepare_process_frame

class StreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.slug=Slug()

    def test_patch_masks_runs_and_truncation(self):
        rng=random.Random(938)
        for size in (96,480):
            for density in (0,.05,.5,1):
                for _ in range(10):
                    base=rng.randbytes(size)
                    target=bytes(b^rng.randrange(256) if rng.random()<density else b for b in base)
                    patch=patch_words(target,base)
                    result,end=unpatch_words(patch,0,base)
                    self.assertEqual((result,end),(target,len(patch)))
                    with self.assertRaises(ValueError): unpatch_words(patch[:-1],0,base)
            for bad in (b'\0\0',b'\0\x09',b'\0\xff'):
                with self.assertRaises(ValueError): unpatch_words(bad,0,bytes(size))

    def test_lossless_orbit_and_reordered_sources(self):
        base=None
        for i in range(36):
            scene=prepare_frame(self.slug,i/60,44,.65).scene
            if i%2: scene=dataclasses.replace(scene,records=scene.records[::-1],cache_keys=scene.cache_keys[::-1])
            transfer=prepare_transfer(scene,base,65520+i&65535)
            got=decode_transfer(transfer_payload(transfer),base,65520+i&65535)
            self.assertEqual(got,(scene.records,bins_image(scene),scene.background,(65521+i)&65535))
            base=scene
        self.assertLess(len(transfer_payload(transfer)),4000)

    def test_sources_and_generations(self):
        a=prepare_frame(self.slug,0,44,.65).scene
        b=prepare_frame(self.slug,.1,44,.65).scene
        p=transfer_payload(prepare_transfer(b,a,7))
        self.assertEqual(decode_transfer(p,a,7)[0],b.records)
        for generation in (6,8):
            with self.assertRaises(ValueError): decode_transfer(p,a,generation)
        for bad in (p[:8]+b'\x7f'+p[9:],p+b'\0',p[:-1],p[:6]+b'\0\0'+p[8:]):
            with self.assertRaises(ValueError): decode_transfer(bad,a,7)
        empty=prepare_scene([])
        self.assertEqual(decode_transfer(transfer_payload(prepare_transfer(empty,None,65535)),None,65535),((),bytes(480),0,0))

    def test_bin_packets_use_offsets_and_require_complete_coverage(self):
        scene=prepare_frame(self.slug,0,44,.65).scene
        self.assertEqual(bins_image(dataclasses.replace(scene,bins=scene.bins[::-1])),bins_image(scene))
        for packets in (scene.bins[:1],scene.bins+(scene.bins[0],),(b'\0\x01\0',),()):
            with self.assertRaises(ValueError): bins_image(dataclasses.replace(scene,bins=packets))

    def test_long_packet_only_for_frame(self):
        p=bytes(range(256))*32
        self.assertEqual(decode_packet(encode_packet(FRAME_STREAM,65535,p)),(FRAME_STREAM,65535,p))
        for op in (DRAW_PREPARED,FRAME_STREAM|128):
            with self.assertRaises(ValueError): encode_packet(op,1,p)
        with self.assertRaises(ValueError): encode_packet(FRAME_STREAM,1,p+b'0')

    def client(self):
        c=Client.__new__(Client);c.transport='auto';c._features=255
        c._stream_scene=None;c._stream_generation=8;c.capabilities={'baud':BAUD}
        return c

    def test_negotiate_commit_and_recover(self):
        c=self.client();s=prepare_frame(self.slug,0,44,.65).scene
        c.command=Mock(return_value=b'\0'+struct.pack('<HHH',9,1400,300))
        self.assertEqual(c.present_prepared(s)['generation'],9)
        self.assertIs(c._stream_scene,s)
        self.assertEqual(c.command.call_args.args[0],FRAME_STREAM)
        c.command=Mock(side_effect=[DeviceError(7,b'\7'+struct.pack('<H',40)),b'\0'+struct.pack('<HHH',41,1400,300)])
        c.present_prepared(s)
        self.assertEqual(c._stream_generation,41)
        self.assertEqual(c.command.call_args.args[1][0],1)
        c.command=Mock(side_effect=TimeoutError())
        with self.assertRaises(TimeoutError): c.present_prepared(s)
        self.assertIsNone(c._stream_scene);self.assertIsNone(c._stream_generation)
        c._features=127;self.assertEqual(c.transport_name,'legacy')
        c.transport='stream'
        with self.assertRaises(RuntimeError): _=c.transport_name

    def test_crc_and_lost_ack_retry_identical_packet(self):
        c=self.client();c.sequence=6;c.timeout=.001;c.retries=3
        response=encode_packet(FRAME_STREAM|128,6,b'\x08'+struct.pack('<H',8))
        success=encode_packet(FRAME_STREAM|128,6,b'\0'+struct.pack('<HHH',9,100,2))
        class Port:
            port='test';in_waiting=0
            def __init__(self): self.writes=[];self.data=bytearray()
            def write(self,p):
                self.writes.append(p)
                if len(self.writes)==2: self.data.extend(response)
                if len(self.writes)==3: self.data.extend(success)
            def read(self,n):
                data=bytes(self.data[:n]);del self.data[:n];return data
        c.serial=Port()
        self.assertEqual(c.command(FRAME_STREAM,b'x'),b'\0'+struct.pack('<HHH',9,100,2))
        self.assertEqual(len(set(c.serial.writes)),1)
        self.assertEqual(c._command_profile['retries'],2)

    def test_spawn_worker_equals_local(self):
        local=prepare_frame(self.slug,.25,44,.65,None,3)
        with concurrent.futures.ProcessPoolExecutor(max_workers=1,mp_context=multiprocessing.get_context('spawn'),initializer=_init_prepare_worker,initargs=(self.slug,)) as worker:
            remote=worker.submit(_prepare_process_frame,.25,44,.65,None,3).result(timeout=15)
        self.assertEqual(remote.scene.records,local.scene.records)
        self.assertEqual(remote.transfer.body,local.transfer.body)
        self.assertGreater(remote.cpu_ms,0)

if __name__=='__main__': unittest.main()
