"""Geometry, protocol and capability tests for the rotating triangle field."""

import math
import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from frame_codec import bins_image, decode_transfer, transfer_payload
from triangles_demo import (
    BACKGROUND,
    COUNT,
    PERIOD,
    RotatingTriangles,
    check_capabilities,
    prepare_frame,
    select_live_config,
)
from vibe3d import (
    GPU_80,
    GPU_106,
    FEATURE_STREAM,
    FEATURE_VERTEX_COLOR,
    FEATURE_PREPARED,
    FEATURE_ATLAS,
    FEATURE_MATERIAL,
    FEATURE_GOURAUD,
    FEATURE_PRIMITIVES_80,
    RENDER_WIDTH,
    pack_triangles,
)


class RotatingTriangleTests(unittest.TestCase):
    def test_animation_geometry_full_loop(self):
        model = RotatingTriangles()
        for frame in range(720):
            triangles = model.triangles(frame / 60)
            self.assertEqual(len(triangles), COUNT)
            self.assertEqual(len({t.cache_key for t in triangles}), COUNT)
            for i, t in enumerate(triangles):
                self.assertIsNone(t.texture)
                self.assertEqual(len({v.color for v in t.vertices}), 3)
                xy = [(round(v.x * 16), round(v.y * 16)) for v in t.vertices]
                (ax, ay), (bx, by), (cx, cy) = xy
                self.assertGreater(
                    (bx - ax) * (cy - ay) - (cx - ax) * (by - ay), 16
                )
                for v in t.vertices:
                    self.assertTrue(0 < v.x < RENDER_WIDTH and 0 < v.y < 480)
                    self.assertTrue(math.isfinite(v.inv_z) and v.inv_z > 0)
                    # No triangle can enter another cell.
                    self.assertLess(
                        abs(v.x * 640 / RENDER_WIDTH - (32 + (i % 10) * 64)),
                        23,
                    )
                    self.assertLess(abs(v.y - (30 + (i // 10) * 60)), 23)
        self.assertEqual(
            pack_triangles(model.triangles(0)),
            pack_triangles(model.triangles(PERIOD)),
        )
        self.assertNotEqual(
            pack_triangles(model.triangles(0)),
            pack_triangles(model.triangles(1)),
        )
        with self.assertRaises(ValueError):
            model.triangles(float("nan"))

    def test_stream_roundtrip_and_background(self):
        base = None
        for generation in range(4):
            scene, transfer, _, _ = prepare_frame(
                generation / 60, base, generation
            )
            self.assertEqual(len(scene.records), COUNT)
            self.assertTrue(scene.features & FEATURE_VERTEX_COLOR)
            self.assertEqual(
                decode_transfer(transfer_payload(transfer), base, generation),
                (scene.records, bins_image(scene), BACKGROUND, generation + 1),
            )
            base = scene

    def test_live_config_falls_back_to_connected_capacity(self):
        for config, requested, warns in (
            (GPU_80, "106", True),
            (GPU_80, None, True),
            (GPU_106, None, False),
            (GPU_106, "80", True),
        ):
            with self.subTest(config=config, requested=requested):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    selected = select_live_config(
                        Mock(config=config), requested
                    )
                self.assertEqual(selected, config)
                self.assertEqual("Warning:" in output.getvalue(), warns)
                scene, _, _, _ = prepare_frame(0, config=selected)
                self.assertEqual(len(scene.records), config.capacity)
                self.assertEqual(scene.config, config)

    def test_capability_rejection(self):
        client = Mock(primitive_limit=64, transport_name="stream")
        with self.assertRaisesRegex(RuntimeError, "primitive slots"):
            check_capabilities(client)
        client.get_features.assert_not_called()
        client.primitive_limit = 80
        client.get_features.return_value = FEATURE_STREAM
        with self.assertRaisesRegex(RuntimeError, "vertex-colour"):
            check_capabilities(client)
        client.get_features.return_value = (
            FEATURE_STREAM
            | FEATURE_VERTEX_COLOR
            | FEATURE_PREPARED
            | FEATURE_ATLAS
            | FEATURE_MATERIAL
            | FEATURE_GOURAUD
            | FEATURE_PRIMITIVES_80
        )
        self.assertEqual(check_capabilities(client), "stream")


if __name__ == "__main__":
    unittest.main()
