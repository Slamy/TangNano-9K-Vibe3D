#!/usr/bin/env python3
"""Asset, skinning, animation and workload checks for the portable slug demo."""

from pathlib import Path
import sys
import math
import unittest
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from slug_demo import Slug, blink, DEFAULT_SCALE
from slug_fixtures import budget_bound, subframe_budget_times
from vibe3d import RENDER_WIDTH, pack_triangles


class SlugTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.slug = Slug()

    def test_imported_skin_and_lods(self):
        bounds = np.array(self.slug.model["body"]["44"]["positions"])
        for lod, mesh in self.slug.model["body"].items():
            points = np.array(mesh["positions"])
            weights = np.array(mesh["weights"])
            self.assertEqual(len(mesh["faces"]), int(lod))
            np.testing.assert_allclose(weights.sum(axis=1), 1, atol=2e-6)
            self.assertTrue(np.all(weights >= 0))
            np.testing.assert_allclose(
                self.slug.body_positions(0, int(lod)), points, atol=5e-6
            )
            np.testing.assert_allclose(
                points.min(axis=0), bounds.min(axis=0), atol=1e-6
            )
            np.testing.assert_allclose(
                points.max(axis=0), bounds.max(axis=0), atol=1e-6
            )
        self.assertGreater(
            np.max(
                np.abs(
                    self.slug.body_positions(1, 12)
                    - self.slug.body_positions(0, 12)
                )
            ),
            0.05,
        )

    def test_body_detail_is_independent(self):
        coarse = self.slug.triangles(0, lod=12)
        detailed = self.slug.triangles(0, lod=44)
        self.assertGreater(len(detailed), len(coarse))
        self.assertEqual(coarse[:2], detailed[:2])
        self.assertEqual(
            [t for t in coarse if t.texture is None or t.rectangle],
            [t for t in detailed if t.texture is None or t.rectangle],
        )

    def test_level_orbit(self):
        # World +Z remains the vertical reference throughout the orbit.
        self.assertEqual(self.slug.roll, 0)
        self.assertGreater(self.slug.elevation, 0)
        self.assertNotEqual(self.slug.triangles(0), self.slug.triangles(7.5))
        points = self.slug.body_positions(0, 44)
        self.assertGreaterEqual(points[:, 2].min(), 0)
        self.assertLess(points[:, 2].min(), 0.02)

    def test_lighting_changes_colours_without_changing_geometry(self):
        import serial_fixtures as reference
        from atlas import decode

        lit = Slug()
        unlit = Slug(lighting=False)
        opposite = Slug(light_direction=(-0.6, 0.8, -1.0))
        scenes = [s.triangles(0) for s in (lit, unlit, opposite)]
        shape = lambda triangles: [
            (
                tuple((v.x, v.y, v.inv_z, v.u, v.v) for v in t.vertices),
                t.texture,
                t.color,
                t.color_key,
                t.rectangle,
            )
            for t in triangles
        ]
        self.assertEqual(shape(scenes[0]), shape(scenes[1]))
        self.assertEqual(shape(scenes[0]), shape(scenes[2]))
        lit_body = [
            t.light * v.light
            for t in scenes[0]
            if t.texture == 0 and not t.rectangle
            for v in t.vertices
        ]
        self.assertGreater(max(lit_body) - min(lit_body), 0.3)
        self.assertTrue(
            all(
                t.light * v.light == 1
                for t in scenes[1]
                if t.texture == 0
                for v in t.vertices
            )
        )
        self.assertNotEqual(
            [t.light * v.light for t in scenes[0] for v in t.vertices],
            [t.light * v.light for t in scenes[2] for v in t.vertices],
        )
        # The two ground triangles share one planar normal and light level.
        self.assertEqual(scenes[0][0].light, scenes[0][1].light)
        self.assertLess(scenes[0][0].light, 1)
        self.assertTrue(
            all(t.color == 0 for t in scenes[0] if t.texture is None)
        )
        original = reference.ATLAS
        try:
            reference.ATLAS = decode(*lit.atlas())
            images = [
                reference.raster(pack_triangles(t), 0x1083) for t in scenes[:2]
            ]
            self.assertGreater(np.count_nonzero(images[0] != images[1]), 1000)
        finally:
            reference.ATLAS = original
        # Camera changes must not rotate the physical light source.
        face = lit.body_positions(0, 44)[lit.meshes["44"][2][0]]
        before = lit.shade(face)
        lit.azimuth += 1.2
        self.assertEqual(lit.shade(face), before)
        for options in (
            {"light_direction": (0, 0, 0)},
            {"ambient": -1},
            {"diffuse": float("nan")},
        ):
            with self.assertRaises(ValueError):
                Slug(**options)

    def test_gouraud_normals_and_flat_fallback(self):
        smooth = Slug()
        flat = Slug(shading="flat")
        for seconds in (0, 1, 4.2, 15):
            a, b = smooth.triangles(seconds), flat.triangles(seconds)
            self.assertEqual(len(a), len(b))
            self.assertEqual(
                [[v.x for v in t.vertices] for t in a],
                [[v.x for v in t.vertices] for t in b],
            )
            self.assertTrue(any(t.gouraud for t in a))
            self.assertFalse(any(t.gouraud for t in b))
            self.assertTrue(
                all(
                    0.25 <= v.light <= 1
                    for t in a
                    if t.gouraud
                    for v in t.vertices
                )
            )
            self.assertTrue(
                any(
                    max(v.light for v in t.vertices)
                    - min(v.light for v in t.vertices)
                    > 0.05
                    for t in a
                    if t.gouraud
                )
            )
        self.assertFalse(
            any(t.gouraud for t in Slug(lighting=False).triangles(0))
        )

    def test_light_counter_rotates_at_twice_camera_speed(self):
        slug = Slug()
        # Camera advances 45 degrees in 3.75 s; the light turns -90 degrees.
        np.testing.assert_allclose(
            slug.light_direction_at(3.75), (-0.8, -0.6, 1), atol=1e-12
        )
        np.testing.assert_allclose(
            slug.light_direction_at(7.5), (-0.6, 0.8, 1), atol=1e-12
        )
        np.testing.assert_allclose(
            slug.light_direction_at(15), slug.light_direction, atol=1e-12
        )
        for seconds in (0, 0.123, 7.5, 30, 1234):
            light = slug.light_direction_at(seconds)
            self.assertEqual(light[2], 1)
            self.assertAlmostEqual(np.linalg.norm(light), math.sqrt(2))
        before = slug.light_direction_at(3.75)
        slug.azimuth += 1
        self.assertEqual(slug.light_direction_at(3.75), before)
        fixed = Slug(light_speed=0)
        self.assertEqual(fixed.light_direction_at(1234), fixed.light_direction)
        np.testing.assert_allclose(
            Slug(light_speed=-4).light_direction_at(1.875), before, atol=1e-12
        )
        for speed in (float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                Slug(light_speed=speed)

    def test_rotating_light_reaches_flat_and_gouraud_materials(self):
        shape = lambda ts: [
            (
                tuple((v.x, v.y, v.inv_z, v.u, v.v) for v in t.vertices),
                t.texture,
                t.rectangle,
                t.wrap,
                t.cache_key,
            )
            for t in ts
        ]
        for shading in ("flat", "gouraud"):
            moving = Slug(shading=shading)
            fixed = Slug(shading=shading, light_speed=0)
            a, b = moving.triangles(3.75), fixed.triangles(3.75)
            self.assertEqual(shape(a), shape(b))
            self.assertNotEqual(
                [t.light * v.light for t in a for v in t.vertices],
                [t.light * v.light for t in b for v in t.vertices],
            )

    def test_edge_on_gouraud_pose_keeps_rendering(self):
        from vibe3d import prepare_records, prepare_scene

        fixed = Slug(light_speed=0)
        # A non-grid pose missed by the original 50 ms animation sweep.
        for seconds in (24.28820161262068, 3486.6427095338463):
            # Keep the original quantized sliver that triggered the bug,
            # independent of later changes to the demo's default size.
            triangles = fixed.triangles(seconds, scale=0.65)
            records = pack_triangles(triangles)
            if RENDER_WIDTH == 640:
                self.assertTrue(
                    any(
                        t.gouraud and (r[0] & 3) == 0
                        for t, r in zip(triangles, records)
                    )
                )
            self.assertTrue(any((r[0] & 3) == 1 for r in records))
            self.assertEqual(len(prepare_records(records)), len(triangles))
            for dt in np.linspace(-0.02, 0.02, 41):
                prepare_scene(self.slug.triangles(seconds + float(dt)))
                prepare_scene(
                    self.slug.triangles(seconds + float(dt), scale=0.65)
                )

    def test_floor_repeats_without_more_geometry(self):
        from atlas import GRASS_RECT

        repeated = Slug(floor_repeat=4)
        single = Slug(floor_repeat=0)
        for seconds in (0, 8, 15, 20):
            a, b = repeated.triangles(seconds), single.triangles(seconds)
            self.assertEqual(len(a), len(b))
            shape = lambda triangles: [
                tuple((v.x, v.y, v.inv_z) for v in t.vertices)
                for t in triangles
            ]
            self.assertEqual(shape(a), shape(b))
            self.assertTrue(any(t.wrap == GRASS_RECT for t in a))
            self.assertFalse(any(t.wrap is not None for t in b))
        for value in (-1, float("nan")):
            with self.assertRaises(ValueError):
                Slug(floor_repeat=value)

    def test_larger_floor_keeps_grass_density_and_model(self):
        larger = Slug(floor_scale=4)
        for seconds in (0, 8, 15, 24):
            a, b = self.slug.triangles(seconds), larger.triangles(seconds)
            model = lambda ts: [t for t in ts if t.cache_key[0] != "ground"]
            self.assertEqual(model(a), model(b))

            # Perspective attributes at the same screen location describe the
            # same world-space grass, regardless of the floor's outer edges.
            def plane(ts):
                t = next(t for t in ts if t.cache_key[0] == "ground")
                vertices = t.vertices
                xy = np.array([(v.x, v.y, 1) for v in vertices])
                attributes = np.array(
                    [(v.inv_z, v.u * v.inv_z, v.v * v.inv_z) for v in vertices]
                )
                return np.array((320, 440, 1)) @ np.linalg.solve(
                    xy, attributes
                )

            np.testing.assert_allclose(plane(a), plane(b), atol=1e-10)
            pack_triangles(b)
        for value in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                Slug(floor_scale=value)

    def test_persistent_atlas(self):
        from atlas import decode, rgb565

        indices, palette = self.slug.atlas()
        self.assertEqual((len(indices), len(palette)), (20480, 512))
        colors = decode(indices, palette)
        skin = Image.open(self.slug.assets / "body.png")
        self.assertEqual(skin.size, (128, 128))
        np.testing.assert_array_equal(colors[:128], rgb565(skin))
        eye = Image.open(self.slug.assets / "eye.png")
        self.assertEqual(eye.size, (32, 32))
        np.testing.assert_array_equal(
            colors[128:160, :32] == 0, np.asarray(eye)[:, :, 3] == 0
        )
        from atlas import GRASS_RECT

        x, y, w, h = GRASS_RECT
        self.assertEqual((w, h), (32, 32))
        grass = colors[y : y + h, x : x + w]
        np.testing.assert_array_equal(
            grass, rgb565(Image.open(self.slug.assets / "grass.png"))
        )
        self.assertGreater(len(np.unique(grass)), 8)
        self.assertLessEqual(len(np.unique(grass)), 16)
        self.assertFalse(np.all(grass[16:] == grass[15:16]))
        self.assertLessEqual(len(np.unique(colors)), 256)

    def test_pupils_face_head_and_cull_back_faces(self):
        for appendage_lod, front_count in ((20, 8), (32, 8), (44, 16)):
            slug = Slug()
            slug.appendage_lod = appendage_lod
            counts = []
            for azimuth in (0, math.pi):
                slug.azimuth = azimuth
                # Body detail is independent; keep the original appendages
                # below descriptor capacity while testing their winding.
                triangles = slug.triangles(0, lod=12)
                pupils = [
                    t
                    for t in triangles
                    if t.texture is None and t.color == 0 and t.light == 1
                ]
                counts.append(len(pupils))
                for tri in pupils:
                    a, b, c = tri.vertices
                    self.assertLess(
                        (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x),
                        0,
                    )
            self.assertEqual(counts, [front_count, 0])

    def test_stalks_are_solid_single_quads(self):
        import serial_fixtures as reference

        original_atlas = reference.ATLAS
        from atlas import decode

        reference.ATLAS = decode(*self.slug.atlas())
        try:
            for seconds in (0, 1, 8, 15, 19.9):
                triangles = self.slug.triangles(seconds)
                records = pack_triangles(triangles)
                stalks = [
                    (tri, record)
                    for tri, record in zip(triangles, records)
                    if tri.texture is None and tri.light != 1
                ]
                self.assertEqual(
                    len(stalks), 4
                )  # two faces per stalk, not duplicates
                faces = {
                    tuple(
                        sorted(
                            (round(v.x, 8), round(v.y, 8), round(v.inv_z, 12))
                            for v in tri.vertices
                        )
                    )
                    for tri, _ in stalks
                }
                self.assertEqual(len(faces), 4)
                image = reference.raster(
                    [record for _, record in stalks], 0x1083
                )
                pixels = image[image != 0x1083]
                self.assertGreater(len(pixels), 0)
                self.assertTrue(np.all(pixels == 0))
                self.assertTrue(
                    all(
                        not tri.color_key and 0 < tri.light <= 1
                        for tri, _ in stalks
                    )
                )
                self.assertTrue(
                    all(
                        v.u == 0 and v.v == 0
                        for tri, _ in stalks
                        for v in tri.vertices
                    )
                )
        finally:
            reference.ATLAS = original_atlas

    def test_solid_pupils_remain_black_through_blink(self):
        import serial_fixtures as reference

        original_atlas = reference.ATLAS
        from atlas import decode

        reference.ATLAS = decode(*self.slug.atlas())
        slug = Slug()
        try:
            for seconds in (0, 4.2, 4.34):
                slug.azimuth = (
                    -seconds * 2 * math.pi / 30
                )  # keep a frontal view during blink
                triangles = slug.triangles(seconds)
                records = pack_triangles(triangles)
                pupils = [
                    record
                    for tri, record in zip(triangles, records)
                    if tri.texture is None
                    and tri.color == 0
                    and tri.light == 1
                ]
                image = reference.raster(pupils, 0x1083)
                pixels = image[image != 0x1083]
                self.assertGreater(len(pixels), 0)
                self.assertTrue(np.all(pixels == 0))
        finally:
            reference.ATLAS = original_atlas

    def test_animation_and_budget(self):
        peak = 0
        supported_peak = 0
        for i in range(720):
            triangles = self.slug.triangles(i / 20)
            self.assertLessEqual(len(triangles), 64)
            self.assertGreater(sum(t.texture == 0 for t in triangles), 12)
            eyes = [t for t in triangles if t.rectangle]
            self.assertEqual(len(eyes), 2)
            self.assertTrue(all(t.color_key and t.texture == 0 for t in eyes))
            pupils = [
                t
                for t in triangles
                if t.texture is None and t.color == 0 and t.light == 1
            ]
            self.assertLessEqual(len(pupils), 8)
            self.assertTrue(all(not t.color_key for t in pupils))
            # The raised ridge has different camera depths within each pupil.
            if pupils:
                self.assertTrue(
                    any(
                        np.ptp([v.inv_z for v in t.vertices]) > 1e-6
                        for t in pupils
                    )
                )
                self.assertTrue(
                    all(
                        v.u == 0 and v.v == 0
                        for t in pupils
                        for v in t.vertices
                    )
                )
            peak = max(peak, budget_bound(pack_triangles(triangles)))
            supported = self.slug.triangles(i / 20, scale=0.30)
            supported_peak = max(
                supported_peak, budget_bound(pack_triangles(supported))
            )
        self.assertLess(peak, 1800)
        self.assertLess(peak, 1750)
        self.assertLess(supported_peak, 1800)
        self.assertEqual(blink(0), 1)
        self.assertEqual(blink(4.2), 0.125)
        self.assertEqual(blink(5), 1)
        print(
            f"PASS {RENDER_WIDTH}-wide supported profile {supported_peak}/1800; default-scale profile {peak}/1800 across 720 poses"
        )

    def test_subframe_budget_margin_across_animation_phases(self):
        # Camera, breathing and joint animation have different periods. Sample
        # between the old 20 Hz grid points and revisit the expensive camera
        # angle with different deformation phases over twenty minutes.
        peak = (0, 0.0)
        for seconds in subframe_budget_times():
            cost = budget_bound(pack_triangles(self.slug.triangles(seconds)))
            peak = max(peak, (cost, seconds))
        self.assertLess(
            peak[0],
            1750,
            f"default scale {DEFAULT_SCALE} needs more budget margin at {peak[1]:.6f}s",
        )
        print(
            f"PASS scale {DEFAULT_SCALE} subframe/multiple-phase estimate: {peak[0]} clocks at {peak[1]:.6f}s"
        )


if __name__ == "__main__":
    unittest.main()
