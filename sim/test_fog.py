#!/usr/bin/env python3
"""Per-pixel inverse-depth fog and its streamed scene representation."""

from pathlib import Path
import math
import sys
import unittest
from unittest.mock import Mock
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from vibe3d import (
    Client,
    DeviceError,
    Fog,
    Vertex,
    Triangle,
    prepare_scene,
    pack_triangles,
    FEATURE_GOURAUD,
    FEATURE_PIXEL_FOG,
    FEATURE_FOG_DITHER,
)
from slug_demo import Slug, prepare_frame
from slug_fixtures import budget_bound
import serial_fixtures as reference
from frame_codec import (
    prepare_transfer,
    transfer_payload,
    decode_transfer,
    bins_image,
)


class FogTests(unittest.TestCase):
    def test_scene_table_tracks_final_depth_scale_and_preserves_geometry(self):
        fog = Fog(2, 10)
        for peak in (0.05, 0.5, 2.0):
            tri = Triangle(
                (
                    Vertex(10, 10, peak),
                    Vertex(300, 10, peak * 0.5),
                    Vertex(10, 300, peak * 0.2),
                ),
                texture=None,
                color=0xFFFF,
            )
            raw, scale = pack_triangles([tri], return_scale=True)
            normal = prepare_scene([tri])
            scene = prepare_scene([tri], fog=fog)
            self.assertEqual(normal.records, scene.records)
            self.assertEqual(len(scene.fog_table), 64)
            for i, gain in enumerate(scene.fog_table):
                self.assertEqual(
                    gain,
                    0
                    if i == 0
                    else round(
                        128
                        * fog.visibility((i * (1 << scene.fog_shift)) / scale)
                    ),
                )
            wire = transfer_payload(prepare_transfer(scene, None, 7))
            self.assertEqual(wire[0], 19)
            self.assertEqual(wire[8], scene.fog_shift)
            self.assertEqual(wire[9:73], scene.fog_table)
            self.assertEqual(
                decode_transfer(wire, None, 7),
                (scene.records, bins_image(scene), 0, 8),
            )
            invalid = bytearray(wire)
            invalid[9] = 129
            with self.assertRaises(ValueError):
                decode_transfer(invalid, None, 7)
            invalid = bytearray(wire)
            invalid[8] = 13
            with self.assertRaises(ValueError):
                decode_transfer(invalid, None, 7)

    def test_distant_fog_range_uses_table_precision(self):
        triangle = Triangle(
            (
                Vertex(0, 0, 1 / 24),
                Vertex(200, 0, 1 / 64),
                Vertex(0, 200, 1 / 40),
            ),
            texture=None,
        )
        scene = prepare_scene([triangle], fog=Fog(24, 64))
        self.assertGreaterEqual(len(set(scene.fog_table)), 20)

    def test_tunnel_depth_scale_threshold_keeps_near_surfaces_fully_visible(
        self,
    ):
        from tunnel_demo import Tunnel, prepare_frame as prepare_tunnel

        model = Tunnel(
            solid=True,
            fog=True,
            gouraud=False,
            homogeneous=True,
            background=0xF800,
        )
        before = prepare_tunnel(model, 43 / 60).scene
        after = prepare_tunnel(model, 44 / 60).scene
        self.assertEqual((before.fog_shift, after.fog_shift), (10, 10))
        self.assertEqual(
            (before.fog_table[-1], after.fog_table[-1]), (128, 128)
        )
        self.assertLessEqual(
            max(abs(a - b) for a, b in zip(before.fog_table, after.fog_table)),
            1,
        )

    def test_fog_table_saturates_at_reachable_near_boundary(self):
        triangle = Triangle(
            (Vertex(0, 0, 1), Vertex(200, 0, 0.5), Vertex(0, 200, 0.5)),
            texture=None,
        )
        scene = prepare_scene([triangle], fog=Fog(1, 2))
        self.assertEqual(scene.fog_shift, 12)
        self.assertEqual(scene.fog_table[-1], 128)
        below_one = Triangle(
            (Vertex(0, 0, 0.9), Vertex(200, 0, 0.5), Vertex(0, 200, 0.5)),
            texture=None,
        )
        self.assertEqual(
            prepare_scene([below_one], fog=Fog(1, 2)).fog_table[-1], 128
        )
        # If the near boundary is beyond the representable depth range, do
        # not falsely make the closest available entry fully visible.
        unreachable = prepare_scene([triangle], fog=Fog(0.5, 2))
        self.assertLess(unreachable.fog_table[-1], 128)

    def test_old_fog_firmware_is_rejected_before_upload(self):
        vertices = (
            Vertex(10, 10, 0.5),
            Vertex(100, 10, 0.25),
            Vertex(10, 100, 0.1),
        )
        scene = prepare_scene(
            [Triangle(vertices, texture=None)], fog=Fog(2, 10)
        )
        self.assertTrue(scene.features & FEATURE_FOG_DITHER)
        client = Client.__new__(Client)
        client._features = 16383
        with self.assertRaisesRegex(RuntimeError, "updated FPGA bitstream"):
            client.present_prepared(scene)

    def test_fractional_depth_dither_preserves_spatial_average(self):
        ranks = reference.FOG_RANK[:4, :4]
        self.assertEqual(sorted(ranks.flat), list(range(16)))
        for fraction in range(16):
            index = 20 + ((fraction + ranks) >> 4)
            self.assertAlmostEqual(float(index.mean()), 20 + fraction / 16)
        # The fog pattern is decorrelated from output RGB565 rounding.
        self.assertFalse(np.array_equal(ranks, reference.DITHER_RANK[:4, :4]))

    def test_flat_surface_blends_fog_bins_in_screen_space(self):
        table = bytes([0] * 21 + [128] * 43)
        for fraction, white in ((0, 0), (4, 4), (8, 8), (12, 12), (16, 16)):
            q = (20 * 256 + fraction * 16) / 262144
            vertices = (
                Vertex(16, 16, q),
                Vertex(64, 16, q),
                Vertex(16, 64, q),
            )
            tri = Triangle(
                vertices, texture=None, color=0xFFFF, rectangle=True
            )
            pixels = reference.raster(
                pack_triangles([tri]), fog_table=table, fog_shift=8
            )
            tile = pixels[24:28, 24:28]
            self.assertEqual(int(np.count_nonzero(tile == 0xFFFF)), white)
            self.assertEqual(int(np.count_nonzero(tile == 0)), 16 - white)

    def test_fog_transition_is_per_pixel_and_disabled_path_is_unchanged(self):
        vertices = (
            Vertex(20, 20, 0.5),
            Vertex(620, 20, 0.1),
            Vertex(20, 460, 0.1),
        )
        tri = Triangle(vertices, texture=None, color=0xFFFF)
        records = pack_triangles([tri])
        scene = prepare_scene([tri], fog=Fog(2, 10))
        normal = reference.raster(records)
        fogged = reference.raster(
            records, fog_table=scene.fog_table, fog_shift=scene.fog_shift
        )
        self.assertEqual(int(normal[30, 30]), 0xFFFF)
        self.assertNotEqual(int(fogged[30, 30]), int(fogged[30, 400]))
        self.assertEqual(
            reference.raster(records, fog_table=bytes([128] * 64)).tobytes(),
            normal.tobytes(),
        )

    def test_colored_fog_blends_lit_surface_toward_background(self):
        vertices = (
            Vertex(16, 16, 0.25),
            Vertex(64, 16, 0.25),
            Vertex(16, 64, 0.25),
        )
        tri = Triangle(
            vertices, texture=None, color=0x07E0, light=0.5, rectangle=True
        )
        records = pack_triangles([tri])
        background = 0xF81F
        for visibility in (0, 32, 64, 96, 128):
            pixels = reference.raster(
                records,
                background=background,
                dither=False,
                fog_table=bytes([visibility] * 64),
                fog_shift=8,
            )
            self.assertEqual(
                int(pixels[20, 20]),
                (((31 * (128 - visibility)) // 128) << 11)
                | (((63 * (visibility // 2)) // 128) << 5)
                | ((31 * (128 - visibility)) // 128),
            )
        self.assertEqual(
            int(
                reference.raster(
                    records, background=background, fog_table=bytes(64)
                )[20, 20]
            ),
            background,
        )

    def test_colored_fog_stream_marker(self):
        from dataclasses import replace

        triangle = Triangle(
            (Vertex(0, 0, 0.2), Vertex(100, 0, 0.2), Vertex(0, 100, 0.2)),
            texture=None,
        )
        scene = prepare_scene([triangle], background=0xF81F, fog=Fog(2, 10))
        self.assertTrue(scene.colored_fog)
        wire = transfer_payload(prepare_transfer(scene, None, 0))
        self.assertEqual(wire[0] & 11, 11)
        self.assertEqual(decode_transfer(wire, None, 0)[2], scene.background)
        unmarked = replace(scene, colored_fog=False)
        self.assertEqual(
            transfer_payload(prepare_transfer(unmarked, None, 0))[0] & 8, 0
        )
        client = Client.__new__(Client)
        client._stream_scene = None
        client._stream_generation = 0
        client.capabilities = {"baud": 3_000_000}
        client.command = Mock(side_effect=DeviceError(2, b"\x02"))
        with self.assertRaisesRegex(
            RuntimeError, "may need an updated bitstream"
        ):
            client._present_stream(scene)
        invalid = bytearray(wire)
        invalid[0] |= 32
        with self.assertRaisesRegex(ValueError, "invalid frame header"):
            decode_transfer(invalid, None, 0)

    def test_fog_color_is_independent_of_background(self):
        triangle = Triangle(
            (Vertex(0, 0, 0.2), Vertex(100, 0, 0.2), Vertex(0, 100, 0.2)),
            texture=None,
            color=0xFFFF,
        )
        scene = prepare_scene(
            [triangle], background=0xF800, fog=Fog(2, 10), fog_color=0x001F
        )
        self.assertEqual(scene.fog_color, 0x001F)
        wire = transfer_payload(prepare_transfer(scene, None, 0))
        self.assertEqual(wire[73:75], b"\x1f\x00")
        self.assertEqual(decode_transfer(wire, None, 0)[2], 0xF800)
        legacy = bytearray(wire)
        legacy[0] &= ~16
        with self.assertRaisesRegex(ValueError, "invalid frame header"):
            decode_transfer(legacy, None, 0)
        image = reference.raster(
            pack_triangles([triangle]),
            background=scene.background,
            fog_table=bytes(64),
            fog_color=scene.fog_color,
        )
        self.assertEqual(int(image[20, 20]), 0x001F)
        self.assertEqual(int(image[400, 400]), 0xF800)
        self.assertEqual(
            prepare_scene([triangle], background=0x07E0, fog=Fog()).fog_color,
            0x07E0,
        )
        client = Client.__new__(Client)
        client.present_prepared = Mock()
        client.present(
            [triangle], background=0xF800, fog=Fog(), fog_color=0x001F
        )
        self.assertEqual(
            client.present_prepared.call_args.args[0].fog_color, 0x001F
        )

    def test_range_and_visibility(self):
        fog = Fog(2, 10)
        for depth, expected in ((1, 1), (2, 1), (4, 0.375), (10, 0), (20, 0)):
            self.assertAlmostEqual(fog.visibility(1 / depth), expected)
        for near, far in (
            (0, 10),
            (-1, 10),
            (10, 10),
            (20, 10),
            (1, float("inf")),
            (float("nan"), 10),
            (1e-320, 10),
        ):
            with self.assertRaises(ValueError):
                Fog(near, far)
        for q in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                fog.visibility(q)

    def test_multiplies_existing_flat_and_vertex_lighting(self):
        vertices = (
            Vertex(10, 10, 0.5, 0, 0, 0.25),
            Vertex(100, 10, 0.25, 1, 0, 0.5),
            Vertex(10, 100, 0.1, 0, 1, 1),
        )
        fog = Fog(2, 10)
        for texture in (None, 0):
            for gouraud in (False, True):
                original = Triangle(
                    vertices,
                    texture,
                    True,
                    color=0x7BEF,
                    light=0.6,
                    gouraud=gouraud,
                    cache_key="face",
                )
                result = fog.apply([original])[0]
                self.assertEqual(len(fog.apply([original])), 1)
                self.assertTrue(result.gouraud)
                self.assertEqual(
                    (
                        result.texture,
                        result.color,
                        result.color_key,
                        result.light,
                        result.cache_key,
                    ),
                    (texture, 0x7BEF, True, 0.6, "face"),
                )
                expected = (0.25, 0.1875, 0) if gouraud else (1, 0.375, 0)
                np.testing.assert_allclose(
                    [v.light for v in result.vertices], expected
                )
                self.assertEqual(
                    [(v.x, v.y, v.inv_z, v.u, v.v) for v in vertices],
                    [(v.x, v.y, v.inv_z, v.u, v.v) for v in result.vertices],
                )
                scene = prepare_scene([original], fog=fog)
                self.assertTrue(scene.features & FEATURE_PIXEL_FOG)
                self.assertEqual(
                    scene.records, prepare_scene([original]).records
                )

    def test_rectangles_and_fully_clear_faces_keep_fast_path(self):
        vertices = (
            Vertex(10, 10, 0.2),
            Vertex(100, 10, 0.2, 1, 0),
            Vertex(10, 100, 0.2, 0, 1),
        )
        rectangle = Triangle(
            vertices, color_key=True, rectangle=True, light=0.75
        )
        result = Fog(2, 10).apply([rectangle])[0]
        self.assertTrue(result.rectangle)
        self.assertFalse(result.gouraud)
        self.assertAlmostEqual(result.light, 0.1875)
        self.assertIs(Fog(10, 20).apply([rectangle])[0], rectangle)
        black = Triangle(vertices, texture=None, color=0)
        self.assertIs(Fog(2, 10).apply([black])[0], black)
        self.assertEqual(len(prepare_scene([result]).records), 1)

    def test_black_fog_preserves_opacity_and_depth(self):
        old = reference.ATLAS
        try:
            reference.ATLAS = np.full((160, 128), 0xFFFF, dtype=np.uint16)
            reference.ATLAS[:, ::2] = 0
            vertices = (
                Vertex(20, 20, 0.2, 0, 0),
                Vertex(150, 20, 0.2, 1, 0),
                Vertex(20, 150, 0.2, 0, 1),
            )
            front = Triangle(vertices, color_key=True)
            back = Triangle(
                tuple(Vertex(v.x, v.y, 0.1) for v in vertices),
                texture=None,
                color=0xF800,
            )
            clear = reference.raster(pack_triangles([back, front]))
            fogged = reference.raster(
                pack_triangles([back, *Fog(1, 2).apply([front])])
            )
            # White opaque texels become black while the red farther surface
            # remains visible through the original colour-keyed holes.
            self.assertGreater(np.count_nonzero(clear == 0xFFFF), 100)
            self.assertTrue(np.all(fogged[clear == 0xFFFF] == 0))
            self.assertTrue(np.all(fogged[clear == 0xF800] == 0xF800))
        finally:
            reference.ATLAS = old

    def test_slug_uses_same_geometry_atlas_and_black_background(self):
        original = Slug(floor_scale=4)
        fogged = Slug(floor_scale=4, fog=Fog())
        self.assertEqual(original.atlas(), fogged.atlas())
        for seconds in (0, 1.068, 3.75, 7.5, 20.1287, 24):
            a, b = original.triangles(seconds), fogged.triangles(seconds)
            self.assertEqual(len(a), len(b))
            self.assertLessEqual(len(b), 64)
            for x, y in zip(a, b):
                self.assertEqual(
                    (
                        x.cache_key,
                        x.texture,
                        x.color,
                        x.color_key,
                        x.rectangle,
                        x.wrap,
                    ),
                    (
                        y.cache_key,
                        y.texture,
                        y.color,
                        y.color_key,
                        y.rectangle,
                        y.wrap,
                    ),
                )
                self.assertEqual(
                    [(v.x, v.y, v.inv_z, v.u, v.v) for v in x.vertices],
                    [(v.x, v.y, v.inv_z, v.u, v.v) for v in y.vertices],
                )
            frame = prepare_frame(fogged, seconds, 44, 0.6)
            self.assertEqual(frame.scene.background, 0)
            self.assertEqual(
                budget_bound(pack_triangles(a)),
                budget_bound(pack_triangles(b)),
            )


if __name__ == "__main__":
    unittest.main()
