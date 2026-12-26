"""Conservative encoder for negotiated homogeneous half-plane descriptors."""

import math
import struct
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


def clip_lines(lines):
    poly = list(SCREEN)
    for a, b, c in lines:
        if poly:
            poly = clip_polygon(poly, lambda p: a * p[0] + b * p[1] + c)
    return poly


def polygon_intersection(a, b):
    out = list(a)
    signed = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(b, b[1:] + b[:1]))
    sign = 1 if signed >= 0 else -1
    for p, q in zip(b, b[1:] + b[:1]):
        if out:
            out = clip_polygon(
                out,
                lambda v: (
                    sign
                    * (
                        (q[0] - p[0]) * (v[1] - p[1])
                        - (q[1] - p[1]) * (v[0] - p[0])
                    )
                ),
            )
    return out


def clipped_face(face):
    near = clip_polygon(face, lambda p: p[2] - NEAR)
    if len(near) < 3:
        raise ValueError("not visible")
    projected = [
        (
            WIDTH / 2 + 320 * x / z,
            HEIGHT / 2 - 320 * y / z,
            1 / z,
            u / z,
            v / z,
            g,
        )
        for x, y, z, u, v, g in near
    ]
    a, b, c = projected[:3]
    if (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]) <= 0:
        raise ValueError("back-facing")
    poly = [p[:2] for p in projected]
    for distance in (
        lambda p: p[0],
        lambda p: WIDTH - p[0],
        lambda p: p[1],
        lambda p: HEIGHT - p[1],
    ):
        if poly:
            poly = clip_polygon(poly, distance)
    if area(poly) < EPS:
        raise ValueError("off-screen")
    return projected, poly


def independent_lines(face):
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
            raise ValueError("degenerate edge")
        lines.append(tuple(sign * v / norm for v in line))
    return lines


def depth_plane(projected):
    for i in range(1, len(projected) - 1):
        a, b, c = projected[0], projected[i], projected[i + 1]
        x1 = b[0] - a[0]
        y1 = b[1] - a[1]
        x2 = c[0] - a[0]
        y2 = c[1] - a[1]
        det = x1 * y2 - x2 * y1
        if abs(det) > EPS:
            q1 = b[2] - a[2]
            q2 = c[2] - a[2]
            gx = (q1 * y2 - q2 * y1) / det
            gy = (x1 * q2 - x2 * q1) / det
            return gx, gy, a[2] - gx * a[0] - gy * a[1]
    raise ValueError("degenerate projected face")


def signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def source_planes(face, template, scale):
    """Use source vertices for planes, independent of clipping and fan order.

    The three projected homogeneous coordinates are valid even behind the
    camera. UV period offsets are fixed per source face, not per clipped fan.
    """
    h = [
        (320 * z + 320 * x, 240 * z - 320 * y, z) for x, y, z, u, v, g in face
    ]

    def cross(a, b):
        return (
            a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0],
        )

    cof = [cross(h[1], h[2]), cross(h[2], h[0]), cross(h[0], h[1])]
    det = sum(a * b for a, b in zip(h[0], cof[0]))
    if abs(det) < 1e-10:
        raise ValueError("degenerate source plane")

    def solve(values):
        return tuple(
            sum(values[i] * cof[i][j] for i in range(3)) / det
            for j in range(3)
        )

    bu = math.floor(min(p[3] for p in face))
    bv = math.floor(min(p[4] for p in face))
    qplane = solve([1.0] * 3)
    planes = [
        qplane,
        solve([p[3] - bu for p in face]),
        solve([p[4] - bv for p in face]),
    ]
    light = solve([p[5] * p[2] for p in face])
    w = list(struct.unpack("<24I", template))
    ox = (w[1] & 0x3FFF) / 16
    oy = ((w[1] >> 16) & 0x1FFF) / 16
    mode = w[17] & 3
    _, polygon = clipped_face(face)
    for i, plane in enumerate(planes[:1] if mode & 2 else planes):
        # A whole additional tile period is visually equivalent, but keeps
        # wrapped UVs positive at source edges and avoids flipping between
        # source and fan planes as fixed-point safety margins are crossed.
        offsets = (1, 0) if i else (0,)
        for offset in offsets:
            gx, gy, c = (plane[j] + offset * qplane[j] for j in range(3))
            base = round(scale * (gx * ox + gy * oy + c))
            dx = round(scale * gx * 4096)
            dy = round(scale * gy * 4096)
            if not (
                4 <= base < 262144
                and -(1 << 31) <= dx < (1 << 31)
                and -(1 << 31) <= dy < (1 << 31)
            ):
                continue
            margin = abs(dx) + abs(dy) + 32
            vals = [
                (base << 12) + (dx * (x - ox) + dy * (y - oy))
                for x, y in polygon
            ]
            if min(vals) - margin > 0 and max(vals) + margin < (1 << 30):
                break
        else:
            raise ValueError("source attribute plane out of range")
        w[2 + i] = (w[2 + i] & ~0x3FFFF) | base
        w[11 + 2 * i] = dx & 0xFFFFFFFF
        w[12 + 2 * i] = dy & 0xFFFFFFFF
    if mode in (1, 2):
        gx, gy, c = light
        origin = round(c * 65536)
        dx = round(gx * 65536)
        dy = round(gy * 65536)
        if not (
            -(1 << 31) <= origin < (1 << 31)
            and -(1 << 20) <= dx < (1 << 20)
            and -(1 << 20) <= dy < (1 << 20)
        ):
            raise ValueError("source light plane out of range")
        packed = (
            (origin & 0xFFFFFFFF)
            | ((dx & 0x1FFFFF) << 32)
            | ((dy & 0x1FFFFF) << 53)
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
    validate_planes(w, polygon, 0, HEIGHT - 1)
    return struct.pack("<24I", *w)


def copy_planes(descriptor, source):
    """Give a clipped fan triangle the same planes as its source face."""
    w = list(struct.unpack("<24I", descriptor))
    s = struct.unpack("<24I", source)
    w[1:5] = s[1:5]
    w[11:17] = s[11:17]
    w[17] = (w[17] & 15) | (s[17] & ~15)
    return struct.pack("<24I", *w)


def validate_planes(words, poly, y0, y1):
    # Account for rounded edge positions and allow a one-pixel conservative
    # margin when checking affine extrema at the viewport-bounded polygon.
    if not poly:
        raise ValueError("empty quantized region")
    ox = words[1] & 0x3FFF
    oy = (words[1] >> 16) & 0x1FFF
    for i in range(1 if (words[17] & 2) else 3):
        base = words[2 + i] & 0x3FFFF
        gx = signed(words[11 + 2 * i], 32)
        gy = signed(words[12 + 2 * i], 32)
        margin = abs(gx) + abs(gy) + 32
        vals = [
            (base << 12) + (gx * (16 * x - ox) + gy * (16 * y - oy)) / 16
            for x, y in poly
        ]
        if min(vals) - margin <= 0 or max(vals) + margin >= (1 << 30):
            raise ValueError("attribute extrapolation outside safe range")
    if (words[17] & 1) != ((words[17] >> 1) & 1):
        packed = (
            ((words[2] >> 18) & 16383)
            | (((words[3] >> 18) & 16383) << 14)
            | (((words[4] >> 18) & 16383) << 28)
            | (((words[17] >> 4) & 0xFFFFFFF) << 42)
            | (((words[1] >> 14) & 3) << 70)
            | (((words[1] >> 29) & 3) << 72)
        )
        origin = signed(packed & 0xFFFFFFFF, 32)
        gx = signed((packed >> 32) & 0x1FFFFF, 21)
        gy = signed((packed >> 53) & 0x1FFFFF, 21)
        margin = abs(gx) + abs(gy) + 8
        vals = [origin + gx * x + gy * y for x, y in poly]
        if min(vals) - margin <= -131072 or max(vals) + margin >= 131072:
            raise ValueError("lighting extrapolation outside safe range")


def encode_geometry(face, template, coverage=()):
    """Return a bounded descriptor, or raise ValueError to use clipped fan.

    This implementation is for 640-wide wrapped or solid tunnel triangles.
    The template supplies the material and interpolation planes. If coverage
    records are provided, conservatively include their quantized vertices so
    adjacent clipped triangles cannot leave cracks at differently rounded
    shared edges. No change is made to the original descriptors.
    """
    projected, polygon = clipped_face(face)
    lines = independent_lines(face)
    candidate = clip_lines(lines)
    if not candidate:
        raise ValueError("source half-planes empty")
    intersection = polygon_intersection(candidate, polygon)
    if (
        max(0.0, area(candidate) + area(polygon) - 2 * area(intersection))
        > 1e-4
    ):
        raise ValueError("near clipping affects visible area")
    qx, qy, qc = depth_plane(projected)
    qvalues = [qx * x + qy * y + qc for x, y in candidate]
    if min(qvalues) <= 0 or max(qvalues) > 1 + 1e-8:
        raise ValueError("depth needs clipping")
    y0 = max(0, math.ceil(min(p[1] for p in polygon) - 0.5))
    y1 = min(HEIGHT - 1, math.floor(max(p[1] for p in polygon) - 0.5))
    points = []
    for record in coverage:
        if len(record) != 50:
            raise ValueError("invalid coverage record")
        points.extend(
            struct.unpack_from("<hh", record, 2 + 16 * i) for i in range(3)
        )
    if points:
        y0 = max(0, min(y0, (min(p[1] for p in points) - 8 + 15) // 16))
        y1 = min(HEIGHT - 1, max(y1, (max(p[1] for p in points) - 8) // 16))
    if y0 > y1:
        raise ValueError("no visible scanline")
    words = list(struct.unpack("<24I", template))
    wrapped = bool(words[1] >> 31 and not words[17] & 2)
    solid = bool(words[17] & 2) and not (words[1] >> 31)
    if not (wrapped or solid):
        raise ValueError("only wrapped or solid material is supported")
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
        if A < 0 or (A == 0 and B < 0):
            C -= 1
        if points:
            C = max(C, -min(A * x + B * y for x, y in points))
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
                raise ValueError("active horizontal edge")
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
        words[5 + 2 * j] = (
            (words[5 + 2 * j] & 0x8000C000)
            | (A & 0x3FFF)
            | ((B & 0x7FFF) << 16)
        )
        words[6 + 2 * j] = (words[6 + 2 * j] & 0xE0000000) | (C & 0x1FFFFFFF)
        if solid:
            words[5 + 2 * j] = (A & 0xFFFF) | ((B & 0xFFFF) << 16)
            words[6 + 2 * j] = C & 0xFFFFFFFF
        words[18 + 2 * j] = (slope & 0x07FFFFFF) | ((first & 31) << 27)
        words[19 + 2 * j] = (origin & 0x0FFFFFFF) | ((first >> 5) << 28)
        edges.append((A, B, C / 16))
    quant = clip_lines(edges)
    if quant:
        quant = clip_polygon(quant, lambda p: p[1] - y0)
    if quant:
        quant = clip_polygon(quant, lambda p: y1 + 1 - p[1])
    if not quant:
        raise ValueError("empty quantized region")
    quant_q = [qx * x + qy * y + qc for x, y in quant]
    if min(quant_q) <= 0 or max(quant_q) > 1 + 1e-8:
        raise ValueError("quantized coverage needs depth clipping")
    validate_planes(words, quant, y0, y1)
    return struct.pack("<24I", *words)
