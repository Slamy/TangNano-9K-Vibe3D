#!/usr/bin/env python3
"""Generate bounded half-plane fixtures for an isolated experimental RTL build.

This produces flat white, constant-depth tests only. It is not a production
encoder and does not implement near-plane, texturing, lighting or fog semantics.
"""

from collections import Counter
from dataclasses import replace
from pathlib import Path
import math
import struct
import sys
import numpy as np
import tunnel_demo
from homogeneous_probe import (
    analyze,
    clipped_face,
    clip_lines,
    polygon_intersection,
    area,
)
from vibe3d import (
    Vertex,
    Triangle,
    PreparedScene,
    prepare_scene,
    bin_packets,
    FRAME_STREAM,
    GET_FEATURES,
    encode_packet,
    FEATURE_HOMOGENEOUS,
)
from frame_codec import prepare_transfer, transfer_payload
import serial_fixtures as reference
from atlas import decode
from vibe3d import atlas_packets, WRITE_TEXTURE

WIDTH = 640
HEIGHT = 480


def independent_lines(face):
    # Interior sign from determinant, independent of clipping/reference pixels.
    h = [
        (320 * z + 320 * x, 240 * z - 320 * y, z) for x, y, z, u, v, g in face
    ]

    def cross(a, b):
        return (
            a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0],
        )

    cross12 = cross(h[1], h[2])
    det = sum(a * b for a, b in zip(h[0], cross12))
    if abs(det) < 1e-10:
        raise ValueError("degenerate homogeneous triangle")
    sign = 1 if det > 0 else -1
    lines = []
    for a, b in zip(h, h[1:] + h[:1]):
        line = cross(a, b)
        norm = math.hypot(line[0], line[1])
        if norm < 1e-10:
            raise ValueError("degenerate line")
        lines.append(tuple(sign * v / norm for v in line))
    return lines


def depth_plane(projected):
    """Affine inverse-depth plane from a non-degenerate clipped triple."""
    for i in range(1, len(projected) - 1):
        a, b, c = projected[0], projected[i], projected[i + 1]
        x1 = b[0] - a[0]
        y1 = b[1] - a[1]
        x2 = c[0] - a[0]
        y2 = c[1] - a[1]
        determinant = x1 * y2 - x2 * y1
        if abs(determinant) > 1e-8:
            q1 = b[2] - a[2]
            q2 = c[2] - a[2]
            gx = (q1 * y2 - q2 * y1) / determinant
            gy = (x1 * q2 - x2 * q1) / determinant
            return gx, gy, a[2] - gx * a[0] - gy * a[1]
    raise ValueError("degenerate projected face")


