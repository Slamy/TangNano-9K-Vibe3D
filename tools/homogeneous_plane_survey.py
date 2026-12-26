#!/usr/bin/env python3
"""Conservative exact-plane compatibility survey for clipped tunnel fans."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import struct
import sys
import numpy as np
import tunnel_demo
from homogeneous_rtl_trial import encode_geometry, signed
from vibe3d import prepare_scene


def attributes(record):
    w = struct.unpack("<24I", record)
    ox = w[1] & 0x3FFF
    oy = (w[1] >> 16) & 0x1FFF
    result = []
    for i in range(3):
        gx = signed(w[11 + 2 * i], 32)
        gy = signed(w[12 + 2 * i], 32)
        base = w[2 + i] & 0x3FFFF
        result.append((gx, gy, (base << 16) - gx * ox - gy * oy))
    gouraud = (w[17] & 1) != ((w[17] >> 1) & 1)
    if gouraud:
        v = (
            ((w[2] >> 18) & 16383)
            | (((w[3] >> 18) & 16383) << 14)
            | (((w[4] >> 18) & 16383) << 28)
            | (((w[17] >> 4) & 0xFFFFFFF) << 42)
            | (((w[1] >> 14) & 3) << 70)
            | (((w[1] >> 29) & 3) << 72)
        )
        light = (
            "g",
            signed(v & 0xFFFFFFFF, 32),
            signed((v >> 32) & 0x1FFFFF, 21),
            signed((v >> 53) & 0x1FFFFF, 21),
        )
    else:
        light = ("flat", (w[17] >> 24) & 255)
    return result[0], (result[1], result[2]), light


def run(frames, segments):
    original = tunnel_demo.clip_polygon
    stats = Counter()
    try:
        model = tunnel_demo.Tunnel(segments=segments)
        for i in range(frames):
            faces = {}

            def capture(points, distance):
                out = original(points, distance)
                if "NEAR" in distance.__code__.co_names and min(
                    p[2] for p in points
                ) < 1 <= max(p[2] for p in points):
                    ctx = sys._getframe(1).f_locals
                    faces[(ctx["first"] + ctx["k"], ctx["j"], ctx["half"])] = (
                        points
                    )
                return out

            tunnel_demo.clip_polygon = capture
            triangles = model.triangles(i / 60)
            scene = prepare_scene(triangles, fog=model.fog)
            groups = defaultdict(list)
            for triangle, record in zip(triangles, scene.records):
                groups[tuple(triangle.cache_key[1:4])].append(record)
            for key, face in faces.items():
                records = groups[key]
                if len(records) < 2:
                    continue
                try:
                    encode_geometry(face, records[0])
                except (
                    ValueError,
                    AssertionError,
                    OverflowError,
                    np.linalg.LinAlgError,
                ):
                    continue
                stats["candidate_split_faces"] += 1
                a = [attributes(record) for record in records]
                q = all(x[0] == a[0][0] for x in a[1:])
                uv = all(x[1] == a[0][1] for x in a[1:])
                light = all(x[2] == a[0][2] for x in a[1:])
                stats["identical_depth_plane"] += q
                stats["identical_uv_planes"] += uv
                stats["identical_light_plane"] += light
                stats["all_planes_identical"] += q and uv and light
    finally:
        tunnel_demo.clip_polygon = original
    return dict(
        frames=frames,
        segments=segments,
        stats=dict(stats),
        note="Conservative bit-identical global plane test only; a non-identical plane may still produce the same sampled pixels. Coverage and scanline cost are not measured.",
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
