"""Wireframe geometry, clipping and atlas contract for both GPU presets."""

from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from atlas import decode
from frame_codec import bins_image, decode_transfer, transfer_payload
from slug_demo import Slug, prepare_frame, WIREFRAME_BACK_LIGHT
from vibe3d import (
    GPU_80,
    GPU_106,
    Fog,
    Triangle,
    Vertex,
    pack_triangles,
    RENDER_WIDTH,
)


class WireframeTests(unittest.TestCase):
    def test_wireframe_uses_selected_atlas_and_original_mesh(self):
        for config in (GPU_80, GPU_106):
            model = Slug(wireframe=True, config=config)
            self.assertEqual(model.background, 0)
            self.assertIsNone(model.eyes)
            indices, palette = model.atlas()
            self.assertEqual(len(indices), 128 * config.atlas_height)
            atlas = decode(indices, palette, height=config.atlas_height)
            self.assertEqual(set(np.unique(atlas)), {0, 65535, 0x07E0})
            self.assertEqual(atlas[0, 0], 65535)
            self.assertEqual(atlas[config.atlas_height // 4, 32], 0)
            grid = atlas[-32:, 64:96]
            self.assertEqual(grid[0, 16], 0x07E0)
            self.assertEqual(grid[16, 0], 0x07E0)
            self.assertEqual(grid[31, 16], 0x07E0)
            self.assertEqual(grid[16, 31], 0x07E0)
            self.assertEqual(grid[16, 16], 0)
            self.assertTrue(np.all(grid[1:-1, 1:-1] == 0))
            self.assertGreater(
                (64 - 0.5) / 127
                + (config.atlas_height - 32 - 0.5) / (config.atlas_height - 1),
                1.1,
            )
            eye = atlas[-32:, 96:]
            self.assertEqual(eye[15, 15], 0)
            self.assertEqual(eye[2, 15], 65535)
            # This reserved tile lies strictly outside u+v<=1 for the
            # triangle-edge texture, including its rounding margin.
            self.assertGreater(
                (96 - 0.5) / 127
                + (config.atlas_height - 32 - 0.5) / (config.atlas_height - 1),
                1.1,
            )
            for t in (0, 4, 10):
                triangles = model.triangles(t)
                self.assertGreater(len(triangles), 0)
                self.assertTrue(
                    {"body", "stalk"}
                    <= {tri.cache_key[0] for tri in triangles}
                )
                self.assertTrue(
                    all(
                        tri.cache_key[0]
                        in ("body", "stalk", "pupil", "eye", "ground")
                        for tri in triangles
                    )
                )
                ground = [
                    tri for tri in triangles if tri.cache_key[0] == "ground"
                ]
                self.assertGreaterEqual(len(ground), 2)
                self.assertTrue(
                    all(
                        tri.wrap == (64, config.atlas_height - 32, 32, 32)
                        and tri.color_key
                        for tri in ground
                    )
                )
                eyes = [tri for tri in triangles if tri.cache_key[0] == "eye"]
                self.assertEqual(len(eyes), 2)
                self.assertTrue(
                    all(
                        tri.rectangle and tri.color_key and tri.light == 1
                        for tri in eyes
                    )
                )
                self.assertTrue(
                    all(
                        tri.texture == 0
                        and tri.color_key
                        and not tri.gouraud
                        and tri.light in (1, WIREFRAME_BACK_LIGHT)
                        for tri in triangles
                    )
                )
                self.assertEqual(
                    len(
                        [
                            tri
                            for tri in triangles
                            if tri.cache_key[0] == "body"
                        ]
                    ),
                    44,
                )
                self.assertEqual(
                    {tri.light for tri in triangles}, {1, WIREFRAME_BACK_LIGHT}
                )
            self.assertIn(
                "pupil", {tri.cache_key[0] for tri in model.triangles(0)}
            )
            frame = prepare_frame(model, 0, 44, 0.6, None, 0)
            self.assertEqual(frame.scene.config, config)
            self.assertEqual(
                decode_transfer(
                    transfer_payload(frame.transfer), None, 0, config
                ),
                (frame.scene.records, bins_image(frame.scene), 0, 1),
            )

    def test_floor_repeat_and_clamped_single_tile(self):
        for config in (GPU_80, GPU_106):
            for repeat in (0, 1, 4, 8):
                model = Slug(
                    wireframe=True, config=config, floor_repeat=repeat
                )
                floor = [
                    t for t in model.triangles(0) if t.cache_key[0] == "ground"
                ]
                self.assertGreaterEqual(len(floor), 2)
                expected = (
                    (64, config.atlas_height - 32, 32, 32) if repeat else None
                )
                self.assertTrue(
                    all(
                        t.wrap == expected and t.color_key and t.light == 1
                        for t in floor
                    )
                )
                prepare_frame(model, 0, 44, 0.6, None, 0)

    def test_wireframe_ground_has_lowest_scanline_priority(self):
        for config in (GPU_80, GPU_106):
            model = Slug(wireframe=True, config=config, floor_scale=1.0)
            for seconds in (0, 5 / 3, 4, 10, 17):
                triangles = model.triangles(seconds)
                kinds = [t.cache_key[0] for t in triangles]
                first_ground = kinds.index("ground")
                self.assertTrue(
                    {"body", "eye", "stalk"} <= set(kinds[:first_ground])
                )
                self.assertEqual(set(kinds[first_ground:]), {"ground"})
                frame = prepare_frame(model, seconds, 44, 0.6, None, 0)
                self.assertEqual(
                    tuple(t.cache_key for t in triangles),
                    frame.scene.cache_keys,
                )

    def test_body_brightness_tracks_original_front_face_culling(self):
        model = Slug(wireframe=True)
        regular = Slug()
        for seconds in (0, 4, 10):
            original = {
                t.cache_key
                for t in regular.triangles(seconds)
                if t.cache_key[0] == "body"
            }
            xray = [
                t for t in model.triangles(seconds) if t.cache_key[0] == "body"
            ]
            self.assertEqual(
                {t.cache_key for t in xray if t.light == 1}, original
            )
            self.assertTrue(any(t.light == WIREFRAME_BACK_LIGHT for t in xray))

    def test_black_interior_leaves_behind_edges_visible(self):
        import serial_fixtures as reference

        model = Slug(wireframe=True)
        reference.ATLAS = decode(*model.atlas())
        uv = model.wire_uvs()

        def triangle(points, depth, key):
            return Triangle(
                tuple(
                    Vertex(x * RENDER_WIDTH / 640, y, depth, u, v)
                    for (x, y), (u, v) in zip(points, uv)
                ),
                color_key=key,
                light=WIREFRAME_BACK_LIGHT,
            )

        front = triangle(((50, 50), (600, 50), (50, 450)), 0.3, True)
        back = triangle(((100, 200), (400, 200), (100, 400)), 0.1, True)
        pixels = reference.raster(pack_triangles([front, back]), 0)
        baseline = reference.raster(pack_triangles([back]), 0)
        sample_x = int(180 * RENDER_WIDTH / 640)
        self.assertNotEqual(int(baseline[200, sample_x]), 0)
        self.assertEqual(
            int(pixels[200, sample_x]), int(baseline[200, sample_x])
        )
        opaque = triangle(((50, 50), (600, 50), (50, 450)), 0.3, False)
        blocked = reference.raster(pack_triangles([opaque, back]), 0)
        self.assertEqual(int(blocked[200, sample_x]), 0)

    def test_clipped_vertices_keep_original_triangle_uvs(self):
        model = Slug(wireframe=True)
        triangles = model.triangles(4, 44, 1.5)
        triangles = [
            t for t in triangles if t.cache_key[0] not in ("eye", "ground")
        ]
        self.assertTrue(any(t.cache_key[-1] > 0 for t in triangles))
        face_lights = {}
        for triangle in triangles:
            face = triangle.cache_key[:-1]
            if face in face_lights:
                self.assertEqual(face_lights[face], triangle.light)
            else:
                face_lights[face] = triangle.light
            for vertex in triangle.vertices:
                u = (vertex.u * 128 - 0.5) / 127
                v = (vertex.v * 160 - 0.5) / 159
                self.assertGreaterEqual(u, -1e-8)
                self.assertGreaterEqual(v, -1e-8)
                self.assertLessEqual(u + v, 1 + 1e-8)

    def test_fog_and_textured_slug_configuration(self):
        with self.assertRaisesRegex(ValueError, "fog"):
            Slug(wireframe=True, fog=Fog())
        with self.assertRaisesRegex(ValueError, "textured slug"):
            Slug(config=GPU_106)


if __name__ == "__main__":
    unittest.main()
