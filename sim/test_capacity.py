"""80-slot packing, dynamic bins, old firmware and wire compatibility."""

import dataclasses
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from vibe3d import *
from frame_codec import *
from terrain_demo import Terrain, prepare_frame


class CapacityTests(unittest.TestCase):
    def test_capacity_masks_and_legacy_tail(self):
        ts = Terrain(columns=10, vertex_colors=True).triangles(0)
        for count in (0, 1, 63, 64, 65, 79, 80):
            scene = prepare_scene(ts[:count])
            groups = 5 if count > 64 else 4
            data = bins_image(scene)
            self.assertEqual(len(scene.records), count)
            self.assertEqual(len(data), 120 * groups)
            self.assertEqual(
                bool(scene.features & FEATURE_PRIMITIVES_80), count > 64
            )
            for band in range(60):
                self.assertEqual(
                    int.from_bytes(
                        data[band * groups * 2 : (band + 1) * groups * 2],
                        "little",
                    )
                    >> count,
                    0,
                )
            if count > 64:
                self.assertEqual(scene.bins[-1][:2], bytes((254, 46)))
                self.assertEqual(len(scene.bins[-1]), 94)
        with self.assertRaises(ValueError):
            prepare_scene(ts + [ts[0]])

    def test_transitions_source_79_and_round_trip(self):
        ts = Terrain(columns=10).triangles(0)
        base = None
        for generation, count in enumerate((64, 65, 80, 80, 64, 80, 0)):
            tris = ts[:count]
            if generation == 3:
                tris = tris[::-1]
            scene = prepare_scene(tris)
            transfer = prepare_transfer(scene, base, generation)
            self.assertEqual(
                transfer.keyframe,
                base is None or ((count > 64) != (len(base.records) > 64)),
            )
            if generation == 3:
                self.assertEqual(transfer.body[0], 79)
            self.assertEqual(
                decode_transfer(transfer_payload(transfer), base, generation),
                (scene.records, bins_image(scene), 0, generation + 1),
            )
            base = scene

    def test_old_firmware_is_rejected_before_upload(self):
        client = Client.__new__(Client)
        client.primitive_limit = 64
        client._features = 4095
        client.command = Mock()
        scene = prepare_scene(Terrain(columns=10).triangles(0))
        with self.assertRaisesRegex(ValueError, "capacity"):
            client.present_prepared(scene)
        client.command.assert_not_called()

    def test_all_80_stay_visible_for_a_complete_loop(self):
        terrain = Terrain(columns=10, vertex_colors=True)
        base = None
        sizes = []
        for i in range(720):
            ts = terrain.triangles(i / 60)
            self.assertEqual(len(ts), 80)
            for t in ts:
                a, b, c = t.vertices
                self.assertGreater(
                    (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y), 1
                )
                self.assertTrue(
                    all(
                        0 < v.x < RENDER_WIDTH and 0 < v.y < 480
                        for v in t.vertices
                    )
                )
            frame = prepare_frame(terrain, i / 60, base, i)
            sizes.append(
                len(
                    encode_packet(
                        FRAME_STREAM, i, transfer_payload(frame.transfer)
                    )
                )
                + 1
            )
            base = frame.scene
        self.assertLess(max(sizes[1:]), 4500)


if __name__ == "__main__":
    unittest.main()
