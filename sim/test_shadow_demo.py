"""Geometry and streaming checks for the projected-shadow showcase."""

from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from frame_codec import bins_image, decode_transfer, transfer_payload
from shadow_demo import (
    ShadowScene,
    object_vertices,
    project_shadow,
    light_position,
    SHADOW_HEIGHT,
    FLOOR_HALF,
    prepare_frame,
    MESHES,
    CAMERA,
)
from slug_fixtures import budget_bound
from vibe3d import GPU_80, GPU_106, pack_triangles, RENDER_WIDTH


class ShadowTests(unittest.TestCase):
    def test_faces_point_out_and_toward_light(self):
        for corners, faces in MESHES:
            for face in faces:
                a, b, c = corners[list(face[:3])]
                self.assertGreater(
                    np.dot(
                        np.cross(b - a, c - a),
                        np.mean(corners[list(face)], axis=0)
                        - np.mean(corners, axis=0),
                    ),
                    0,
                )
        for t in (0, 3, 6, 9):
            scene = ShadowScene().triangles(t)
            light = light_position(t)
            for tri in (v for v in scene if v.cache_key[0] == "object"):
                _, obj, index, *_ = tri.cache_key
                points = object_vertices(t, obj)
                face = MESHES[obj][1][index]
                a, b, c = points[list(face[:3])]
                normal = np.cross(b - a, c - a)
                normal /= np.linalg.norm(normal)
                center = np.mean(points[list(face)], axis=0)
                self.assertGreater(normal @ (CAMERA - center), 0)
                direction = light - center
                direction /= np.linalg.norm(direction)
                self.assertAlmostEqual(
                    tri.light,
                    0.25 + 0.75 * max(0.0, float(normal @ direction)),
                )

    def test_projection_follows_light_and_hits_floor(self):
        for t in (0, 1.3, 3, 6, 9):
            light = light_position(t)
            self.assertGreater(light[1], 0)
            for i in range(2):
                points = object_vertices(t, i)
                projected = project_shadow(points, light)
                np.testing.assert_allclose(
                    projected[:, 1], SHADOW_HEIGHT, atol=1e-12
                )
                scale = (light[1] - SHADOW_HEIGHT) / (
                    light[1] - points[:, 1:2]
                )
                np.testing.assert_allclose(
                    projected, light + (points - light) * scale
                )
                self.assertTrue(np.all(scale > 1))

    def test_point_light_spreads_and_tracks_position(self):
        points = np.array([[0.0, 1.0, 0.0], [1.0, 1.0, 0.0]])
        left = project_shadow(points, np.array([-2.0, 5.0, 0.0]))
        right = project_shadow(points, np.array([2.0, 5.0, 0.0]))
        self.assertGreater(left[1, 0] - left[0, 0], 1.0)
        self.assertTrue(np.all(left[:, 0] > right[:, 0]))

    def test_animation_geometry_and_stream(self):
        for config in (GPU_80, GPU_106):
            base = None
            for i in range(120):
                t = i / 4
                model = ShadowScene(config)
                triangles = model.triangles(t)
                keys = [v.cache_key[0] for v in triangles]
                self.assertLessEqual(len(triangles), config.capacity)
                self.assertEqual(
                    keys,
                    sorted(
                        keys,
                        key={
                            "light": 0,
                            "object": 1,
                            "shadow": 2,
                            "floor": 3,
                        }.get,
                    ),
                )
                self.assertEqual(keys.count("light"), 2)
                self.assertTrue(
                    all(
                        v.light == 1
                        for v in triangles
                        if v.cache_key[0] == "light"
                    )
                )
                for tri in triangles:
                    for v in tri.vertices:
                        self.assertTrue(
                            0 <= v.x <= RENDER_WIDTH
                            and 0 <= v.y <= 480
                            and v.inv_z > 0
                        )
                scene, transfer, _, _ = prepare_frame(t, base, i, config)
                records, bins, _, _ = decode_transfer(
                    transfer_payload(transfer), base, i, config
                )
                self.assertEqual(records, scene.records)
                self.assertEqual(bins, bins_image(scene))
                self.assertLess(
                    budget_bound(pack_triangles(triangles, config=config)),
                    1960,
                )
                base = scene


if __name__ == "__main__":
    unittest.main()
