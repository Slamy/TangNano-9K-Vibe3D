"""Check ordered quantization's image, endpoint and spatial invariants."""

from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from vibe3d import Triangle, Vertex, pack_triangles
from terrain_demo import Terrain
from serial_fixtures import raster, DITHER_RANK


class DitherTests(unittest.TestCase):
    def test_exact_native_colors_are_unchanged(self):
        for color in (0, 0xFFFF, 0xF800, 0x07E0, 0x001F, 0x4208):
            ts = [
                Triangle(
                    (
                        Vertex(8, 8, 0.2, color=color),
                        Vertex(240, 8, 0.2, color=color),
                        Vertex(8, 240, 0.2, color=color),
                    ),
                    texture=None,
                )
            ]
            records = pack_triangles(ts)
            self.assertTrue(
                np.array_equal(raster(records), raster(records, dither=False))
            )

    def test_lit_color_mean_and_pattern(self):
        t = Triangle(
            (Vertex(0, 0, 0.2), Vertex(240, 0, 0.2), Vertex(0, 240, 0.2)),
            texture=None,
            color=0xFFFF,
            light=0.5,
        )
        a = raster(pack_triangles([t]))
        b = raster(pack_triangles([t]), dither=False)
        tile = a[16:20, 16:20]
        self.assertAlmostEqual(float(np.mean(tile >> 11)), 15.5)
        self.assertAlmostEqual(float(np.mean((tile >> 5) & 63)), 31.5)
        self.assertAlmostEqual(float(np.mean(tile & 31)), 15.5)
        self.assertTrue(
            np.array_equal(tile >> 11, 15 + (DITHER_RANK[16:20, 16:20] < 8))
        )
        self.assertFalse(np.array_equal(a, b))

    def test_terrain_retains_coverage_and_reproducibility(self):
        records = pack_triangles(Terrain(vertex_colors=True).triangles(0))
        a = raster(records, 0x0843)
        b = raster(records, 0x0843, dither=False)
        self.assertTrue(np.array_equal(a, raster(records, 0x0843)))
        self.assertTrue(np.array_equal(a == 0x0843, b == 0x0843))
        delta = np.stack(
            (
                (a >> 11).astype(int) - (b >> 11),
                ((a >> 5) & 63).astype(int) - ((b >> 5) & 63),
                (a & 31).astype(int) - (b & 31),
            )
        )
        self.assertGreater(int(np.count_nonzero(delta)), 1000)
        self.assertTrue(np.all((delta == 0) | (delta == 1)))


if __name__ == "__main__":
    unittest.main()
