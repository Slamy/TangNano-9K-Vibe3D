"""Anamorphic demo projection and streamed-frame checks."""

from pathlib import Path
import sys
import unittest
from concurrent.futures import ProcessPoolExecutor
import multiprocessing

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from display_aspect import horizontal_factor, preview_width
from vibe3d import GPU_80, GPU_106, RENDER_WIDTH, prepare_scene
from slug_demo import Slug
from tunnel_demo import Tunnel, prepare_frame as tunnel_frame
from terrain_demo import Terrain
from shadow_demo import ShadowScene, prepare_frame as shadow_frame
from triangles_demo import RotatingTriangles, prepare_frame as triangles_frame
from cube_demo import cube


class AspectTests(unittest.TestCase):
    def test_aspect_values(self):
        self.assertEqual(horizontal_factor("4:3"), 1)
        self.assertAlmostEqual(horizontal_factor("16:9"), 640 / 854)
        self.assertEqual(preview_width("16:9"), 854)
        with self.assertRaises(ValueError):
            horizontal_factor("bad")

    def compare_projected(self, normal, wide, kind):
        a = {
            t.cache_key: t
            for t in normal
            if t.cache_key and t.cache_key[0] == kind
        }
        b = {
            t.cache_key: t
            for t in wide
            if t.cache_key and t.cache_key[0] == kind
        }
        matches = 0
        for key in a.keys() & b.keys():
            for x, y in zip(a[key].vertices, b[key].vertices):
                # Ignore clipped vertices, which need not share endpoints.
                if min(x.x, y.x) <= 1 or max(x.x, y.x) >= RENDER_WIDTH - 1:
                    continue
                if abs(x.y - y.y) > 1e-6 or abs(x.inv_z - y.inv_z) > 1e-7:
                    continue
                self.assertAlmostEqual(
                    y.x,
                    RENDER_WIDTH / 2 + (x.x - RENDER_WIDTH / 2) * 640 / 854,
                    places=5,
                )
                matches += 1
        self.assertGreater(matches, 0)

    def test_shapes_are_squeezed_before_clipping(self):
        self.compare_projected(
            Slug().triangles(0), Slug(aspect="16:9").triangles(0), "body"
        )
        self.compare_projected(
            ShadowScene().triangles(0),
            ShadowScene(aspect="16:9").triangles(0),
            "object",
        )
        self.compare_projected(
            Terrain().triangles(0),
            Terrain(aspect="16:9").triangles(0),
            "terrain",
        )
        # The screen-space triangle demo retains its grid layout, but narrows each shape.
        a = RotatingTriangles().triangles(0)[0]
        b = RotatingTriangles(aspect="16:9").triangles(0)[0]
        self.assertAlmostEqual(
            b.vertices[1].x - b.vertices[0].x,
            (a.vertices[1].x - a.vertices[0].x) * 640 / 854,
        )
        normal = cube(0)
        wide = cube(0, aspect="16:9")
        self.assertEqual(len(normal), len(wide))
        for a, b in zip(normal, wide):
            for x, y in zip(a.vertices, b.vertices):
                self.assertAlmostEqual(
                    y.x,
                    RENDER_WIDTH / 2 + (x.x - RENDER_WIDTH / 2) * 640 / 854,
                )

    def test_tunnel_homogeneous_coordinates_match_projection(self):
        normal = Tunnel(homogeneous=True)
        wide = Tunnel(homogeneous=True, aspect="16:9")
        for t in (0.0, 1.1, 3.0):
            _, a = normal.triangles(t, return_faces=True)
            _, b = wide.triangles(t, return_faces=True)
            self.assertTrue(a.keys() == b.keys())
            for key in a:
                for x, y in zip(a[key], b[key]):
                    self.assertAlmostEqual(y[0], x[0] * 640 / 854)
                    self.assertEqual(y[1:], x[1:])
            tunnel_frame(wide, t)

    def test_wide_scenes_and_worker_arguments(self):
        for config in (GPU_80, GPU_106):
            shadow = ShadowScene(config, "16:9")
            slug = Slug(
                config=config, wireframe=config == GPU_106, aspect="16:9"
            )
            terrain = Terrain(config=config, aspect="16:9")
            for seconds in (0, 3, 6):
                for triangles in (
                    shadow.triangles(seconds),
                    slug.triangles(seconds),
                    terrain.triangles(seconds),
                    RotatingTriangles(config, "16:9").triangles(seconds),
                    cube(seconds, aspect="16:9"),
                ):
                    prepare_scene(triangles, config=config)
        with ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            scene, *_ = pool.submit(
                shadow_frame, 0, None, 0, GPU_80, "16:9"
            ).result()
            self.assertEqual(
                scene.records,
                shadow_frame(0, None, 0, GPU_80, "16:9")[0].records,
            )
            scene, *_ = pool.submit(
                triangles_frame, 0, None, 0, GPU_80, "16:9"
            ).result()
            self.assertEqual(
                scene.records,
                triangles_frame(0, None, 0, GPU_80, "16:9")[0].records,
            )


if __name__ == "__main__":
    unittest.main()
