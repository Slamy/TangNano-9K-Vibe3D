"""Sphere palette ownership, lighting, update scheduling and wire format."""

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from slug_demo import Slug, prepare_frame, update_eye_lighting
from eye_lighting import EyePaletteUpdates, NORMAL_COUNT
from atlas import decode
from vibe3d import Client, WRITE_TEXTURE, FEATURE_ATLAS


class EyeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.slug = Slug()

    def test_palette_preserves_original_art_and_transparency(self):
        slug = self.slug
        original = decode(*slug._original_atlas)
        original_indices = np.frombuffer(
            slug._original_atlas[0], dtype=np.uint8
        ).reshape(160, 128)
        indices = np.frombuffer(slug.atlas()[0], dtype=np.uint8).reshape(
            160, 128
        )
        mask = np.ones((160, 128), dtype=bool)
        mask[128:160, :32] = False
        used = set(map(int, indices[mask]))
        eye_slots = set(
            range(
                slug.eyes.palette_start, slug.eyes.palette_start + NORMAL_COUNT
            )
        )
        self.assertTrue(used.isdisjoint(eye_slots))
        self.assertLessEqual(max(eye_slots), 255)
        self.assertEqual(NORMAL_COUNT, 24)
        for seconds in (0, 1, 3.75, 7.5, 12):
            image = decode(*slug.atlas(seconds))
            np.testing.assert_array_equal(image[mask], original[mask])
            np.testing.assert_array_equal(
                image[128:160, :32] == 0, original[128:160, :32] == 0
            )
        self.assertFalse(np.array_equal(indices, original_indices))
        self.assertEqual(
            Slug(eye_lighting=False).atlas(), slug._original_atlas
        )

    def test_sphere_normals_and_light_direction(self):
        eye = self.slug.eyes
        np.testing.assert_allclose(np.linalg.norm(eye.normals, axis=1), 1)
        self.assertTrue(np.all(eye.normals[:, 2] >= 0))
        a = np.frombuffer(
            eye.shades((1, 0, 1), 0.25, 0.75), dtype="<u2"
        ).astype(float)
        b = np.frombuffer(
            eye.shades((-1, 0, 1), 0.25, 0.75), dtype="<u2"
        ).astype(float)
        self.assertGreater(
            a[eye.normals[:, 0] > 0.3].mean(),
            a[eye.normals[:, 0] < -0.3].mean(),
        )
        self.assertGreater(
            b[eye.normals[:, 0] < -0.3].mean(),
            b[eye.normals[:, 0] > 0.3].mean(),
        )
        self.assertTrue(
            np.all(
                np.frombuffer(eye.shades((0, 0, -1), 0, 1), dtype="<u2") != 0
            )
        )
        self.assertEqual(Slug(lighting=False).eye_palette(4), b"\xff\xff" * 24)
        self.assertNotEqual(
            self.slug.eye_palette(0), self.slug.eye_palette(3.75)
        )

    def test_eye_lighting_adds_no_geometry(self):
        plain = Slug(eye_lighting=False)
        for seconds in (0, 4.2, 15, 24):
            self.assertEqual(
                self.slug.triangles(seconds), plain.triangles(seconds)
            )
        local = prepare_frame(self.slug, 0.5, 44, 0.6)
        self.assertEqual(local.eye_palette, self.slug.eye_palette(0.5))

    def test_rate_limit_failure_and_palette_command(self):
        client = Client.__new__(Client)
        client._features = FEATURE_ATLAS
        client.command = Mock(return_value=b"\0")
        client.upload_palette(230, b"\x11\x22" * 24)
        self.assertEqual(
            client.command.call_args.args,
            (WRITE_TEXTURE, b"\1\xe6\0\x18" + b"\x11\x22" * 24),
        )
        for start, data in (
            (255, b"1234"),
            (0, b""),
            (0, b"x"),
            (-1, b"12"),
            (0, b"12" * 127),
        ):
            with self.assertRaises(ValueError):
                client.upload_palette(start, data)
        device = Mock()
        update = EyePaletteUpdates(230, b"a" * 48, 30)
        calls = 0
        for i in range(120):
            calls += update.apply(device, i / 60, bytes([i]) * 48)
        self.assertEqual(calls, 60)
        self.assertEqual(device.upload_palette.call_count, 60)
        update = EyePaletteUpdates(230, b"a" * 48, 30)
        device.upload_palette.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            update.apply(device, 0.1, b"b" * 48)
        self.assertEqual(update.previous, b"a" * 48)
        self.assertFalse(
            EyePaletteUpdates(230, b"a" * 48, 0).apply(device, 0.1, b"b" * 48)
        )

    def test_profile_includes_palette_ack_and_bytes(self):
        device = Mock()
        device.capabilities = {"baud": 3000000}
        device.last_profile = dict(
            submit_ms=16.0,
            submit_cpu_ms=0.2,
            tx_bytes=2300,
            rx_bytes=17,
            ack_wait_ms=12.0,
        )
        device._command_profile = dict(
            tx_bytes=63, rx_bytes=11, ack_wait_ms=0.7, write_ms=0.1, retries=0
        )
        frame = prepare_frame(self.slug, 0.1, 44, 0.6)
        update_eye_lighting(
            device, EyePaletteUpdates(230, b"\0" * 48, 30), frame
        )
        self.assertEqual(device.last_profile["tx_bytes"], 2363)
        self.assertEqual(device.last_profile["rx_bytes"], 28)
        self.assertEqual(device.last_profile["eye_updates"], 1)
        self.assertEqual(device.last_profile["frame_submit_ms"], 16.0)
        self.assertAlmostEqual(device.last_profile["wire_min_ms"], 2363 / 300)


if __name__ == "__main__":
    unittest.main()
