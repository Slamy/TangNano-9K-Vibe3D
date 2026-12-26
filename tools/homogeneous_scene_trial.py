#!/usr/bin/env python3
"""Full-frame, mixed normal/homogeneous tunnel RTL comparison fixtures.

Uses the original scene's depth scale and first clipped-fan lighting plane.
This is an isolated experiment, not a production client or complete encoder.
"""

from collections import Counter
from dataclasses import replace
from pathlib import Path
import struct
import sys
import numpy as np
import tunnel_demo
from atlas import decode
from frame_codec import prepare_transfer, transfer_payload
from homogeneous_rtl_trial import encode_geometry, coverage, textured_reference
from vibe3d import (
    Vertex,
    Triangle,
    prepare_scene,
    pack_triangles,
    bin_packets,
    FRAME_STREAM,
    GET_FEATURES,
    WRITE_TEXTURE,
    atlas_packets,
    encode_packet,
    FEATURE_HOMOGENEOUS,
)
import serial_fixtures as reference

OUT = Path("build/homogeneous-rtl")


def triangle_mask(raw):
    p = [struct.unpack_from("<hhIII", raw, 2 + i * 16) for i in range(3)]
    x, y = zip(*(v[:2] for v in p))
    if (x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0]) < 16:
        return np.zeros((480, 640), bool)
    mask = np.ones((480, 640), bool)
    for a, b in ((0, 1), (1, 2), (2, 0)):
        A = y[a] - y[b]
        B = x[b] - x[a]
        inclusive = y[b] < y[a] or (y[b] == y[a] and x[b] > x[a])
        C = x[a] * y[b] - x[b] * y[a] - (not inclusive)
        mask &= A * reference.SX + B * reference.SY + C >= 0
    return mask


def capture_scene(seconds):
    model = tunnel_demo.Tunnel(segments=4)
    found = {}
    orig = tunnel_demo.clip_polygon

    def capture(points, distance):
        out = orig(points, distance)
        if "NEAR" in distance.__code__.co_names and min(
            p[2] for p in points
        ) < 1 <= max(p[2] for p in points):
            v = sys._getframe(1).f_locals
            found[(v["first"] + v["k"], v["j"], v["half"])] = points
        return out

    try:
        tunnel_demo.clip_polygon = capture
        triangles = model.triangles(seconds)
    finally:
        tunnel_demo.clip_polygon = orig
    visible = len(triangles)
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
    raw = pack_triangles(triangles)
    scene = prepare_scene(triangles, fog=model.fog)
    counts = Counter(
        tuple(t.cache_key[1:4])
        for t in triangles
        if t.cache_key[0] == "tunnel"
    )
    specs = []
    handled = set()
    stats = Counter()
    for triangle, packed, descriptor in zip(triangles, raw, scene.records):
        if triangle.cache_key[0] != "tunnel":
            continue
        key = tuple(triangle.cache_key[1:4])
        if key in handled:
            continue
        if key in found and counts[key] > 1:
            try:
                candidate, edges, bounds = encode_geometry(
                    found[key], descriptor
                )
                specs.append((candidate, coverage(edges, bounds)))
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
        specs.append((descriptor, triangle_mask(packed)))
    # Keep the 80-slot firmware's five-word bin stride stable, as the live demo does.
    empty_record = next(
        (
            d
            for t, d in zip(triangles, scene.records)
            if t.cache_key[0] == "tunnel-empty"
        ),
        None,
    )
    if empty_record is None:
        empty_record = prepare_scene(
            [Triangle((empty, empty, empty), texture=None, color=0)]
        ).records[0]
    records = [item[0] for item in specs]
    records.extend([empty_record] * max(0, 65 - len(records)))
    trial = replace(
        scene,
        records=tuple(records),
        bins=tuple(bin_packets(records)),
        cache_keys=(),
        features=scene.features | FEATURE_HOMOGENEOUS,
    )
    return model, triangles, raw, scene, trial, specs, stats


def compose(specs, scene, atlas):
    image = np.zeros((480, 640), dtype="<u2")
    depth = np.zeros((480, 640), np.int64)
    for descriptor, mask in specs:
        if not np.any(mask):
            continue
        color, q = textured_reference(
            descriptor,
            mask,
            scene.fog_table,
            scene.fog_shift,
            atlas,
            return_depth=True,
        )
        update = mask & (q > depth)
        image[update] = color[update]
        depth[update] = q[update]
    return image


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    times = (0.0, 1.5, 3.0)
    samples = []
    for t in times:
        model, triangles, raw, base, trial, specs, stats = capture_scene(t)
        atlas = decode(*model.atlas())
        reference.ATLAS = atlas
        baseline = reference.raster(
            raw, fog_table=base.fog_table, fog_shift=base.fog_shift
        ).astype("<u2")
        # Cross-check this independent prepared-plane reference against the
        # existing raw-triangle reference before evaluating the experiment.
        original_specs = [
            (d, triangle_mask(r))
            for d, r, tr in zip(base.records, raw, triangles)
            if tr.cache_key[0] == "tunnel"
        ]
        crosscheck = compose(original_specs, base, atlas)
        mismatch = int(np.count_nonzero(crosscheck != baseline))
        if mismatch:
            raise RuntimeError(
                f"normal prepared-plane reference differs on {mismatch} pixels"
            )
        image = compose(specs, trial, atlas)
        changed = int(np.count_nonzero(image != baseline))
        union = int(np.count_nonzero((image != 0) | (baseline != 0)))
        print(
            f"t={t:g}: {len(base.records)} -> {len(trial.records)} slots; {dict(stats)}; {changed}/{union} nonblack pixels differ",
            flush=True,
        )
        samples.append((model, base, trial, baseline, image))
    for kind in ("baseline", "trial"):
        lines = []
        generation = 0
        previous = None

        def command(op, body=b"", capture="-"):
            lines.append(
                f"0 {encode_packet(op, len(lines), body).hex()} {capture} -1 {generation}"
            )

        command(GET_FEATURES)
        for packet in atlas_packets(*samples[0][0].atlas()):
            command(WRITE_TEXTURE, packet)
        for i, (_, base, trial, baseline, image) in enumerate(samples):
            scene = base if kind == "baseline" else trial
            path = str(OUT / f"full-{kind}{i}.rgb565")
            (baseline if kind == "baseline" else image).tofile(path)
            payload = transfer_payload(
                prepare_transfer(scene, previous, generation)
            )
            generation += 1
            command(FRAME_STREAM, payload, path)
            previous = scene
        (OUT / f"full-{kind}.commands").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
