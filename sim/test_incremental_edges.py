#!/usr/bin/env python3
"""Compare incremental bounds with exact top-left edge clipping."""

from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from incremental_edges import EdgeWalker


class EdgeTests(unittest.TestCase):
    def test_exact_bounds_across_random_edges_and_lines(self):
        rng = random.Random(741984)
        edges = [
            (0, 0, 5120, 7680),
            (5120, 7680, 0, 0),
            (0, 0, 5120, 1),
            (5120, 1, 0, 0),
            (0, 7680, 5120, 0),
        ]
        edges += [
            (
                rng.randrange(5121),
                rng.randrange(7681),
                rng.randrange(5121),
                rng.randrange(7681),
            )
            for _ in range(5000)
        ]
        for x0, y0, x1, y1 in edges:
            if y0 == y1:
                continue
            first = max(0, (min(y0, y1) - 8 + 15) // 16)
            last = min(479, (max(y0, y1) - 9) // 16)
            if first > last:
                continue
            walker = EdgeWalker.from_edge(x0, y0, x1, y1, first)
            a = y0 - y1
            b = x1 - x0
            den = abs(a) * 16
            inclusive = y1 < y0
            for y in range(first, last + 1):
                d = (
                    b * (y * 16 + 8)
                    + x0 * y1
                    - x1 * y0
                    - (not inclusive)
                    + a * 8
                )
                numerator = -d if a > 0 else d
                expected = (
                    -((-numerator) // den) if a > 0 else numerator // den
                )
                self.assertEqual(
                    walker.bound(a > 0), expected, (x0, y0, x1, y1, y)
                )
                self.assertTrue(0 <= walker.remainder < den)
                walker.advance()


if __name__ == "__main__":
    unittest.main()
