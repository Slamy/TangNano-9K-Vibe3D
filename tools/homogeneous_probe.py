#!/usr/bin/env python3
"""Offline experiment: source-triangle homogeneous edges versus near clipping.

This never uploads a scene and does not change the renderer. It tests floating-
point geometry, not the FPGA's fixed-point rounding or timing.
"""

import argparse
from collections import Counter
import json
import math
from pathlib import Path

import numpy as np
import tunnel_demo
from clipping import clip_polygon

WIDTH = 640
HEIGHT = 480
NEAR = 1.0
EPS = 1e-8
SCREEN = [(0.0, 0.0), (WIDTH, 0.0), (WIDTH, HEIGHT), (0.0, HEIGHT)]


def area(poly):
    if len(poly) < 3:
        return 0.0
    return (
        abs(
            sum(
                a[0] * b[1] - b[0] * a[1]
                for a, b in zip(poly, poly[1:] + poly[:1])
            )
        )
        / 2
    )


def project(p):
    x, y, z, u, v, g = p
    return (
        WIDTH / 2 + 320 * x / z,
        HEIGHT / 2 - 320 * y / z,
        1 / z,
        u / z,
        v / z,
        g,
    )


def clipped_face(face):
    near = clip_polygon(face, lambda p: p[2] - NEAR)
    if len(near) < 3:
        return None
    projected = [project(p) for p in near]
    a, b, c = projected[:3]
    if (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]) <= 0:
        return None
    poly = list(projected)
    for distance in (
        lambda p: p[0],
        lambda p: WIDTH - p[0],
        lambda p: p[1],
        lambda p: HEIGHT - p[1],
    ):
        if poly:
            poly = clip_polygon(poly, distance)
    if area(poly) < EPS:
        return None
    return projected, [p[:2] for p in poly], poly


def polygon_intersection(a, b):
    # b has positive orientation; each edge's inside lies to its left.
    result = list(a)
    signed = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(b, b[1:] + b[:1]))
    sign = 1 if signed >= 0 else -1
    for p, q in zip(b, b[1:] + b[:1]):
        if result:
            result = clip_polygon(
                result,
                lambda v: (
                    sign
                    * (
                        (q[0] - p[0]) * (v[1] - p[1])
                        - (q[1] - p[1]) * (v[0] - p[0])
                    )
                ),
            )
    return result


def plane(projected, index):
    # Any non-degenerate triple on the clipped polygon defines the plane.
    for i in range(1, len(projected) - 1):
        p = [projected[0], projected[i], projected[i + 1]]
        matrix = np.array([[v[0], v[1], 1.0] for v in p])
        if abs(np.linalg.det(matrix)) > EPS:
            return np.linalg.solve(matrix, np.array([v[index] for v in p]))
    raise ValueError("degenerate projected face")


def source_lines(face, interior):
    """3 homogeneous image lines, with inward signs selected from a visible point."""
    h = [
        np.array((WIDTH / 2 * z + 320 * x, HEIGHT / 2 * z - 320 * y, z))
        for x, y, z, u, v, g in face
    ]
    lines = []
    for a, b in zip(h, h[1:] + h[:1]):
        line = np.cross(a, b)
        size = math.hypot(line[0], line[1])
        if size < EPS:
            raise ValueError("degenerate source edge")
        line = line / size
        signed = line[0] * interior[0] + line[1] * interior[1] + line[2]
        if abs(signed) < EPS:
            raise ValueError("interior lies on source edge")
        lines.append(line if signed > 0 else -line)
    return lines


def clip_lines(lines):
    poly = list(SCREEN)
    for a, b, c in lines:
        if poly:
            poly = clip_polygon(poly, lambda p: a * p[0] + b * p[1] + c)
    return poly


