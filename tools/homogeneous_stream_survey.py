#!/usr/bin/env python3
"""Offline comparison of baseline and prototype scene-update wire sizes.

The prototype deliberately still clips/prepares the baseline scene first and
then substitutes eligible descriptors. Results do not imply visual equality.
"""

import argparse
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import statistics
import sys
import time
import numpy as np
import tunnel_demo
from frame_codec import prepare_transfer, transfer_payload
from homogeneous_rtl_trial import encode_geometry
from vibe3d import (
    Vertex,
    Triangle,
    prepare_scene,
    bin_packets,
    FRAME_STREAM,
    encode_packet,
    FEATURE_HOMOGENEOUS,
)


def run(frames, segments):
    model = tunnel_demo.Tunnel(segments=segments)
    original = tunnel_demo.clip_polygon
    old_base = new_base = None
    stats = Counter()
    old_sizes = []
    new_sizes = []
    old_ms = []
    new_ms = []
    try:
        for frame in range(frames):
            capture = {}
            common_start = time.process_time()

            def grab(points, distance):
                out = original(points, distance)
                if "NEAR" in distance.__code__.co_names and min(
                    p[2] for p in points
                ) < 1 <= max(p[2] for p in points):
                    ctx = sys._getframe(1).f_locals
                    capture[
                        (ctx["first"] + ctx["k"], ctx["j"], ctx["half"])
                    ] = points
                return out

            tunnel_demo.clip_polygon = grab
            triangles = model.triangles(frame / 60)
            visible = len(triangles)
            if segments == 4:
                empty = Vertex(0, 0, 0.001)
                triangles.extend(
                    Triangle(
                        (empty, empty, empty),
                        texture=None,
                        color=0,
                        cache_key=("tunnel-empty", i),
                    )
                    for i in range(max(0, 65 - visible))
                )
            scene = prepare_scene(triangles, fog=model.fog)
            common_ms = (time.process_time() - common_start) * 1000
            old_start = time.process_time()
            old_transfer = prepare_transfer(scene, old_base, frame)
            old_size = (
                len(
                    encode_packet(
                        FRAME_STREAM, frame, transfer_payload(old_transfer)
                    )
                )
                + 1
            )
            baseline_ms = common_ms + (time.process_time() - old_start) * 1000
            new_start = time.process_time()
            counts = Counter(
                tuple(t.cache_key[1:4])
                for t in triangles
                if t.cache_key[0] == "tunnel"
            )
            records = []
            keys = []
            handled = set()
            failed = set()
            for triangle, descriptor in zip(triangles, scene.records):
                if triangle.cache_key[0] != "tunnel":
                    records.append(descriptor)
                    keys.append(triangle.cache_key)
                    continue
                key = tuple(triangle.cache_key[1:4])
                if key in handled:
                    continue
                if key in capture and counts[key] > 1 and key not in failed:
                    try:
                        candidate, _, _ = encode_geometry(
                            capture[key], descriptor
                        )
                        records.append(candidate)
                        keys.append(("homogeneous",) + key)
                        handled.add(key)
                        stats["replaced_sources"] += 1
                        stats["removed_triangles"] += counts[key] - 1
                        continue
                    except (
                        ValueError,
                        AssertionError,
                        OverflowError,
                        np.linalg.LinAlgError,
                    ):
                        stats["fallback_sources"] += 1
                        failed.add(key)
                records.append(descriptor)
                keys.append(triangle.cache_key)
            if segments == 4:
                empty_record = next(
                    (
                        d
                        for t, d in zip(triangles, scene.records)
                        if t.cache_key[0] == "tunnel-empty"
                    ),
                    None,
                )
                if empty_record is None:
                    empty = Vertex(0, 0, 0.001)
                    empty_record = prepare_scene(
                        [
                            Triangle(
                                (empty, empty, empty), texture=None, color=0
                            )
                        ]
                    ).records[0]
                while len(records) < 65:
                    keys.append(("trial-empty", len(records)))
                    records.append(empty_record)
            trial = replace(
                scene,
                records=tuple(records),
                bins=tuple(bin_packets(records)),
                cache_keys=tuple(keys),
                features=scene.features | FEATURE_HOMOGENEOUS,
            )
            new_transfer = prepare_transfer(trial, new_base, frame)
            new_size = (
                len(
                    encode_packet(
                        FRAME_STREAM, frame, transfer_payload(new_transfer)
                    )
                )
                + 1
            )
            prototype_ms = common_ms + (time.process_time() - new_start) * 1000
            if frame:
                old_sizes.append(old_size)
                new_sizes.append(new_size)
                old_ms.append(baseline_ms)
                new_ms.append(prototype_ms)
            old_base = scene
            new_base = trial
    finally:
        tunnel_demo.clip_polygon = original
    return dict(
        frames=frames,
        segments=segments,
        stats=dict(stats),
        baseline_mean_bytes=statistics.mean(old_sizes),
        prototype_mean_bytes=statistics.mean(new_sizes),
        baseline_max_bytes=max(old_sizes),
        prototype_max_bytes=max(new_sizes),
        baseline_mean_cpu_ms=statistics.mean(old_ms),
        prototype_mean_cpu_ms=statistics.mean(new_ms),
        note="Offline sequential CPU and request-byte measurements at 60 FPS sample times, excluding USB and FPGA; prototype still pays for original clipping and may change pixels. First keyframe excluded.",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--frames", type=int, default=360)
    p.add_argument("--segments", type=int, choices=(3, 4), default=4)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    if args.frames < 2:
        p.error("at least two frames are required")
    text = json.dumps(run(args.frames, args.segments), indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
