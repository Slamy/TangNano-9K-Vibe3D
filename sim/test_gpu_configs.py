"""Host-side coverage for the two GPU configurations."""

import dataclasses
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
from pathlib import Path
import sys
import struct
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from frame_codec import (
    bins_image,
    decode_transfer,
    prepare_transfer,
    transfer_payload,
)
from triangles_demo import RotatingTriangles, prepare_frame
from vibe3d import (
    GPU_80,
    GPU_106,
    Client,
    Triangle,
    Vertex,
    atlas_packets,
    gpu_config,
    prepare_scene,
    RENDER_WIDTH,
    BAUD,
)


class GPUConfigTests(unittest.TestCase):
    def test_roundtrip_and_profile_boundaries(self):
        for cfg in (GPU_80, GPU_106):
            base = None
            for gen, t in enumerate((0, 0.1, 0.2)):
                triangles = RotatingTriangles(cfg).triangles(t)
                if gen == 2:
                    triangles.reverse()
                scene = prepare_scene(triangles, config=cfg)
                transfer = prepare_transfer(scene, base, gen)
                if gen == 2:
                    self.assertEqual(transfer.body[0], cfg.capacity - 1)
                self.assertEqual(
                    decode_transfer(
                        transfer_payload(transfer), base, gen, cfg
                    ),
                    (
                        scene.records,
                        bins_image(scene),
                        scene.background,
                        gen + 1,
                    ),
                )
                self.assertEqual(
                    len(bins_image(scene)), 120 * cfg.large_bin_groups
                )
                base = scene
            with self.assertRaises(ValueError):
                prepare_scene(triangles + [triangles[0]], config=cfg)
        self.assertNotEqual(GPU_80, GPU_106)
        with self.assertRaises(ValueError):
            gpu_config(96)

    def test_106_large_and_small_bin_transitions(self):
        triangles = RotatingTriangles(GPU_106).triangles(0)
        base = None
        for generation, count in enumerate((64, 65, 80, 81, 96, 105, 106, 64)):
            scene = prepare_scene(triangles[:count], config=GPU_106)
            transfer = prepare_transfer(scene, base, generation)
            self.assertEqual(
                transfer.keyframe,
                base is None or ((count > 64) != (len(base.records) > 64)),
            )
            self.assertEqual(
                decode_transfer(
                    transfer_payload(transfer), base, generation, GPU_106
                ),
                (
                    scene.records,
                    bins_image(scene),
                    scene.background,
                    generation + 1,
                ),
            )
            base = scene

    def test_spawned_worker_preserves_profile(self):
        base, _, _, _ = prepare_frame(0, None, 0, GPU_106)
        local, local_transfer, _, _ = prepare_frame(0.1, base, 1, GPU_106)
        with ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            remote, remote_transfer, _, _ = pool.submit(
                prepare_frame, 0.1, base, 1, GPU_106
            ).result(timeout=15)
        self.assertEqual(remote.config, GPU_106)
        self.assertEqual(remote.records, local.records)
        self.assertEqual(remote_transfer.body, local_transfer.body)

    def test_wrap_and_atlas_sizes(self):
        vertices = (Vertex(1, 1, 0.1), Vertex(20, 1, 0.1), Vertex(1, 20, 0.1))
        t = Triangle(vertices, wrap=(0, 128, 32, 32))
        prepare_scene([t], config=GPU_80)
        with self.assertRaisesRegex(ValueError, "outside"):
            prepare_scene([t], config=GPU_106)
        for cfg in (GPU_80, GPU_106):
            data = bytes(128 * cfg.atlas_height)
            self.assertTrue(list(atlas_packets(data, bytes(512), config=cfg)))
            with self.assertRaises(ValueError):
                list(atlas_packets(data + b"\0", bytes(512), config=cfg))

    def test_hello_negotiates_configuration(self):
        for cfg in (GPU_80, GPU_106):
            port = Mock()
            hello = bytes((0, 1, cfg.capacity, 1)) + struct.pack(
                "<HHIHH", RENDER_WIDTH, 480, BAUD, 1960, 2000
            )
            with (
                patch.dict(
                    sys.modules,
                    {"serial": Mock(Serial=Mock(return_value=port))},
                ),
                patch.object(Client, "command", return_value=hello),
            ):
                with Client("test") as client:
                    self.assertEqual(client.config, cfg)
                    self.assertEqual(client.primitive_limit, cfg.capacity)

    def test_slug_rejects_small_atlas_before_upload(self):
        import slug_demo

        device = Mock()
        device.config = GPU_106
        device.capabilities = {"width": 640}
        device.transport_name = "stream"
        device.get_features.return_value = 65535
        device.__enter__ = Mock(return_value=device)
        device.__exit__ = Mock(return_value=False)
        with patch.object(slug_demo, "Client", return_value=device):
            with self.assertRaisesRegex(
                RuntimeError, "slug demo requires the 80-slot"
            ):
                slug_demo.main(["--port", "test"])
        device.upload_atlas.assert_not_called()

    def test_cross_profile_scene_rejected(self):
        c = Client.__new__(Client)
        c.config = GPU_106
        c.command = Mock()
        with self.assertRaisesRegex(ValueError, "does not match"):
            c.present_prepared(prepare_scene([], config=GPU_80))
        c.command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
