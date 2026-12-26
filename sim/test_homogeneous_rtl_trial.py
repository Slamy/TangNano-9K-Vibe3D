"""Deterministic tests for the isolated homogeneous RTL fixture encoder."""

from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from homogeneous_rtl_trial import capture_frames, encode_geometry
from tunnel_demo import Tunnel, prepare_frame


class HomogeneousRTLTrialTests(unittest.TestCase):
    def test_marker_and_conservative_edge_estimates(self):
        groups, stats = capture_frames()
        self.assertGreater(stats["behind_camera_candidate"], 0)
        checked = 0
        for group in groups:
            for _, _, record, edges, bounds, _ in group:
                w = struct.unpack("<24I", record)
                marker = ((w[19] >> 28) << 5) | (w[18] >> 27)
                self.assertEqual(marker, 480)
                for j, (A, B, C) in enumerate(edges):
                    if not A:
                        continue
                    slope = w[18 + 2 * j] & 0x7FFFFFF
                    if slope & (1 << 26):
                        slope -= 1 << 27
                    origin = w[19 + 2 * j] & 0xFFFFFFF
                    if origin & (1 << 27):
                        origin -= 1 << 28
                    first = ((w[19 + 2 * j] >> 28) << 5) | (
                        w[18 + 2 * j] >> 27
                    )
                    for y in range(bounds[0], bounds[1] + 1):
                        estimate = (origin + slope * (y - first)) // 65536
                        exact = (-(B * (y * 16 + 8) + C + A * 8)) // (A * 16)
                        self.assertLessEqual(estimate, exact)
                        self.assertLessEqual(exact - estimate, 1)
                    checked += 1
        self.assertGreater(checked, 0)

    def test_visible_near_cut_falls_back(self):
        face = (
            (-0.1, 0, 0.5, 0, 0, 0.2),
            (1, 1, 3, 1, 0, 0.8),
            (-1, -1, 3, 0, 1, 0.4),
        )
        with self.assertRaisesRegex(ValueError, "near clipping"):
            encode_geometry(face)

    def test_lighting_fit_preserves_descriptor_geometry(self):
        from homogeneous_lighting_trial import fit_light, replace_light
        from vibe3d import Vertex, Triangle, prepare_scene

        face = (
            (-1.0, 1.0, 3.0, 0.0, 0.0, 0.2),
            (1.0, 1.0, 3.0, 1.0, 0.0, 0.8),
            (-1.0, -1.0, 3.0, 0.0, 1.0, 0.4),
        )
        origin, gx, gy = fit_light(face)
        for x, y, z, u, v, g in face:
            screen_x = 320 + 320 * x / z
            screen_y = 240 - 320 * y / z
            self.assertAlmostEqual(
                (origin + gx * screen_x + gy * screen_y) / 65536,
                g,
                delta=0.006,
            )
        tri = Triangle(
            (
                Vertex(10, 10, 0.2, 0, 0, 0.2),
                Vertex(300, 10, 0.2, 1, 0, 0.8),
                Vertex(10, 300, 0.2, 0, 1, 0.4),
            ),
            gouraud=True,
            wrap=(0, 0, 128, 128),
        )
        before = prepare_scene([tri]).records[0]
        after = replace_light(before, (origin, gx, gy))
        a = struct.unpack("<24I", before)
        b = struct.unpack("<24I", after)
        for index in (
            0,
            5,
            6,
            7,
            8,
            9,
            10,
            11,
            12,
            13,
            14,
            15,
            16,
            18,
            19,
            20,
            21,
            22,
            23,
        ):
            self.assertEqual(a[index], b[index])
        for index in (2, 3, 4):
            self.assertEqual(a[index] & 0x3FFFF, b[index] & 0x3FFFF)
        self.assertEqual(a[1] & 0x80000000, b[1] & 0x80000000)
        self.assertEqual(a[17] & 15, b[17] & 15)

    def test_stream_survey_preserves_feature_state(self):
        from homogeneous_stream_survey import run

        result = run(3, 4)
        self.assertGreater(result["baseline_mean_bytes"], 0)
        self.assertGreater(result["prototype_mean_bytes"], 0)
        self.assertGreater(result["stats"]["replaced_sources"], 0)

    def test_conservative_plane_survey(self):
        from homogeneous_plane_survey import attributes, run

        scene = prepare_frame(Tunnel(segments=4), 0).scene
        self.assertEqual(
            attributes(scene.records[0]), attributes(scene.records[0])
        )
        result = run(4, 4)
        stats = result["stats"]
        self.assertGreater(stats["candidate_split_faces"], 0)
        self.assertLessEqual(
            stats["all_planes_identical"], stats["identical_depth_plane"]
        )
        self.assertLessEqual(
            stats["all_planes_identical"], stats["identical_uv_planes"]
        )
        self.assertLessEqual(
            stats["all_planes_identical"], stats["identical_light_plane"]
        )

    def test_isolated_patch_and_survey(self):
        from setup_homogeneous_rtl import patch_renderer, patch_fragments
        from homogeneous_rtl_survey import run

        root = Path(__file__).resolve().parents[1]
        renderer = (root / "rtl/renderer.sv").read_text()
        fragments = (root / "rtl/fragments.sv").read_text()
        self.assertEqual(patch_renderer(renderer), renderer)
        self.assertIn("fog_partial", patch_fragments(fragments))
        self.assertIn("homogeneous_enabled", renderer)
        result = run(2, 4)
        self.assertGreater(result["stats"]["geometry_candidates"], 0)
        self.assertGreater(result["stats"]["behind_camera_candidates"], 0)

    def test_regular_tunnel_descriptors_do_not_use_marker(self):
        for t in (0.0, 1.5, 3.0):
            scene = prepare_frame(
                Tunnel(segments=4, homogeneous=False), t
            ).scene
            for record in scene.records:
                w = struct.unpack("<24I", record)
                self.assertNotEqual(((w[19] >> 28) << 5) | (w[18] >> 27), 480)


if __name__ == "__main__":
    unittest.main()
