"""Tests for the experimental, offline homogeneous-edge geometry probe."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from homogeneous_probe import analyze, run


class HomogeneousProbeTests(unittest.TestCase):
    def test_behind_camera_vertex_with_offscreen_near_cut(self):
        face = (
            (
                -3.541139625508027,
                2.9369574622653065,
                -1.4483184705765886,
                0,
                0,
                0.2,
            ),
            (
                -0.7294405732603142,
                -0.5697135880844635,
                6.147857770474276,
                1,
                0,
                0.7,
            ),
            (
                -1.0432807642988404,
                -2.5586794165303903,
                7.049137381437254,
                0,
                1,
                0.4,
            ),
        )
        result = analyze(face)
        self.assertIsNotNone(result)
        self.assertLess(result["symmetric_difference"], 1e-5)
        self.assertGreater(result["candidate_min_q"], 0)
        self.assertLessEqual(result["candidate_max_q"], 1 + 1e-8)
        for field in ("inverse_depth_residual", "uq_residual", "vq_residual"):
            self.assertLess(result[field], 1e-10)
        # Geometry equality does not imply equality of the old fan lighting.
        self.assertGreater(result["visible_light_error"], 1 / 128)

    def test_visible_near_cut_requires_an_additional_constraint(self):
        face = (
            (-0.1, 0, 0.5, 0, 0, 0.2),
            (1, 1, 3, 1, 0, 0.8),
            (-1, -1, 3, 0, 1, 0.4),
        )
        result = analyze(face)
        self.assertGreater(result["symmetric_difference"], 100)
        self.assertGreater(result["candidate_max_q"], 1)

    def test_tunnel_sample_and_monkeypatch_restoration(self):
        import tunnel_demo

        original = tunnel_demo.clip_polygon
        result = run(4, 4)
        self.assertIs(tunnel_demo.clip_polygon, original)
        stats = result["stats"]
        self.assertGreater(stats["behind_camera_faces"], 0)
        self.assertGreater(stats["three_edges_match"], 0)
        self.assertEqual(stats.get("three_edges_differ", 0), 0)


if __name__ == "__main__":
    unittest.main()