def analyze(face):
    """Return coverage/attribute errors in continuous screen space, or None."""
    result = clipped_face(face)
    if result is None:
        return None
    projected, reference, reference_attributes = result
    center = tuple(
        sum(p[i] for p in reference) / len(reference) for i in (0, 1)
    )
    lines = source_lines(face, center)
    candidate = clip_lines(lines)
    intersection = (
        polygon_intersection(candidate, reference) if candidate else []
    )
    delta = max(
        0.0, area(candidate) + area(reference) - 2 * area(intersection)
    )
    # Optimistically fit each independent line into the existing A:s14,
    # B:s15, C:s29 admission bounds. This only tests coefficient rounding;
    # it does not make the three-edge descriptor's vertex/crossing logic valid.
    quantized = []
    for a, b, c in lines:
        scale = min(
            7680 / max(abs(a), 1e-30),
            10240 / max(abs(b), 1e-30),
            134217727 / max(abs(16 * c), 1e-30),
        )
        A = round(a * scale)
        B = round(b * scale)
        C = round(16 * c * scale)
        quantized.append((A, B, C / 16))
    quant_poly = clip_lines(quantized)
    qi = polygon_intersection(quant_poly, reference) if quant_poly else []
    quant_delta = max(0.0, area(quant_poly) + area(reference) - 2 * area(qi))
    planes = [plane(projected, k) for k in (2, 3, 4, 5)]
    residual = []
    for k, coeff in zip((2, 3, 4, 5), planes):
        residual.append(
            max(
                abs(coeff[0] * p[0] + coeff[1] * p[1] + coeff[2] - p[k])
                for p in projected
            )
        )
    visible_light_error = max(
        abs(planes[3][0] * p[0] + planes[3][1] * p[1] + planes[3][2] - p[5])
        for p in reference_attributes
    )
    q = planes[0]
    qvals = [q[0] * p[0] + q[1] * p[1] + q[2] for p in candidate]
    return dict(
        reference_area=area(reference),
        candidate_area=area(candidate),
        symmetric_difference=delta,
        quantized_area_difference=quant_delta,
        inverse_depth_residual=residual[0],
        uq_residual=residual[1],
        vq_residual=residual[2],
        light_residual=residual[3],
        visible_light_error=visible_light_error,
        candidate_min_q=min(qvals, default=0),
        candidate_max_q=max(qvals, default=0),
        near_vertices=len(projected),
        lines=lines,
    )


def run(frames, segments):
    original = tunnel_demo.clip_polygon
    stats = Counter()
    maxima = Counter()
    failures = []
    try:
        for i in range(frames):
            captured = {}

            def capture(points, distance):
                out = original(points, distance)
                if "NEAR" in distance.__code__.co_names:
                    import sys

                    ctx = sys._getframe(1).f_locals
                    if (
                        min(p[2] for p in points)
                        < NEAR
                        <= max(p[2] for p in points)
                    ):
                        captured[
                            (ctx["first"] + ctx["k"], ctx["j"], ctx["half"])
                        ] = points
                return out

            tunnel_demo.clip_polygon = capture
            triangles = tunnel_demo.Tunnel(segments=segments).triangles(i / 60)
            counts = Counter(tuple(t.cache_key[1:4]) for t in triangles)
            for key, face in captured.items():
                stats["near_crossing_faces"] += 1
                if not counts[key]:
                    continue
                stats["submitted_source_faces"] += 1
                if counts[key] > 1:
                    stats["split_source_faces"] += 1
                    stats["extra_submitted_triangles"] += counts[key] - 1
                if min(p[2] for p in face) <= 0:
                    stats["behind_camera_faces"] += 1
                try:
                    result = analyze(face)
                except (
                    ValueError,
                    np.linalg.LinAlgError,
                    ZeroDivisionError,
                ) as e:
                    stats["degenerate_or_unstable"] += 1
                    if len(failures) < 4:
                        failures.append(dict(frame=i, key=key, reason=str(e)))
                    continue
                if result is None:
                    stats["unrepresented_after_continuous_clip"] += 1
                    continue
                stats["analyzed"] += 1
                if result["symmetric_difference"] <= 1e-4:
                    stats["three_edges_match"] += 1
                    if counts[key] > 1:
                        stats["matching_split_faces"] += 1
                        stats["matching_extra_triangles"] += counts[key] - 1
                else:
                    stats["three_edges_differ"] += 1
                    if len(failures) < 4:
                        failures.append(
                            dict(
                                frame=i,
                                key=key,
                                reason="coverage",
                                difference=result["symmetric_difference"],
                            )
                        )
                if result["quantized_area_difference"] > 0.01:
                    stats["quantized_coefficients_differ"] += 1
                if result["candidate_min_q"] <= 0:
                    stats["candidate_has_nonpositive_depth"] += 1
                if result["candidate_max_q"] > 1 / NEAR + 1e-8:
                    stats["candidate_crosses_near"] += 1
                if result["light_residual"] > 1 / 128:
                    stats["nonplanar_gouraud_faces"] += 1
                if result["visible_light_error"] > 1 / 128:
                    stats["visible_gouraud_error_over_1_128"] += 1
                for name in (
                    "symmetric_difference",
                    "quantized_area_difference",
                    "inverse_depth_residual",
                    "uq_residual",
                    "vq_residual",
                    "light_residual",
                    "visible_light_error",
                ):
                    maxima[name] = max(maxima[name], result[name])
    finally:
        tunnel_demo.clip_polygon = original
    return dict(
        segments=segments,
        frames=frames,
        stats=dict(stats),
        maxima=dict(maxima),
        examples=failures,
        note="Continuous floating-point geometry only. Existing descriptor cannot encode these general half-plane spans without changes; no timing, fixed-point pixel or hardware test.",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=int, default=360)
    parser.add_argument("--segments", type=int, choices=(3, 4), default=4)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.frames < 1:
        parser.error("frames must be positive")
    result = run(args.frames, args.segments)
    output = json.dumps(result, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n")
    print(output)


if __name__ == "__main__":
    main()
