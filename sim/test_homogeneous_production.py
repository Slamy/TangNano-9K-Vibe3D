"""Negotiated homogeneous descriptors, conservative bounds and fallback."""

from collections import defaultdict
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from frame_codec import decode_transfer, transfer_payload
from homogeneous import encode_geometry, validate_planes
from homogeneous_plane_survey import attributes
from homogeneous_rtl_trial import encode_geometry as trial_encode
from tunnel_demo import Tunnel, prepare_frame
from vibe3d import FEATURE_HOMOGENEOUS, pack_triangles, prepare_scene


class HomogeneousProductionTests(unittest.TestCase):
    def test_tunnel_defaults_to_stable_clipped_path(self):
        default = prepare_frame(Tunnel(segments=4), 0, generation=0)
        clipped = prepare_frame(
            Tunnel(segments=4, homogeneous=False), 0, generation=0
        )
        self.assertEqual(default.scene.records, clipped.scene.records)
        self.assertFalse(default.scene.features & FEATURE_HOMOGENEOUS)

    def test_selected_descriptors_match_experiment_and_preserve_inputs(self):
        model = Tunnel(segments=4)
        accepted = 0
        for i in range(24):
            triangles, faces = model.triangles(i / 60, return_faces=True)
            scene = prepare_scene(triangles, fog=model.fog)
            groups = defaultdict(list)
            for triangle, record in zip(triangles, scene.records):
                groups[tuple(triangle.cache_key[1:4])].append(record)
            for key, face in faces.items():
                records = groups[key]
                if len(records) < 2:
                    continue
                original = records[0]
                try:
                    candidate = encode_geometry(face, original)
                except ValueError:
                    continue
                expected, _, _ = trial_encode(face, original)
                self.assertEqual(candidate, expected)
                self.assertEqual(original, records[0])
                accepted += 1
        self.assertGreater(accepted, 0)

    def test_extrapolation_outside_fixed_point_falls_back(self):
        w = [0] * 24
        w[2] = w[3] = w[4] = 10000
        poly = [(0, 0), (640, 0), (640, 480), (0, 480)]
        validate_planes(w, poly, 0, 479)
        w[11] = 0x7FFFFFFF
        with self.assertRaisesRegex(ValueError, "extrapolation"):
            validate_planes(w, poly, 0, 479)

    def test_rejected_candidates_keep_geometry_and_share_source_planes(self):
        expected = prepare_frame(
            Tunnel(segments=4, homogeneous=False), 0, generation=0
        )
        with patch(
            "homogeneous.encode_geometry",
            side_effect=ValueError("not representable"),
        ):
            actual = prepare_frame(
                Tunnel(segments=4, homogeneous=True), 0, generation=0
            )
        self.assertEqual(actual.scene.bins, expected.scene.bins)
        self.assertEqual(actual.scene.cache_keys, expected.scene.cache_keys)
        self.assertEqual(actual.scene.features, expected.scene.features)
        self.assertEqual(
            actual.visible_primitives, expected.visible_primitives
        )
        groups = defaultdict(list)
        for key, record in zip(actual.scene.cache_keys, actual.scene.records):
            if key[0] == "tunnel":
                groups[key[1:4]].append(record)
        shared = 0
        for records in groups.values():
            if len(records) > 1 and all(
                attributes(r) == attributes(records[0]) for r in records[1:]
            ):
                shared += 1
        self.assertGreater(shared, 0)
        self.assertEqual(
            decode_transfer(transfer_payload(actual.transfer), None, 0)[0],
            actual.scene.records,
        )

    def test_scene_flag_follows_switches(self):
        model = Tunnel(segments=4)
        base = None
        for generation, (t, enabled) in enumerate(
            ((0.0, False), (0.0, True), (3.0, True), (3.0, False))
        ):
            model.homogeneous = enabled
            frame = prepare_frame(model, t, base, generation)
            payload = transfer_payload(frame.transfer)
            self.assertEqual(
                bool(payload[0] & 4),
                bool(frame.scene.features & FEATURE_HOMOGENEOUS),
            )
            self.assertEqual(
                decode_transfer(payload, base, generation)[0],
                frame.scene.records,
            )
            base = frame.scene

    def test_representation_change_has_no_large_texture_or_light_jump(self):
        import numpy as np

        model = Tunnel(homogeneous=True)
        key = ("homogeneous", 0, 0, 0)
        lo, hi = 9 / 60, 10 / 60

        def merged(t):
            return key in prepare_frame(model, t).scene.cache_keys

        self.assertNotEqual(merged(lo), merged(hi))
        before = merged(lo)
        for _ in range(24):
            mid = (lo + hi) / 2
            if merged(mid) == before:
                lo = mid
            else:
                hi = mid
        a = np.asarray(model.image(lo))
        b = np.asarray(model.image(hi))
        # A previous first-fan interpolation changed 452 pixels here even
        # though the camera moved less than a nanosecond's worth of animation.
        self.assertLess(np.count_nonzero(np.any(a != b, axis=2)), 200)

    def test_near_plane_entry_has_no_large_interpolation_jump(self):
        import numpy as np

        model = Tunnel(homogeneous=True)
        # This face enters the near plane between the two times. Previously,
        # switching the interpolation model changed over a thousand pixels.
        a = np.asarray(model.image(2.5431978523731233))
        b = np.asarray(model.image(2.543197853366534))
        self.assertLess(np.count_nonzero(np.any(a != b, axis=2)), 200)

    def test_homogeneous_faces_cover_original_quantized_triangles(self):
        import numpy as np
        from homogeneous_reference import homogeneous_mask, triangle_mask

        checked = 0
        for segments, seconds in (
            (3, 0.0),
            (3, 0.15),
            (3, 1.0),
            (3, 2.0),
            (3, 3.0),
            (3, 5.0),
            (4, 0.0),
            (4, 1.0),
            (4, 3.0),
        ):
            model = Tunnel(segments=segments, homogeneous=True)
            triangles = model.triangles(seconds)
            groups = defaultdict(list)
            for triangle, raw in zip(triangles, pack_triangles(triangles)):
                groups[triangle.cache_key[1:4]].append(raw)
            scene = prepare_frame(model, seconds).scene
            for key, record in zip(scene.cache_keys, scene.records):
                if key[0] != "homogeneous":
                    continue
                covered = homogeneous_mask(record)
                for raw in groups[key[1:]]:
                    self.assertFalse(
                        np.any(triangle_mask(raw) & ~covered),
                        f"missing pixels for {key} at {seconds}",
                    )
                checked += 1
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
