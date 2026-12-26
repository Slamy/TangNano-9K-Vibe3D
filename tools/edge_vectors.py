#!/usr/bin/env python3
"""Generate bounded Euclidean edge steps for the standalone RTL test."""

from pathlib import Path
import random
from incremental_edges import EdgeWalker

r = random.Random(38491)
lines = []
for _ in range(25000):
    x0, x1 = r.randrange(5121), r.randrange(5121)
    y0, y1 = r.randrange(7681), r.randrange(7681)
    if y0 == y1:
        continue
    first = max(0, (min(y0, y1) + 7) // 16)
    last = min(479, (max(y0, y1) - 9) // 16)
    if first >= last:
        continue
    line = r.randrange(first, last)
    e = EdgeWalker.from_edge(x0, y0, x1, y1, line)
    before = (
        e.quotient,
        e.remainder,
        e.step_quotient,
        e.step_remainder,
        e.denominator,
        int(y0 > y1),
    )
    e.advance()
    lines.append(
        " ".join(
            map(str, (*before, e.quotient, e.remainder, e.bound(y0 > y1)))
        )
    )
Path("build/edge-vectors.txt").write_text("\n".join(lines) + "\n")