def encode_geometry(face, template=None):
    ref = clipped_face(face)
    if ref is None:
        raise ValueError("not visible")
    projected, polygon, _ = ref
    lines = independent_lines(face)
    candidate = clip_lines(lines)
    if not candidate:
        raise ValueError("source half-planes empty")
    intersection = polygon_intersection(candidate, polygon)
    diff = max(0.0, area(candidate) + area(polygon) - 2 * area(intersection))
    if diff > 1e-4:
        raise ValueError("near clipping affects visible area")
    qx, qy, qc = depth_plane(projected)
    qvalues = [qx * x + qy * y + qc for x, y in candidate]
    if min(qvalues) <= 0 or max(qvalues) > 1 + 1e-8:
        raise ValueError("depth needs clipping")
    y0 = max(0, math.ceil(min(p[1] for p in polygon) - 0.5))
    y1 = min(HEIGHT - 1, math.floor(max(p[1] for p in polygon) - 0.5))
    if y0 > y1:
        raise ValueError("no visible scanline")
    if template is None:
        template = prepare_scene(
            [
                Triangle(
                    (
                        Vertex(0, 0, 0.25),
                        Vertex(640, 0, 0.25),
                        Vertex(0, 480, 0.25),
                    ),
                    texture=None,
                    color=0xFFFF,
                )
            ]
        ).records[0]
    words = list(struct.unpack("<24I", template))
    wrapped = bool(words[1] >> 31 and not words[17] & 2)
    words[0] = (words[0] & 0xE0000000) | (y0 * 16) | ((y1 * 16 + 15) << 16)
    edges = []
    for j, (aa, bb, cc) in enumerate(lines):
        scale = min(
            7680 / max(abs(aa), 1e-30),
            10240 / max(abs(bb), 1e-30),
            134217727 / max(abs(16 * cc), 1e-30),
        )
        A = round(aa * scale)
        B = round(bb * scale)
        C = round(16 * cc * scale)
        # Match the renderer's conventional top-left tie rule.
        if A < 0 or (A == 0 and B < 0):
            C -= 1
        first = 480 if j == 0 else y0
        if (
            min(
                A * x + B * y + C
                for x in (8, 10232)
                for y in (16 * y0 + 8, 16 * y1 + 8)
            )
            >= 0
        ):
            A = B = C = slope = origin = 0
        else:
            if A == 0:
                raise ValueError(
                    "active horizontal edge needs separate handling"
                )
            # For the 480 marker, all visible line deltas are negative;
            # round slope upward so the estimate remains an underestimate.
            slope = (
                -((B * (1 << 16)) // A) if j == 0 else (-B * (1 << 16)) // A
            )
            origin = (-(B * (first * 16 + 8) + C + A * 8) * (1 << 16)) // (
                A * 16
            )
            if not (
                -(1 << 26) <= slope < (1 << 26)
                and -(1 << 27) <= origin < (1 << 27)
            ):
                raise ValueError("coefficient limit")
            bounds = [
                (origin + slope * (y - first)) // (1 << 16) for y in (y0, y1)
            ]
            if min(bounds) < -2046 or max(bounds) > 2045:
                raise ValueError("edge floor limit")
        if abs(C) > 134217728:
            raise ValueError("edge constant limit")
        if wrapped:
            words[5 + 2 * j] = (
                (words[5 + 2 * j] & 0x8000C000)
                | (A & 0x3FFF)
                | ((B & 0x7FFF) << 16)
            )
            words[6 + 2 * j] = (words[6 + 2 * j] & 0xE0000000) | (
                C & 0x1FFFFFFF
            )
        else:
            words[5 + 2 * j] = (A & 65535) | ((B & 65535) << 16)
            words[6 + 2 * j] = C & 0xFFFFFFFF
        words[18 + 2 * j] = (slope & 0x07FFFFFF) | ((first & 31) << 27)
        words[19 + 2 * j] = (origin & 0x0FFFFFFF) | ((first >> 5) << 28)
        edges.append((A, B, C))
    return struct.pack("<24I", *words), edges, (y0, y1)


def coverage(edges, bounds):
    yy = np.arange(HEIGHT, dtype=np.int64)[:, None] * 16 + 8
    xx = np.arange(WIDTH, dtype=np.int64)[None, :] * 16 + 8
    mask = np.broadcast_to(
        (yy >= bounds[0] * 16 + 8) & (yy <= bounds[1] * 16 + 8),
        (HEIGHT, WIDTH),
    ).copy()
    for a, b, c in edges:
        mask &= a * xx + b * yy + c >= 0
    return mask


def signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def textured_reference(
    descriptor, mask, fog_table, fog_shift, atlas, return_depth=False
):
    """Independent vector reference from prepared planes, not renderer state."""
    w = struct.unpack("<24I", descriptor)
    start = np.argmax(mask, axis=1).astype(np.int64)
    sx0 = start * 16 + 8
    sy = np.arange(HEIGHT, dtype=np.int64) * 16 + 8
    sx = reference.SX
    ox = w[1] & 0x3FFF
    oy = (w[1] >> 16) & 0x1FFF
    attributes = []
    for i in range(3):
        base = w[2 + i] & 0x3FFFF
        gx = signed(w[11 + 2 * i], 32)
        gy = signed(w[12 + 2 * i], 32)
        origin = (base << 12) + ((gx * (sx0 - ox) + gy * (sy - oy)) >> 4)
        attributes.append(
            (origin[:, None] + gx * ((sx - sx0[:, None]) // 16)) >> 12
        )
    q, u, v = attributes
    valid = np.clip(q, 1, 262143)
    u = np.clip(u, 0, 262143)
    v = np.clip(v, 0, 262143)
    shift = np.maximum(0, 17 - np.floor(np.log2(valid)).astype(np.int64))
    reciprocal = reference.RECIP[((valid << shift) >> 7) & 1023]
    tu = (u * reciprocal) >> (26 - shift)
    tv = (v * reciprocal) >> (26 - shift)
    code = (
        ((w[0] >> 29) & 7)
        | (((w[6] >> 29) & 7) << 3)
        | (((w[8] >> 29) & 7) << 6)
        | (((w[10] >> 29) & 7) << 9)
        | (((w[5] >> 14) & 3) << 12)
        | (((w[7] >> 14) & 3) << 14)
        | (((w[9] >> 14) & 3) << 16)
        | (((w[5] >> 31) & 1) << 18)
        | (((w[7] >> 31) & 1) << 19)
        | (((w[9] >> 31) & 1) << 20)
    )
    tx = (code & 127) | ((tu & 255) >> (1 + ((code >> 15) & 7)))
    ty = ((code >> 7) & 255) | ((tv & 255) >> (1 + ((code >> 18) & 7)))
    colors = atlas[ty, tx].astype(np.int64)
    light = (
        ((w[2] >> 18) & 16383)
        | (((w[3] >> 18) & 16383) << 14)
        | (((w[4] >> 18) & 16383) << 28)
        | (((w[17] >> 4) & 0xFFFFFFF) << 42)
        | (((w[1] >> 14) & 3) << 70)
        | (((w[1] >> 29) & 3) << 72)
    )
    lo = signed(light & 0xFFFFFFFF, 32)
    lx = signed((light >> 32) & 0x1FFFFF, 21)
    ly = signed((light >> 53) & 0x1FFFFF, 21)
    if (w[17] & 1) != ((w[17] >> 1) & 1):
        illumination0 = lo + ((lx * sx0 + ly * sy) >> 4)
        illumination = np.clip(
            illumination0[:, None] + lx * ((sx - sx0[:, None]) // 16), 0, 65536
        )
        gain = illumination >> 9
    else:
        gain = ((w[17] >> 24) & 255) - 1 if (w[17] >> 24) & 255 else 128
    if fog_table is not None:
        scaled = (np.clip(q, 0, 262143) << 4) >> fog_shift
        fi = np.minimum(
            63, (scaled >> 4) + (((scaled & 15) + reference.FOG_RANK) >> 4)
        )
        gain = (gain * np.frombuffer(fog_table, dtype=np.uint8)[fi]) >> 7
    dr = (15 - reference.DITHER_RANK) * 64 + 32
    dg = (15 - reference.DITHER_RANK) * 32 + 16
    r = np.clip((((colors >> 11) << 3) * gain + dr) >> 10, 0, 31)
    g = np.clip(((((colors >> 5) & 63) << 2) * gain + dg) >> 9, 0, 63)
    b = np.clip((((colors & 31) << 3) * gain + dr) >> 10, 0, 31)
    pixels = np.where(mask & (q > 0), (r << 11) | (g << 5) | b, 0).astype(
        "<u2"
    )
    return (pixels, q) if return_depth else pixels


def capture_frames():
    original = tunnel_demo.clip_polygon
    samples = []
    stats = Counter()
    try:
        for frame in (0, 90, 180):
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
            triangles = tunnel_demo.Tunnel(segments=4).triangles(frame / 60)
            by_source = Counter(tuple(t.cache_key[1:4]) for t in triangles)
            good = []
            for key, face in found.items():
                if not by_source[key]:
                    continue
                stats["visible_crossing"] += 1
                try:
                    record, edges, bounds = encode_geometry(face)
                except (
                    ValueError,
                    AssertionError,
                    OverflowError,
                    np.linalg.LinAlgError,
                ):
                    stats["fallback"] += 1
                    continue
                if min(p[2] for p in face) <= 0:
                    stats["behind_camera_candidate"] += 1
                good.append(
                    (
                        frame,
                        key,
                        record,
                        edges,
                        bounds,
                        min(p[2] for p in face) <= 0,
                    )
                )
                stats["candidates"] += 1
            samples.append(good)
    finally:
        tunnel_demo.clip_polygon = original
    return samples, stats


def main():
    out = Path("build/homogeneous-rtl")
    out.mkdir(parents=True, exist_ok=True)
    samples, stats = capture_frames()
    lines = []
    base = None
    generation = 0

    def command(op, body=b"", capture="-"):
        lines.append(
            f"0 {encode_packet(op, len(lines), body).hex()} {capture} -1 {generation}"
        )

    command(GET_FEATURES)
    scenes = []
    for group in samples:
        behind = [x for x in group if x[-1]]
        ahead = [x for x in group if not x[-1]]
        scenes.extend([[x] for x in (behind[:2] + ahead[:1])])
    if samples[0]:
        scenes.append(samples[0])
    if len(scenes) < 4:
        raise RuntimeError("not enough bounded real tunnel candidates")
    for i, group in enumerate(scenes):
        records = tuple(item[2] for item in group)
        # No fog: this first test isolates coverage, scanline safety and cost.
        scene = PreparedScene(
            records, 0, FEATURE_HOMOGENEOUS, 0.0, tuple(bin_packets(records))
        )
        mask = np.zeros((HEIGHT, WIDTH), dtype=bool)
        for _, _, _, edges, bounds, _ in group:
            mask |= coverage(edges, bounds)
        image = np.where(mask, 0xFFFF, 0).astype("<u2")
        capture = str(out / f"scene{i}.rgb565")
        image.tofile(capture)
        body = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        command(FRAME_STREAM, body, capture)
        base = scene
        print(
            f"scene {i}: {len(group)} descriptors; behind-camera {sum(item[-1] for item in group)}"
        )
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    # Compare against the current clipped-fan renderer using the same source
    # faces. Both are white; differences quantify coverage/quantization only.
    lines = []
    base = None
    generation = 0
    command(GET_FEATURES)
    for i, group in enumerate(scenes):
        frame = group[0][0]
        keys = {item[1] for item in group}
        source = tunnel_demo.Tunnel(segments=4).triangles(frame / 60)
        clipped = [
            replace(
                t,
                texture=None,
                color=0xFFFF,
                light=1.0,
                gouraud=False,
                wrap=None,
            )
            for t in source
            if tuple(t.cache_key[1:4]) in keys
        ]
        scene = prepare_scene(clipped)
        from vibe3d import pack_triangles

        pixels = reference.raster(pack_triangles(clipped)).astype("<u2")
        candidate = np.fromfile(out / f"scene{i}.rgb565", dtype="<u2").reshape(
            (HEIGHT, WIDTH)
        )
        changed = int(np.count_nonzero(candidate != pixels))
        capture = str(out / f"baseline{i}.rgb565")
        pixels.tofile(capture)
        body = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        command(FRAME_STREAM, body, capture)
        base = scene
        print(
            f"baseline {i}: {len(clipped)} clipped triangles; {changed} differing pixels"
        )
    (out / "baseline.commands").write_text("\n".join(lines) + "\n")
    # Separate textured, Gouraud and fog fixtures use the current clipped
    # descriptor's perspective planes, with just its edge fields replaced.
    lines = []
    base = None
    generation = 0
    command(GET_FEATURES)
    model = tunnel_demo.Tunnel(segments=4)
    atlas_bytes, palette = model.atlas()
    atlas = decode(atlas_bytes, palette)
    reference.ATLAS = atlas
    for packet in atlas_packets(atlas_bytes, palette):
        command(WRITE_TEXTURE, packet)
    textured = 0
    for i, group in enumerate(scenes):
        if len(group) != 1:
            continue
        frame, key, _, _, _, _ = group[0]
        source = model.triangles(frame / 60)
        original = next(t for t in source if tuple(t.cache_key[1:4]) == key)
        # Recover the original camera-space face independently of the clipped fan.
        found = {}
        original_clip = tunnel_demo.clip_polygon

        def capture_face(points, distance):
            value = original_clip(points, distance)
            if "NEAR" in distance.__code__.co_names:
                ctx = sys._getframe(1).f_locals
                found[(ctx["first"] + ctx["k"], ctx["j"], ctx["half"])] = (
                    points
                )
            return value

        try:
            tunnel_demo.clip_polygon = capture_face
            model.triangles(frame / 60)
        finally:
            tunnel_demo.clip_polygon = original_clip
        template = prepare_scene([original], fog=model.fog)
        descriptor, edges, bounds = encode_geometry(
            found[key], template.records[0]
        )
        scene = replace(
            template,
            records=(descriptor,),
            bins=tuple(bin_packets((descriptor,))),
            cache_keys=(),
            features=template.features | FEATURE_HOMOGENEOUS,
        )
        mask = coverage(edges, bounds)
        image = textured_reference(
            descriptor, mask, scene.fog_table, scene.fog_shift, atlas
        )
        capture = str(out / f"textured{i}.rgb565")
        image.tofile(capture)
        body = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        command(FRAME_STREAM, body, capture)
        base = scene
        textured += 1
    (out / "textured.commands").write_text("\n".join(lines) + "\n")
    lines = []
    base = None
    generation = 0
    command(GET_FEATURES)
    for packet in atlas_packets(atlas_bytes, palette):
        command(WRITE_TEXTURE, packet)
    for i, group in enumerate(scenes):
        if len(group) != 1:
            continue
        frame, key, _, _, _, _ = group[0]
        clipped = [
            t
            for t in model.triangles(frame / 60)
            if tuple(t.cache_key[1:4]) == key
        ]
        scene = prepare_scene(clipped, fog=model.fog)
        from vibe3d import pack_triangles

        image = reference.raster(
            pack_triangles(clipped),
            fog_table=scene.fog_table,
            fog_shift=scene.fog_shift,
        ).astype("<u2")
        candidate = np.fromfile(
            out / f"textured{i}.rgb565", dtype="<u2"
        ).reshape((HEIGHT, WIDTH))
        delta = int(np.count_nonzero(candidate != image))
        union = int(np.count_nonzero((candidate != 0) | (image != 0)))
        capture = str(out / f"textured-baseline{i}.rgb565")
        image.tofile(capture)
        body = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        command(FRAME_STREAM, body, capture)
        base = scene
        print(
            f"textured baseline {i}: {len(clipped)} clipped triangles; {delta}/{union} nonblack pixels differ"
        )
    (out / "textured-baseline.commands").write_text("\n".join(lines) + "\n")
    lines = []
    base = None
    generation = 0
    command(GET_FEATURES)
    ordinary = Triangle(
        (
            Vertex(40, 200, 0.25),
            Vertex(590, 210, 0.25),
            Vertex(220, 450, 0.25),
        ),
        texture=None,
        color=0xFFFF,
    )
    normal_record = prepare_scene([ordinary]).records[0]
    from vibe3d import pack_triangles

    normal_mask = reference.raster(pack_triangles([ordinary])) != 0
    first, second = scenes[0][0], scenes[1][0]
    for i, items in enumerate(
        (
            (first, None, second),
            (None, first, None, second),
            (second, None, first),
        )
    ):
        records = tuple(
            normal_record if item is None else item[2] for item in items
        )
        scene = PreparedScene(
            records, 0, FEATURE_HOMOGENEOUS, 0.0, tuple(bin_packets(records))
        )
        mask = np.zeros((HEIGHT, WIDTH), dtype=bool)
        for item in items:
            if item is None:
                mask |= normal_mask
            else:
                mask |= coverage(item[3], item[4])
        capture = str(out / f"mixed{i}.rgb565")
        np.where(mask, 0xFFFF, 0).astype("<u2").tofile(capture)
        body = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        command(FRAME_STREAM, body, capture)
        base = scene
    (out / "mixed.commands").write_text("\n".join(lines) + "\n")
    print(dict(stats))
    print(
        f"{len(scenes)} flat scenes; {textured} textured, Gouraud and fog scenes; 3 mixed scenes"
    )


if __name__ == "__main__":
    main()
