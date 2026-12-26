"""Full-loop geometry, smooth lighting, transport and worker checks."""

from concurrent.futures import ProcessPoolExecutor
import contextlib
import io
import math
import multiprocessing
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from terrain_demo import (
    Terrain,
    surface,
    prepare_frame,
    init_worker,
    worker_frame,
    main,
)
from vibe3d import GPU_80
from vibe3d import RENDER_WIDTH, pack_triangles, encode_packet, FRAME_STREAM
from frame_codec import bins_image, transfer_payload, decode_transfer


class TerrainTests(unittest.TestCase):
    def test_complete_loop_geometry_lighting_and_wire(self):
        terrain = Terrain()
        base = None
        sizes = []
        for i in range(720):
            ts = terrain.triangles(i / 60)
            self.assertEqual(len(ts), 64)
            self.assertEqual(len({t.cache_key for t in ts}), 64)
            shared = {}
            for t in ts:
                self.assertTrue(t.gouraud)
                # The actual quantized geometry must retain its winding.
                xy = [(round(v.x * 16), round(v.y * 16)) for v in t.vertices]
                (ax, ay), (bx, by), (cx, cy) = xy
                self.assertGreater(
                    (bx - ax) * (cy - ay) - (cx - ax) * (by - ay), 16
                )
                for v in t.vertices:
                    self.assertTrue(
                        all(
                            math.isfinite(x)
                            for x in (v.x, v.y, v.inv_z, v.u, v.v, v.light)
                        )
                    )
                    self.assertTrue(0 < v.x < RENDER_WIDTH and 0 < v.y < 480)
                    self.assertTrue(v.inv_z > 0 and 0.18 <= v.light <= 1)
                    self.assertTrue(0 < v.u < 1 and 0 < v.v < 1)
                    key = (v.x, v.y, v.inv_z)
                    if key in shared:
                        self.assertEqual(v, shared[key])
                    shared[key] = v
            self.assertEqual(len(shared), 45)
            frame = prepare_frame(terrain, i / 60, base, i)
            p = transfer_payload(frame.transfer)
            self.assertEqual(
                decode_transfer(p, base, i),
                (
                    frame.scene.records,
                    bins_image(frame.scene),
                    frame.scene.background,
                    i + 1,
                ),
            )
            sizes.append(len(encode_packet(FRAME_STREAM, i, p)) + 1)
            base = frame.scene
        # Leave time for validation/ACK ahead of VBlank at the fixed 3 Mbaud.
        self.assertLess(max(sizes[1:]), 4500)

    def test_normals_match_surface_and_period(self):
        for seconds in (0, 1.25, 4.4, 9):
            for x, z in Terrain().grid:
                h, hx, hz = surface(x, z, seconds)
                e = 1e-5
                self.assertAlmostEqual(
                    hx,
                    (
                        surface(x + e, z, seconds)[0]
                        - surface(x - e, z, seconds)[0]
                    )
                    / (2 * e),
                    places=7,
                )
                self.assertAlmostEqual(
                    hz,
                    (
                        surface(x, z + e, seconds)[0]
                        - surface(x, z - e, seconds)[0]
                    )
                    / (2 * e),
                    places=7,
                )
            a = pack_triangles(Terrain().triangles(seconds))
            self.assertEqual(
                a, pack_triangles(Terrain().triangles(seconds + 12))
            )
        self.assertNotEqual(
            pack_triangles(Terrain().triangles(0)),
            pack_triangles(Terrain().triangles(3)),
        )

    def test_atlas_and_materials(self):
        indices, palette = Terrain.atlas()
        self.assertEqual(len(indices), 20480)
        self.assertEqual(len(palette), 512)
        self.assertEqual(indices[:128], bytes(128))
        self.assertEqual(indices[-128:], bytes([159]) * 128)
        # RGB565 quantization intentionally merges adjacent gradient rows.
        self.assertGreater(len(set(struct.unpack("<256H", palette))), 32)
        for solid in (False, True):
            for shading in ("gouraud", "flat"):
                terrain = Terrain(solid, shading)
                ts = terrain.triangles(4.4)
                self.assertEqual(
                    len(prepare_frame(terrain, 4.4).scene.records), 64
                )
                self.assertTrue(
                    all(
                        t.gouraud == (shading == "gouraud")
                        and (t.texture is None) == solid
                        for t in ts
                    )
                )

    def test_spawn_preparation_is_identical(self):
        terrain = Terrain()
        base = prepare_frame(terrain, 0).scene
        local = prepare_frame(terrain, 0.1, base, 1)
        with ProcessPoolExecutor(
            max_workers=1,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=init_worker,
            initargs=(terrain,),
        ) as worker:
            remote = worker.submit(worker_frame, 0.1, base, 1).result(
                timeout=15
            )
        self.assertEqual(local.scene.records, remote.scene.records)
        self.assertEqual(local.scene.bins, remote.scene.bins)
        self.assertEqual(local.transfer.body, remote.transfer.body)
        self.assertEqual(local.transfer.keyframe, remote.transfer.keyframe)
        self.assertEqual(
            local.transfer.base_generation, remote.transfer.base_generation
        )

    def test_invalid_inputs(self):
        for scale in (0, -1, 1.1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                Terrain(scale=scale)
        with self.assertRaises(ValueError):
            Terrain(shading="invalid")
        with self.assertRaises(ValueError):
            Terrain().triangles(float("nan"))

    def test_live_loop_prefetch_and_generation_recovery(self):
        # Exercise the real spawned worker and CLI without a serial device.
        class ClientStub:
            config = GPU_80
            capabilities = {"baud": 3000000}
            transport_name = "stream"

            def __init__(self):
                self.scene = None
                self.generation = 0
                self.bases = []
                self.uploads = []

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def get_features(self):
                return 1023

            def upload_atlas(self, *data):
                self.uploads.append(data)

            def status(self):
                return dict(
                    protocol_errors=0,
                    measured_max=1346,
                    scanline_clipped=False,
                    generation=self.generation,
                )

            def stream_context(self):
                return self.scene, self.generation

            def present_prepared(self, scene, transfer):
                if len(self.bases) == 3:
                    raise KeyboardInterrupt
                self.bases.append(transfer.base_generation)
                decoded = decode_transfer(
                    transfer_payload(transfer), self.scene, self.generation
                )
                if decoded[:2] != (scene.records, bins_image(scene)):
                    raise AssertionError("prefetch baseline")
                self.scene = scene
                self.generation += 1
                # The client may transparently recover a baseline mismatch.
                if len(self.bases) == 2:
                    self.generation = 9
                self.last_profile = {"pack_ms": scene.packing_ms}
                return dict(generation=self.generation, cycles=None)

        for solid in (False, True):
            client = ClientStub()
            with (
                patch("terrain_demo.Client", return_value=client),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                main(["--profile"] + (["--solid"] if solid else []))
            self.assertEqual(client.bases, [0, 1, 9])
            self.assertEqual(len(client.uploads), 0 if solid else 1)
            self.assertIn("Protocol errors during run: 0", output.getvalue())


if __name__ == "__main__":
    unittest.main()
