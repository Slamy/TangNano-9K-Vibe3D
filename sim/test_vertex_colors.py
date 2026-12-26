"""RGB plane packing, depth independence, lighting and feature negotiation."""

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
import serial_fixtures as reference


def triangle(colors=(0xF800, 0x07E0, 0x001F), depths=(0.2, 0.1, 0.3)):
    return Triangle(
        tuple(
            Vertex(x, y, q, color=c)
            for (x, y), q, c in zip(
                ((20, 20), (220, 20), (20, 220)), depths, colors
            )
        ),
        texture=None,
    )


class VertexColorTests(unittest.TestCase):
    def test_constant_colors_and_independent_rgb(self):
        for color in (0, 0xFFFF, 0xF800, 0x07E0, 0x001F, 0x4208):
            t = triangle((color,) * 3)
            image = reference.raster(pack_triangles([t]), 0x1234)
            self.assertEqual(int(image[40, 40]), color)
            self.assertEqual(int(image[180, 25]), color)
        t = triangle()
        image = reference.raster(pack_triangles([t]))
        # Affine RGB interpolation is independent of perspective depth.
        uniform = dataclasses.replace(
            t,
            vertices=tuple(
                dataclasses.replace(v, inv_z=0.2) for v in t.vertices
            ),
        )
        self.assertTrue(
            (image == reference.raster(pack_triangles([uniform]))).all()
        )
        self.assertGreater(int(image[20, 20]) >> 11, 29)
        self.assertGreater((int(image[20, 217]) >> 5) & 63, 60)
        self.assertGreater(int(image[217, 20]) & 31, 29)
        self.assertGreater(len(set(image.ravel())), 500)

    def test_records_features_winding_and_lighting(self):
        t = triangle()
        scene = prepare_scene([t])
        self.assertTrue(scene.features & FEATURE_VERTEX_COLOR)
        self.assertEqual(len(scene.records[0]), 96)
        words = struct.unpack("<24I", scene.records[0])
        self.assertEqual(words[17] & 3, 2)
        self.assertTrue(words[1] >> 31)
        reversed_t = dataclasses.replace(
            t, vertices=(t.vertices[0], t.vertices[2], t.vertices[1])
        )
        self.assertEqual(pack_triangles([t]), pack_triangles([reversed_t]))
        lit = dataclasses.replace(triangle((0xFFFF,) * 3), light=0.5)
        pixel = int(reference.raster(pack_triangles([lit]))[40, 40])
        self.assertEqual(pixel, (16 << 11) | (32 << 5) | 16)
        c = Client.__new__(Client)
        c._features = 1023
        c.command = Mock()
        with self.assertRaises(RuntimeError):
            c.present_prepared(scene)
        c.command.assert_not_called()

    def test_bad_materials_and_colors(self):
        t = triangle()
        for bad in (
            dataclasses.replace(t, texture=0),
            dataclasses.replace(t, rectangle=True),
            dataclasses.replace(t, wrap=(0, 0, 128, 128)),
            dataclasses.replace(
                t,
                vertices=(
                    dataclasses.replace(t.vertices[0], color=None),
                    *t.vertices[1:],
                ),
            ),
            dataclasses.replace(
                t,
                vertices=(
                    dataclasses.replace(t.vertices[0], color=65536),
                    *t.vertices[1:],
                ),
            ),
        ):
            with self.assertRaises(ValueError):
                prepare_scene([bad])
        thin = dataclasses.replace(
            t,
            vertices=(
                Vertex(1, 1, 0.2, color=0xF800),
                Vertex(1.0625, 1, 0.2, color=0),
                Vertex(1, 20, 0.2, color=0),
            ),
        )
        with self.assertRaisesRegex(ValueError, "gradient overflow"):
            prepare_scene([thin])

    def test_terrain_stream(self):
        terrain = Terrain(vertex_colors=True)
        base = None
        for i in range(120):
            frame = prepare_frame(terrain, i / 10, base, i)
            self.assertEqual(len(frame.scene.records), 64)
            self.assertTrue(frame.scene.features & FEATURE_VERTEX_COLOR)
            got = decode_transfer(transfer_payload(frame.transfer), base, i)
            self.assertEqual(
                got[:2], (frame.scene.records, bins_image(frame.scene))
            )
            base = frame.scene

    def test_fog_preserves_vertex_lighting_and_ignores_face_color(self):
        t = dataclasses.replace(
            triangle(),
            color=0,
            vertices=tuple(
                dataclasses.replace(v, light=0.5) for v in triangle().vertices
            ),
        )
        fog = Fog(2, 20)
        shaded = fog.apply([t])[0]
        for original, result in zip(t.vertices, shaded.vertices):
            self.assertEqual(original.color, result.color)
            self.assertAlmostEqual(
                result.light, 0.5 * fog.visibility(original.inv_z)
            )
        self.assertEqual(
            prepare_scene([t]).records, prepare_scene([t], fog=fog).records
        )
        self.assertIsNotNone(prepare_scene([t], fog=fog).fog_table)


if __name__ == "__main__":
    unittest.main()
