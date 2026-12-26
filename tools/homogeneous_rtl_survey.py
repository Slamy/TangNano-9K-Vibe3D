#!/usr/bin/env python3
"""Survey bounded mixed-mode descriptor candidates without touching the FPGA."""

import argparse
from collections import Counter
import json
from pathlib import Path
import statistics
import sys
import numpy as np
import tunnel_demo
from homogeneous_rtl_trial import encode_geometry
from vibe3d import prepare_scene


def run(frames, segments):
    original = tunnel_demo.clip_polygon
    stats = Counter()
    savings = []
    visible = []
    try:
        model = tunnel_demo.Tunnel(segments=segments)
        for i in range(frames):
            found = {}

            def capture(points, distance):
                out = original(points, distance)
                if "NEAR" in distance.__code__.co_names and min(
                    p[2] for p in points
                ) < 1 <= max(p[2] for p in points):
                    ctx = sys._getframe(1).f_locals
                    found[(ctx["first"] + ctx["k"], ctx["j"], ctx["half"])] = (
                        points
                    )
                return out

            tunnel_demo.clip_polygon = capture
            triangles = model.triangles(i / 60)
            scene = prepare_scene(triangles, fog=model.fog)
            counts = Counter(tuple(t.cache_key[1:4]) for t in triangles)
            templates = {}
            for triangle, descriptor in zip(triangles, scene.records):
                templates.setdefault(
                    tuple(triangle.cache_key[1:4]), descriptor
                )
            saved = 0
            for key, face in found.items():
                if not counts[key]:
                    continue
                stats["contributing_near_crossing_faces"] += 1
                try:
                    encode_geometry(face, templates[key])
                except (
                    ValueError,
                    AssertionError,
                    OverflowError,
                    np.linalg.LinAlgError,
                ) as error:
                    stats["fallback"] += 1
                    stats["fallback: " + str(error)] += 1
                    continue
                stats["geometry_candidates"] += 1
                if min(p[2] for p in face) <= 0:
                    stats["behind_camera_candidates"] += 1
                if counts[key] > 1:
                    stats["split_faces_replaced"] += 1
                    stats["extra_triangles_removed"] += counts[key] - 1
                    saved += counts[key] - 1
            savings.append(saved)
            visible.append(len(triangles))
    finally:
        tunnel_demo.clip_polygon = original
    return dict(
        frames=frames,
        segments=segments,
        stats=dict(stats),
        mean_visible_triangles_before=statistics.mean(visible),
        mean_triangle_savings=statistics.mean(savings),
        max_triangle_savings=max(savings),
        note="Geometric/descriptor-bound survey only. One plane is taken from the first clipped fan; lighting equivalence, fixed-point pixel coverage, full-scene timing and UART gains are not established by this survey.",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--frames", type=int, default=360)
    p.add_argument("--segments", type=int, choices=(3, 4), default=4)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    if args.frames < 1:
        p.error("frames must be positive")
    text = json.dumps(run(args.frames, args.segments), indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
