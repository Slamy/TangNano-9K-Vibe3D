"""Tunnel geometry, clipping, stream baselines and spawned live preparation."""
from concurrent.futures import ProcessPoolExecutor
import contextlib
import io
import math
import multiprocessing
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from atlas import decode
from frame_codec import bins_image, decode_transfer, transfer_payload
from tunnel_demo import Tunnel, SPACING, SPEED, NEAR, prepare_frame, init_worker, worker_frame, main
from vibe3d import RENDER_WIDTH, pack_triangles
from demo_timing import usb_latency_timer


class TunnelTests(unittest.TestCase):
    def test_usb_timer_diagnostic_resolves_alias_without_changing_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); timer = root/'sysfs/ttyUSB7/latency_timer'
            timer.parent.mkdir(parents=True); timer.write_text('16\n')
            device = root/'ttyUSB7'; device.touch()
            alias = root/'serial-alias'; alias.symlink_to(device)
            self.assertEqual(usb_latency_timer(alias, root/'sysfs'), 16)
            self.assertEqual(timer.read_text(), '16\n')
            timer.write_text('not a timer')
            self.assertIsNone(usb_latency_timer(alias, root/'sysfs'))
            self.assertIsNone(usb_latency_timer(None, root/'sysfs'))
            self.assertIsNone(usb_latency_timer(root/'missing', root/'sysfs'))

    def test_animation_clipping_and_stream_roundtrips(self):
        model = Tunnel(); base = None; seen = []; sizes = []
        for i in range(720):
            triangles = model.triangles(i/60)
            self.assertLessEqual(len(triangles), 64); self.assertGreater(len(triangles), 40)
            keys = [t.cache_key for t in triangles]; self.assertEqual(len(keys), len(set(keys)))
            for triangle in triangles:
                self.assertTrue(triangle.gouraud); self.assertEqual(triangle.wrap, (0, 0, 128, 128))
                a, b, c = triangle.vertices
                self.assertGreater((b.x-a.x)*(c.y-a.y)-(c.x-a.x)*(b.y-a.y), 0)
                for v in triangle.vertices:
                    self.assertTrue(0 <= v.x <= RENDER_WIDTH and 0 <= v.y <= 480)
                    self.assertTrue(0 < v.inv_z <= 1/NEAR+1e-8 and 0 <= v.light <= 1)
            frame = prepare_frame(model, i/60, base, i)
            self.assertTrue(len(frame.scene.records) <= 64)
            self.assertEqual(frame.visible_primitives, len(triangles))
            self.assertEqual(frame.transfer.keyframe, i == 0)
            payload = transfer_payload(frame.transfer)
            self.assertEqual(decode_transfer(payload, base, i),
                             (frame.scene.records, bins_image(frame.scene), 0, i+1))
            # Padding descriptors must never become bin candidates.
            masks = bins_image(frame.scene)
            stride = 10 if len(frame.scene.records)>64 else 8
            for band in range(60):
                mask = int.from_bytes(masks[band*stride:band*stride+stride], 'little')
                self.assertEqual(mask >> frame.visible_primitives, 0)
            seen.append(len(triangles)); sizes.append(len(payload)); base = frame.scene
        self.assertNotEqual(seen[0], min(seen))
        self.assertLess(max(sizes[1:]), 6000)

    def test_world_geometry_and_distant_camera_positions(self):
        model = Tunnel(); rng = random.Random(901)
        self.assertEqual(model.ring(4), model.ring(4))
        self.assertNotEqual(model.ring(4), model.ring(5))
        for seconds in [-100., -.0001, 0., 1800.] + [rng.uniform(-100, 1800) for _ in range(240)]:
            self.assertLessEqual(len(prepare_frame(model, seconds).scene.records), 64)
            dense = prepare_frame(Tunnel(segments=4), seconds)
            self.assertTrue(65 <= len(dense.scene.records) <= 80)

    def test_ring_recycling_has_no_visible_pop(self):
        import numpy as np
        import serial_fixtures as reference
        model = Tunnel(); reference.ATLAS = decode(*model.atlas())
        t = SPACING/SPEED
        scene_a=prepare_frame(model,t-.00001).scene
        a = reference.raster(pack_triangles(model.triangles(t-.00001)),fog_table=scene_a.fog_table,fog_shift=scene_a.fog_shift)
        scene_b=prepare_frame(model,t+.00001).scene
        b = reference.raster(pack_triangles(model.triangles(t+.00001)),fog_table=scene_b.fog_table,fog_shift=scene_b.fog_shift)
        self.assertLess(np.mean(a != b), .01)
        self.assertGreater(np.mean(a != 0), .65)
        indices, palette = model.atlas()
        self.assertEqual((len(indices), len(palette)), (20480, 512))
        self.assertGreater(len(set(palette[i:i+2] for i in range(0, 512, 2))), 32)

    def test_no_fog_preserves_geometry_and_disables_stream_table(self):
        fogged, clear = Tunnel(), Tunnel(fog=False)
        self.assertIsNotNone(fogged.fog)
        self.assertIsNone(clear.fog)
        a, b = prepare_frame(fogged, 1.25, generation=0), prepare_frame(clear, 1.25, generation=0)
        self.assertEqual(a.scene.records, b.scene.records)
        self.assertIsNotNone(a.scene.fog_table)
        self.assertIsNone(b.scene.fog_table)
        self.assertEqual(transfer_payload(a.transfer)[0] & 2, 2)
        self.assertEqual(transfer_payload(b.transfer)[0] & 2, 0)
        self.assertEqual(decode_transfer(transfer_payload(b.transfer), None, 0)[0], b.scene.records)

    def test_no_fog_option_reaches_preview(self):
        with patch.object(Tunnel, 'preview', autospec=True) as preview, contextlib.redirect_stdout(io.StringIO()):
            main(['--no-fog', '--preview', 'unused.png'])
        self.assertIsNone(preview.call_args.args[0].fog)

    def test_spawned_worker_matches_local(self):
        model = Tunnel(); base = prepare_frame(model, 1.8).scene
        local = prepare_frame(model, 1.9, base, 1)
        with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context('spawn'),
                                 initializer=init_worker, initargs=(model,)) as worker:
            remote = worker.submit(worker_frame, 1.9, base, 1).result(timeout=15)
        self.assertEqual(local.scene.records, remote.scene.records)
        self.assertEqual(local.transfer.body, remote.transfer.body)

    def test_live_loop_recovers_prefetch_baseline(self):
        class Device:
            capabilities = {'baud': 3_000_000}; primitive_limit = 80; transport_name = 'stream'
            def __init__(self): self.scene = None; self.generation = 0; self.bases = []
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def get_features(self): return 32767
            def upload_atlas(self, indices, palette):
                self.uploaded = len(indices), len(palette)
            def status(self): return dict(protocol_errors=0, measured_max=1500, scanline_clipped=False)
            def stream_context(self): return self.scene, self.generation
            def present_prepared(self, scene, transfer):
                if len(self.bases) == 3: raise KeyboardInterrupt
                self.bases.append(transfer.base_generation)
                decoded = decode_transfer(transfer_payload(transfer), self.scene, self.generation)
                self_check = (scene.records, bins_image(scene))
                if decoded[:2] != self_check: raise AssertionError('prefetch baseline')
                self.scene = scene; self.generation += 1
                if len(self.bases) == 2: self.generation = 9
                self.last_profile = dict(transport='stream', pack_ms=scene.packing_ms)
                return dict(generation=self.generation, cycles=None)
        device = Device()
        with patch('tunnel_demo.Client', return_value=device), contextlib.redirect_stdout(io.StringIO()) as output:
            main(['--profile'])
        self.assertEqual(device.bases, [0, 1, 9])
        self.assertEqual(device.uploaded, (20480, 512))
        self.assertIn('Protocol errors during run: 0', output.getvalue())
        device.primitive_limit = 64
        with patch('tunnel_demo.Client', return_value=device), self.assertRaisesRegex(RuntimeError, '80-primitive'):
            main(['--segments', '4'])

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError): Tunnel(segments=5)
        for speed in (0, -1, 21, math.inf, math.nan):
            with self.assertRaises(ValueError): Tunnel(speed)
        for seconds in (math.inf, math.nan):
            with self.assertRaises(ValueError): Tunnel().triangles(seconds)


if __name__ == '__main__': unittest.main()
