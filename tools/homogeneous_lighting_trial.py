#!/usr/bin/env python3
"""Offline least-squares lighting-plane experiment for homogeneous faces."""

from collections import Counter
from dataclasses import replace
from pathlib import Path
import struct
import sys
import numpy as np
import tunnel_demo
from atlas import decode
from frame_codec import prepare_transfer, transfer_payload
from homogeneous_probe import clipped_face
from homogeneous_rtl_trial import encode_geometry
from homogeneous_scene_trial import capture_scene, compose
from vibe3d import (
    bin_packets,
    pack_triangles,
    GET_FEATURES,
    WRITE_TEXTURE,
    FRAME_STREAM,
    atlas_packets,
    encode_packet,
)
import serial_fixtures as reference

OUT = Path("build/homogeneous-rtl")


def fit_light(face):
    """Area-weighted least-squares fit to the visible, piecewise-affine fan."""
    result = clipped_face(face)
    if result is None:
        raise ValueError("not visible")
    rich = result[2]
    matrix = []
    values = []
    weights = []
    for i in range(1, len(rich) - 1):
        a, b, c = rich[0], rich[i], rich[i + 1]
        area = (
            abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))
            / 2
        )
        if area < 1e-10:
            continue
        # Three-point triangular quadrature integrates all quadratic terms.
        for p, q, r in (
            (2 / 3, 1 / 6, 1 / 6),
            (1 / 6, 2 / 3, 1 / 6),
            (1 / 6, 1 / 6, 2 / 3),
        ):
            matrix.append(
                [
                    p * a[0] + q * b[0] + r * c[0],
                    p * a[1] + q * b[1] + r * c[1],
                    1.0,
                ]
            )
            values.append(p * a[5] + q * b[5] + r * c[5])
            weights.append(area / 3)
    if not matrix:
        raise ValueError("zero area")
    X = np.asarray(matrix)
    w = np.asarray(weights)
    g = np.asarray(values)
    gx, gy, origin = np.linalg.solve(X.T @ (w[:, None] * X), X.T @ (w * g))
    return (
        int(round(origin * 65536)),
        int(round(gx * 65536)),
        int(round(gy * 65536)),
    )


def replace_light(record, plane):
    w = list(struct.unpack("<24I", record))
    if (w[17] & 3) not in (1, 2):
        raise ValueError("not Gouraud")
    origin, gx, gy = plane
    if not (
        -(1 << 31) <= origin < (1 << 31)
        and -(1 << 20) <= gx < (1 << 20)
        and -(1 << 20) <= gy < (1 << 20)
    ):
        raise ValueError("lighting plane overflow")
    packed = (
        (origin & 0xFFFFFFFF)
        | ((gx & 0x1FFFFF) << 32)
        | ((gy & 0x1FFFFF) << 53)
    )
    for i in range(3):
        w[2 + i] = (w[2 + i] & 0x3FFFF) | (
            ((packed >> (14 * i)) & 16383) << 18
        )
    w[17] = (w[17] & 15) | (((packed >> 42) & 0xFFFFFFF) << 4)
    w[1] = (
        (w[1] & ~((3 << 14) | (3 << 29)))
        | (((packed >> 70) & 3) << 14)
        | (((packed >> 72) & 3) << 29)
    )
    return struct.pack("<24I", *w)


def camera_faces(model, seconds):
    original = tunnel_demo.clip_polygon
    faces = {}

    def capture(points, distance):
        out = original(points, distance)
        if "NEAR" in distance.__code__.co_names and min(
            p[2] for p in points
        ) < 1 <= max(p[2] for p in points):
            v = sys._getframe(1).f_locals
            faces[(v["first"] + v["k"], v["j"], v["half"])] = points
        return out

    try:
        tunnel_demo.clip_polygon = capture
        model.triangles(seconds)
    finally:
        tunnel_demo.clip_polygon = original
    return faces


def metrics(a, b):
    channels = lambda x: np.stack(
        (
            ((x >> 11) & 31) * 255 / 31,
            ((x >> 5) & 63) * 255 / 63,
            (x & 31) * 255 / 31,
        ),
        axis=-1,
    )
    delta = np.abs(channels(a) - channels(b))
    return (
        int(np.count_nonzero(a != b)),
        float(delta.mean()),
        float(delta.max()),
    )


def main():
    samples = []
    for seconds in (0.0, 1.5, 3.0):
        model, triangles, raw, base, trial, specs, stats = capture_scene(
            seconds
        )
        atlas = decode(*model.atlas())
        reference.ATLAS = atlas
        baseline = reference.raster(
            raw, fog_table=base.fog_table, fog_shift=base.fog_shift
        ).astype("<u2")
        original = compose(specs, trial, atlas)
        faces = camera_faces(model, seconds)
        counts = Counter(
            tuple(t.cache_key[1:4])
            for t in triangles
            if t.cache_key[0] == "tunnel"
        )
        matching = {}
        for triangle, descriptor in zip(triangles, base.records):
            if triangle.cache_key[0] != "tunnel":
                continue
            key = tuple(triangle.cache_key[1:4])
            if key not in faces or counts[key] < 2:
                continue
            try:
                candidate, _, _ = encode_geometry(faces[key], descriptor)
                if candidate in trial.records:
                    matching[candidate] = faces[key]
            except (
                ValueError,
                AssertionError,
                OverflowError,
                np.linalg.LinAlgError,
            ):
                continue
        fitted = []
        changed = 0
        for descriptor, mask in specs:
            if descriptor in matching:
                try:
                    descriptor = replace_light(
                        descriptor, fit_light(matching[descriptor])
                    )
                    changed += 1
                except (ValueError, np.linalg.LinAlgError):
                    pass
            fitted.append((descriptor, mask))
        records = [item[0] for item in fitted]
        records.extend(trial.records[len(records) :])
        fitted_scene = replace(
            trial,
            records=tuple(records),
            bins=tuple(bin_packets(records)),
            cache_keys=(),
        )
        image = compose(fitted, fitted_scene, atlas)
        print(
            f"t={seconds:g}: fitted {changed} faces; first-plane changed/mean/max {metrics(baseline, original)}; fitted {metrics(baseline, image)}",
            flush=True,
        )
        samples.append((model, fitted_scene, image))
    lines = []
    generation = 0
    base = None

    def command(op, body=b"", capture="-"):
        lines.append(
            f"0 {encode_packet(op, len(lines), body).hex()} {capture} -1 {generation}"
        )

    command(GET_FEATURES)
    for packet in atlas_packets(*samples[0][0].atlas()):
        command(WRITE_TEXTURE, packet)
    for i, (_, scene, image) in enumerate(samples):
        name = str(OUT / f"full-fit{i}.rgb565")
        image.tofile(name)
        body = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        command(FRAME_STREAM, body, name)
        base = scene
    (OUT / "full-fit.commands").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
