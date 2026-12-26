#!/usr/bin/env python3
"""Vibe3D UART protocol and projected-triangle client. No serial dependency at import."""

from __future__ import annotations
import binascii
from dataclasses import dataclass, field, replace
import math
import struct
import time

RENDER_WIDTH = 640
EDGE_FRAC = 16
VERSION = 1
BAUD = 3_000_000
HELLO, GET_STATUS, GET_FEATURES = 0x01, 0x02, 0x03
FEATURE_COLOR_KEY = 1
FEATURE_RECTANGLE = 2
FEATURE_PREPARED = 4
FEATURE_MATERIAL = 8
FEATURE_ATLAS = 16
FEATURE_GOURAUD = 32
FEATURE_WRAP = 64
FEATURE_STREAM = 128
FEATURE_SCANLINE_CUTOFF = 256
FEATURE_NO_COST_PREDICTION = 512
FEATURE_VERTEX_COLOR = 1024
FEATURE_DITHER = 2048
FEATURE_PRIMITIVES_80 = 4096
FEATURE_PIXEL_FOG = 8192
FEATURE_FOG_DITHER = 16384
FEATURE_HOMOGENEOUS = 32768
MAX_PRIMITIVES = 80


@dataclass(frozen=True)
class GPUConfig:
    capacity: int
    atlas_height: int
    large_bin_groups: int
    max_frame_payload: int


GPU_80 = GPUConfig(80, 160, 5, 10240)
GPU_106 = GPUConfig(106, 128, 7, 13312)
GPU_CONFIGS = {80: GPU_80, 106: GPU_106}


def gpu_config(value=80):
    if (
        isinstance(value, GPUConfig)
        and GPU_CONFIGS.get(value.capacity) == value
    ):
        return value
    try:
        return GPU_CONFIGS[int(value)]
    except (ValueError, TypeError, KeyError):
        raise ValueError("GPU configuration must be 80 or 106") from None


NO_COST_PREDICTION = 65535
FRAME_STREAM = 0x16
MAX_FRAME_PAYLOAD = 13312
DRAW_PREPARED = 0x14
WRITE_BINS = 0x15
BEGIN_SCENE, DRAW_TRIANGLES, PRESENT, ABORT_SCENE, WRITE_TEXTURE = (
    0x10,
    0x11,
    0x12,
    0x13,
    0x20,
)
STATUS_NAMES = {
    1: "unknown command",
    2: "invalid payload",
    3: "no usable staged scene",
    4: "triangle capacity exceeded",
    5: "invalid vertex or arithmetic overflow",
    6: "scanline rendering budget exceeded",
    7: "frame baseline mismatch",
    8: "stream CRC failure",
}


def cobs_encode(data: bytes) -> bytes:
    # Scan nonzero runs in C instead of visiting every UART byte in Python.
    # Retain the trailing 0x01 after a full 254-byte run for wire compatibility.
    data = bytes(data)
    out = bytearray()
    start = 0
    while True:
        end = data.find(b"\0", start)
        if end < 0:
            end = len(data)
        while end - start >= 254:
            out.append(255)
            out.extend(data[start : start + 254])
            start += 254
        out.append(end - start + 1)
        out.extend(data[start:end])
        if end == len(data):
            return bytes(out)
        start = end + 1


def cobs_decode(data: bytes) -> bytes:
    out = bytearray()
    position = 0
    while position < len(data):
        code = data[position]
        if not code or position + code > len(data):
            raise ValueError("invalid COBS packet")
        position += 1
        out.extend(data[position : position + code - 1])
        position += code - 1
        if code != 255 and position < len(data):
            out.append(0)
    return bytes(out)


def encode_packet(opcode: int, sequence: int, payload: bytes = b"") -> bytes:
    if len(payload) > (MAX_FRAME_PAYLOAD if opcode == FRAME_STREAM else 256):
        raise ValueError("payload exceeds opcode limit")
    raw = (
        struct.pack("<BBHH", VERSION, opcode, sequence, len(payload)) + payload
    )
    return (
        cobs_encode(raw + struct.pack("<H", binascii.crc_hqx(raw, 0xFFFF)))
        + b"\0"
    )


def decode_packet(packet: bytes) -> tuple[int, int, bytes]:
    raw = cobs_decode(packet[:-1] if packet.endswith(b"\0") else packet)
    if len(raw) < 8:
        raise ValueError("short packet")
    version, opcode, sequence, length = struct.unpack_from("<BBHH", raw)
    if (
        version != VERSION
        or length > (MAX_FRAME_PAYLOAD if opcode == FRAME_STREAM else 256)
        or len(raw) != length + 8
    ):
        raise ValueError("invalid header")
    if (
        binascii.crc_hqx(raw[:-2], 0xFFFF)
        != struct.unpack_from("<H", raw, len(raw) - 2)[0]
    ):
        raise ValueError("CRC mismatch")
    return opcode, sequence, raw[6:-2]


class DeviceError(RuntimeError):
    def __init__(self, status: int, payload: bytes):
        self.status, self.payload = status, payload
        message = STATUS_NAMES.get(status, f"device error {status}")
        if status == 6 and len(payload) >= 5:
            self.cycles, self.line = struct.unpack_from("<HH", payload, 1)
            message += (
                f": {self.cycles} clocks at line {self.line} (limit <1800)"
            )
        super().__init__(message)


@dataclass(frozen=True)
class Vertex:
    x: float
    y: float
    inv_z: float
    u: float = 0.0
    v: float = 0.0
    light: float = 1.0
    color: int | None = None


@dataclass(frozen=True)
class Triangle:
    vertices: tuple[Vertex, Vertex, Vertex]
    texture: int | None = 0
    color_key: bool = False
    rectangle: bool = False
    color: int = 0xFFFF
    light: float = 1.0
    gouraud: bool = False
    wrap: tuple[int, int, int, int] | None = None
    cache_key: object = None
    guard_band: bool = False


@dataclass(frozen=True)
class Fog:
    """Per-pixel fog, linear in inverse camera depth between near and far.

    FPGA scenes blend lit surfaces toward the configured fog color. The legacy
    ``apply`` helper below still approximates black fog using vertex lighting.
    """

    near: float = 24.0
    far: float = 64.0
    _inverse_far: float = field(init=False, repr=False)
    _scale: float = field(init=False, repr=False)

    def __post_init__(self):
        if not (
            math.isfinite(self.near)
            and math.isfinite(self.far)
            and 0 < self.near < self.far
        ):
            raise ValueError("fog needs finite distances with 0 < near < far")
        inverse_far = 1 / self.far
        distance = 1 / self.near - inverse_far
        scale = 1 / distance if distance else float("inf")
        if not (
            math.isfinite(distance) and math.isfinite(scale) and scale > 0
        ):
            raise ValueError("fog distances exceed floating-point range")
        object.__setattr__(self, "_inverse_far", inverse_far)
        object.__setattr__(self, "_scale", scale)

    def visibility(self, inverse_z):
        if not math.isfinite(inverse_z) or inverse_z <= 0:
            raise ValueError("fog needs finite positive inverse depth")
        return min(
            1.0, max(0.0, (inverse_z - self._inverse_far) * self._scale)
        )

    def apply(self, triangles):
        """Legacy black vertex-fog helper; scene rendering uses the FPGA table."""
        result = []
        for triangle in triangles:
            vertex_color = any(v.color is not None for v in triangle.vertices)
            if (
                not math.isfinite(triangle.light)
                or not 0 <= triangle.light <= 1
            ):
                raise ValueError("light must be finite in [0,1]")
            if triangle.gouraud or vertex_color:
                if triangle.rectangle:
                    raise ValueError("Gouraud rectangles are unsupported")
                if any(
                    not math.isfinite(v.light) or not 0 <= v.light <= 1
                    for v in triangle.vertices
                ):
                    raise ValueError("vertex light must be finite in [0,1]")
            factors = tuple(
                self.visibility(v.inv_z) for v in triangle.vertices
            )
            if min(factors) == 1 or (
                triangle.texture is None
                and triangle.color == 0
                and not vertex_color
            ):
                result.append(triangle)
            elif min(factors) == max(factors):
                result.append(
                    replace(triangle, light=triangle.light * factors[0])
                )
            elif triangle.rectangle:
                raise ValueError("fog rectangles need constant depth")
            else:
                vertices = tuple(
                    replace(
                        v,
                        light=(
                            v.light
                            if triangle.gouraud or v.color is not None
                            else 1.0
                        )
                        * factor,
                    )
                    for v, factor in zip(triangle.vertices, factors)
                )
                result.append(
                    replace(triangle, vertices=vertices, gouraud=True)
                )
        return result


def face_light(
    points,
    light_direction=(-0.4, 0.7, -1.0),
    ambient=0.2,
    diffuse=0.8,
    two_sided=False,
):
    """Flat Lambert lighting in world/camera space, before projection.

    light_direction points FROM the face TOWARD the light in the same space.
    Vertex winding determines the outward normal; no culling is performed.
    """
    if (
        len(points) != 3
        or any(len(p) != 3 for p in points)
        or len(light_direction) != 3
    ):
        raise ValueError(
            "lighting needs three 3D points and a 3D light direction"
        )
    values = (
        [v for p in points for v in p]
        + list(light_direction)
        + [ambient, diffuse]
    )
    if not all(math.isfinite(v) for v in values) or ambient < 0 or diffuse < 0:
        raise ValueError(
            "lighting inputs must be finite and strengths nonnegative"
        )
    a = [points[1][i] - points[0][i] for i in range(3)]
    b = [points[2][i] - points[0][i] for i in range(3)]
    n = (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )
    length = math.sqrt(sum(v * v for v in n)) * math.sqrt(
        sum(v * v for v in light_direction)
    )
    if length == 0:
        raise ValueError(
            "lighting needs a nondegenerate face and nonzero light direction"
        )
    cosine = sum(n[i] * light_direction[i] for i in range(3)) / length
    return min(
        1.0, ambient + diffuse * max(0.0, abs(cosine) if two_sided else cosine)
    )


class GouraudRangeError(ValueError):
    """The quantized lighting plane cannot be represented by the FPGA."""


def _gouraud_plane(points, gains):
    x, y = zip(*(p[:2] for p in points))
    dx1, dx2 = x[1] - x[0], x[2] - x[0]
    dy1, dy2 = y[1] - y[0], y[2] - y[0]
    area = dx1 * dy2 - dx2 * dy1
    a, b = gains[1] - gains[0], gains[2] - gains[0]
    gradients = []
    for n in (a * dy2 - b * dy1, dx1 * b - dx2 * a):
        g = (abs(n) << 13) // area * (-1 if n < 0 else 1)
        if not -(1 << 20) <= g < (1 << 20):
            raise GouraudRangeError("Gouraud gradient exceeds +/-16 per pixel")
        gradients.append(g)
    origin = (gains[0] << 9) - (
        (gradients[0] * x[0] + gradients[1] * y[0]) >> 4
    )
    if not -(1 << 31) <= origin < (1 << 31):
        raise GouraudRangeError("Gouraud origin overflow")
    return origin, gradients


def _wrap_code(region, config=GPU_80):
    if (
        not isinstance(region, (tuple, list))
        or len(region) != 4
        or any(not isinstance(n, int) for n in region)
    ):
        raise ValueError("wrap needs integer atlas x, y, width, height")
    x, y, w, h = region
    if not (
        0 <= x < 128
        and 0 <= y < config.atlas_height
        and 1 <= w <= 128
        and 1 <= h <= 128
    ):
        raise ValueError("wrap region is outside the atlas")
    if (
        w & (w - 1)
        or h & (h - 1)
        or x % w
        or y % h
        or x + w > 128
        or y + h > config.atlas_height
    ):
        raise ValueError(
            "wrap region must be power-of-two sized, aligned and inside the atlas"
        )
    return (
        x
        | (y << 7)
        | ((8 - w.bit_length()) << 15)
        | ((8 - h.bit_length()) << 18)
    )


def _wrap_region(code):
    return (
        code & 127,
        (code >> 7) & 255,
        1 << (7 - ((code >> 15) & 7)),
        1 << (7 - ((code >> 18) & 7)),
    )


def _guard_padding_matches_crossing(xy, edges):
    """Check that padded edges do not change the active-edge scanline spans.

    The renderer selects edges using the original vertex Y coordinates. Edge
    padding moves their intersections, so near a vertex an otherwise inactive
    edge may still limit the padded polygon. Test pixel-centre lines between
    each original vertex and its padded intersection, plus one line of margin.
    """
    candidates = set()
    for vertex, (i, j) in enumerate(((2, 0), (0, 1), (1, 2))):
        a, b, c = edges[i]
        aa, bb, cc = edges[j]
        det = a * bb - aa * b
        if not det:
            return False
        numerator = c * aa - cc * a
        if det < 0:
            det = -det
            numerator = -numerator
        original = xy[vertex][1] * det
        low = min(original, numerator) // det - 16
        high = -((-max(original, numerator)) // det) + 16
        first = max(0, (low - 8 + 15) // 16)
        last = min(479, (high - 8) // 16)
        candidates.update(range(first, last + 1))
    ymin = max(0, min(y for x, y in xy))
    ymax = min(7680, max(y for x, y in xy) - 1)
    for line in candidates:
        sy = line * 16 + 8
        if not ymin <= sy <= ymax:
            continue
        below = [sy >= y for x, y in xy]
        active = (
            below[0] != below[1],
            below[1] != below[2],
            below[2] != below[0],
        )
        left = 0
        right = RENDER_WIDTH - 1
        for (a, b, c), on in zip(edges, active):
            if not on:
                continue
            offset = a * 8 + b * sy + c
            if a > 0:
                left = max(left, -(offset // (a * 16)))
            elif a < 0:
                right = min(right, offset // (-a * 16))
            else:
                return False
        if left > right:
            continue
        for (a, b, c), on in zip(edges, active):
            if (
                not on
                and a * (16 * (left if a >= 0 else right) + 8) + b * sy + c < 0
            ):
                return False
    return True


def guard_band_order(points, *, edge_padding=0):
    """Rotate a triangle into a safely encodable guard-band order, or return None.

    This is deliberately conservative: one vertex must be on screen, edge
    coefficients must satisfy the existing FPGA admission bounds, and every
    visible edge estimate must fit its existing fixed-point fields.
    """
    if len(points) != 3:
        return None
    try:
        xy = [(round(v.x * 16), round(v.y * 16)) for v in points]
    except (ValueError, OverflowError):
        return None
    if any(not (-32768 <= x <= 32767 and -32768 <= y <= 32767) for x, y in xy):
        return None
    if max(x for x, y in xy) - min(x for x, y in xy) > RENDER_WIDTH * 16:
        return None
    if max(y for x, y in xy) - min(y for x, y in xy) > 7680:
        return None
    anchors = [
        i
        for i, (x, y) in enumerate(xy)
        if 0 <= x <= RENDER_WIDTH * 16 and 0 <= y <= 7680
    ]
    if not anchors:
        return None
    edges = []
    for a, b in ((0, 1), (1, 2), (2, 0)):
        xa, ya = xy[a]
        xb, yb = xy[b]
        A = ya - yb
        B = xb - xa
        inclusive = yb < ya or (yb == ya and xb > xa)
        C = (
            xa * yb
            - xb * ya
            - (not inclusive)
            + edge_padding * (abs(A) + abs(B))
        )
        edges.append((A, B, C))
        if abs(C) > 134217728:
            return None
        first = max(0, (min(ya, yb) + 7) // 16)
        last = min(479, (max(ya, yb) - 8) // 16)
        if A and first <= last:
            slope = (-B * (1 << EDGE_FRAC)) // A if first < last else 0
            origin = (
                -(B * (first * 16 + 8) + C + A * 8) * (1 << EDGE_FRAC)
            ) // (A * 16)
            if not (
                -(1 << 26) <= slope < (1 << 26)
                and -(1 << 27) <= origin < (1 << 27)
            ):
                return None
    if edge_padding and not _guard_padding_matches_crossing(xy, edges):
        return None
    i = anchors[0]
    return tuple(points[(i + j) % 3] for j in range(3))


def pack_triangles(
    triangles: list[Triangle], *, return_scale=False, config=GPU_80
):
    config = gpu_config(config)
    if len(triangles) > config.capacity:
        raise ValueError(f"at most {config.capacity} triangles after clipping")
    if not triangles:
        return ([], 262144.0) if return_scale else []
    vertices = [v for t in triangles for v in t.vertices]
    if any(
        not all(math.isfinite(a) for a in (v.x, v.y, v.inv_z, v.u, v.v))
        or v.inv_z <= 0
        for v in vertices
    ):
        raise ValueError("vertices must be finite with positive inverse depth")
    scale = min(262144.0, 262143.0 / max(v.inv_z for v in vertices))
    uv_sets = []
    wrap_codes = []
    for triangle in triangles:
        coords = [(v.u, v.v) for v in triangle.vertices]
        code = None
        if triangle.wrap is not None:
            if triangle.texture is None:
                raise ValueError("solid materials cannot wrap UVs")
            code = _wrap_code(triangle.wrap, config)
            # Removing whole periods preserves wrapping and handles negative
            # coordinates using the existing unsigned homogeneous attributes.
            bu, bv = (
                math.floor(min(u for u, v in coords)),
                math.floor(min(v for u, v in coords)),
            )
            coords = [(u - bu, v - bv) for u, v in coords]
            peak = max(
                v.inv_z * max(1.0, u, w)
                for v, (u, w) in zip(triangle.vertices, coords)
            )
            if not math.isfinite(peak):
                raise ValueError(
                    "wrapped UV range exceeds fixed-point precision"
                )
            scale = min(scale, 262000.0 / peak)
        uv_sets.append(coords)
        wrap_codes.append(code)
    # Projected edge-on faces can have representable vertices but Q30 plane
    # gradients larger than signed 32 bits. All three homogeneous attributes
    # may share a smaller scale without changing perspective or depth order.
    for _ in range(32):
        records = []
        overflow = False
        peak_gradient = 0
        for triangle_index, triangle in enumerate(triangles):
            wrap_code = wrap_codes[triangle_index]
            vertex_color = any(v.color is not None for v in triangle.vertices)
            if vertex_color:
                if (
                    triangle.texture is not None
                    or triangle.rectangle
                    or triangle.wrap is not None
                ):
                    raise ValueError(
                        "vertex colors require untextured triangles without wrapping"
                    )
                if any(
                    not isinstance(v.color, int) or not 0 <= v.color <= 65535
                    for v in triangle.vertices
                ):
                    raise ValueError("all three vertex colors must be RGB565")
                if any(
                    not math.isfinite(v.light) or not 0 <= v.light <= 1
                    for v in triangle.vertices
                ):
                    raise ValueError("vertex light must be finite in [0,1]")
            if triangle.texture is not None and triangle.texture != 0:
                raise ValueError("texture must be 0 (atlas) or None (solid)")
            if (
                not isinstance(triangle.color, int)
                or not 0 <= triangle.color <= 65535
            ):
                raise ValueError("color must be RGB565")
            if (
                not math.isfinite(triangle.light)
                or not 0 <= triangle.light <= 1
            ):
                raise ValueError("light must be finite in [0,1]")
            if triangle.gouraud and triangle.rectangle:
                raise ValueError(
                    "Gouraud rectangles must be submitted as two triangles"
                )
            if triangle.gouraud and any(
                not math.isfinite(v.light) or not 0 <= v.light <= 1
                for v in triangle.vertices
            ):
                raise ValueError("vertex light must be finite in [0,1]")
            vertex_gains = [
                round(v.light * triangle.light * 128)
                for v in triangle.vertices
            ]
            if triangle.rectangle:
                a, b, c = triangle.vertices
                if not (
                    a.x == c.x
                    and a.y == b.y
                    and b.x > a.x
                    and c.y > a.y
                    and a.inv_z == b.inv_z == c.inv_z
                ):
                    raise ValueError(
                        "rectangle needs top-left, top-right, bottom-left at constant depth"
                    )
            if triangle.guard_band:
                if (
                    triangle.rectangle
                    or guard_band_order(triangle.vertices) != triangle.vertices
                ):
                    raise ValueError(
                        "guard-band triangle is outside safe descriptor ranges or needs a visible first vertex"
                    )
            points = []
            if vertex_color:
                vertex_gains = []
            for v, (u, w) in zip(triangle.vertices, uv_sets[triangle_index]):
                x, y = round(v.x * 16), round(v.y * 16)
                q = round(v.inv_z * scale)
                if not triangle.guard_band and not (
                    0 <= x <= RENDER_WIDTH * 16 and 0 <= y <= 7680
                ):
                    raise ValueError(
                        "clip vertices to the viewport before submission"
                    )
                if not 4 <= q <= 262143:
                    raise ValueError(
                        "scene depth/gradient range exceeds supported fixed-point precision"
                    )
                points.append(
                    (
                        x,
                        y,
                        q,
                        (
                            round(
                                (
                                    u
                                    if wrap_code is not None
                                    else max(0.0, min(1.0, u))
                                )
                                * q
                            )
                            if triangle.texture is not None
                            else 0
                        ),
                        (
                            round(
                                (
                                    w
                                    if wrap_code is not None
                                    else max(0.0, min(1.0, w))
                                )
                                * q
                            )
                            if triangle.texture is not None
                            else 0
                        ),
                    )
                )
                if vertex_color:
                    brightness = v.light * triangle.light
                    r = round((v.color >> 11) * brightness)
                    g = round(((v.color >> 5) & 63) * brightness)
                    b = round((v.color & 31) * brightness)
                    points[-1] = (x, y, q, r << 13, g << 12)
                    vertex_gains.append(b << 2)
            dx1, dy1 = points[1][0] - points[0][0], points[1][1] - points[0][1]
            dx2, dy2 = points[2][0] - points[0][0], points[2][1] - points[0][1]
            area = dx1 * dy2 - dx2 * dy1
            if area < 0:
                points[1], points[2] = points[2], points[1]
                vertex_gains[1], vertex_gains[2] = (
                    vertex_gains[2],
                    vertex_gains[1],
                )
                dx1, dx2, dy1, dy2 = dx2, dx1, dy2, dy1
                area = -area
            if area >= 16:
                for attribute in range(2, 5):
                    da1 = points[1][attribute] - points[0][attribute]
                    da2 = points[2][attribute] - points[0][attribute]
                    for numerator in (
                        da1 * dy2 - da2 * dy1,
                        dx1 * da2 - dx2 * da1,
                    ):
                        gradient = ((abs(numerator) << 16) // area) * (
                            -1 if numerator < 0 else 1
                        )
                        peak_gradient = max(peak_gradient, abs(gradient))
                        if (
                            vertex_color
                            and attribute != 2
                            and not -(1 << 31) <= gradient < (1 << 31)
                        ):
                            raise ValueError("vertex color gradient overflow")
                        overflow |= not -(1 << 31) <= gradient < (1 << 31)
            gouraud = triangle.gouraud or vertex_color
            gain = round(triangle.light * 128)
            if gouraud and area >= 16:
                try:
                    _gouraud_plane(points, vertex_gains)
                except GouraudRangeError:
                    if vertex_color:
                        raise ValueError("vertex color gradient overflow")
                    # Projection can make an otherwise valid face nearly
                    # edge-on. Keep its geometry, UVs and depth; use its mean
                    # vertex intensity only for this unrepresentable face.
                    gouraud = False
                    gain = round(sum(vertex_gains) / 3)
            flags = int(bool(triangle.color_key)) | (
                int(bool(triangle.rectangle)) << 1
            )
            if gain != 128 and not gouraud:
                flags |= 4 | ((gain & 31) << 3)
            if triangle.texture is None and not vertex_color:
                points[0] = (*points[0][:3], triangle.color, 0)
            slot = 3 if triangle.texture is None else triangle.texture
            if gouraud:
                slot = 2 if triangle.texture is None else 1
                points = [
                    (x, y, q | (g << 18), u, v)
                    for (x, y, q, u, v), g in zip(points, vertex_gains)
                ]
            elif gain != 128:
                slot |= (gain >> 5) << 2
            if vertex_color:
                slot |= 128
            if wrap_code is not None:
                slot |= 16 | (((wrap_code >> 18) & 7) << 5)
                points = [
                    (x, y, q | (((wrap_code >> (6 * i)) & 63) << 26), u, v)
                    for i, (x, y, q, u, v) in enumerate(points)
                ]
            records.append(
                struct.pack("<BB", slot, flags)
                + b"".join(struct.pack("<hhIII", *p) for p in points)
            )
        if not overflow:
            return (records, scale) if return_scale else records
        # Keep a margin for the rounding changes caused by requantization.
        # Repack the ENTIRE scene so depth values remain comparable.
        scale *= min(0.9, 0.98 * ((1 << 31) - 1) / peak_gradient)
    raise ValueError(
        "scene gradients cannot be represented at supported fixed-point precision"
    )


def prepare_record(record: bytes, *, guard_padding=0) -> bytes:
    """Convert a quantized triangle to 24 little-endian rasterizer words.

    All divisions happen here. Edge estimates use mode-specific fixed-point floor coefficients;
    their error over 480 lines is < 481/2**EDGE_FRAC pixels. RTL corrects the
    estimate using the exact biased edge equation, preserving top-left rules.
    """
    if len(record) != 50 or (
        not record[0] & 16 and record[0] > 15 and record[0] != 130
    ):
        raise ValueError("invalid triangle record")
    gain = (
        (((record[0] >> 2) & 3) << 5) | (record[1] >> 3)
        if record[1] & 4
        else 128
    )
    if not record[1] & 4 and (record[1] & 0xF8 or record[0] & 12):
        raise ValueError("invalid lighting flags")
    vertex_color = record[0] == 130
    gouraud = (record[0] & 3) in (1, 2)
    solid = (record[0] & 3) in (2, 3)
    p = [struct.unpack_from("<hhIII", record, 2 + 16 * i) for i in range(3)]
    wrapped = bool(record[0] & 16)
    wrap_code = None
    if wrapped:
        if solid:
            raise ValueError("solid materials cannot wrap UVs")
        wrap_code = ((record[0] >> 5) << 18) | sum(
            (point[2] >> 26) << (6 * i) for i, point in enumerate(p)
        )
        _wrap_code(_wrap_region(wrap_code))
    elif any(point[2] >> 26 for point in p):
        raise ValueError("invalid quantized depth")
    if wrapped and not gouraud and any((point[2] >> 18) & 255 for point in p):
        raise ValueError("invalid wrapped depth flags")
    vertex_gains = (
        [(q >> 18) & 255 for x, y, q, u, v in p] if gouraud else [gain] * 3
    )
    if gouraud:
        if (
            record[1] & 0xFC
            or record[0] & 12
            or any(g > 128 for g in vertex_gains)
        ):
            raise ValueError("invalid Gouraud record")
    if gouraud or wrapped:
        p = [(x, y, q & 262143, u, v) for x, y, q, u, v in p]
    color = p[0][3] if solid else 0
    if solid and not vertex_color:
        if color > 65535 or p[0][4] or any(v[3] or v[4] for v in p[1:]):
            raise ValueError("invalid solid color record")
        p = [(x, y, q, 0, 0) for x, y, q, u, v in p]
    inside = all(
        0 <= x <= RENDER_WIDTH * 16 and 0 <= y <= 7680 for x, y, q, u, v in p
    )
    if not inside:
        geometric = tuple(Vertex(x / 16, y / 16, 1.0) for x, y, q, u, v in p)
        if (
            guard_band_order(geometric, edge_padding=guard_padding)
            != geometric
            or record[1] & 2
        ):
            raise ValueError("invalid guard-band geometry")
    for x, y, q, u, v in p:
        if not (
            4 <= q <= 262143
            and 0 <= u <= (262143 if wrapped or vertex_color else q)
            and 0 <= v <= (262143 if wrapped or vertex_color else q)
        ):
            raise ValueError("invalid quantized vertex")
    x, y = zip(*(v[:2] for v in p))
    dx1, dx2 = x[1] - x[0], x[2] - x[0]
    dy1, dy2 = y[1] - y[0], y[2] - y[0]
    area = dx1 * dy2 - dx2 * dy1
    rectangle = bool(record[1] & 2)
    if rectangle and not (
        x[0] == x[2]
        and y[0] == y[1]
        and x[1] > x[0]
        and y[2] > y[0]
        and p[0][2] == p[1][2] == p[2][2]
    ):
        raise ValueError("invalid rectangle")
    if rectangle and gouraud:
        raise ValueError("Gouraud rectangles are unsupported")
    words = [0] * 24
    y_min = max(0, min(y))
    y_max = min(7680, max(y) - 1)
    words[0] = (y_min & 65535) | ((y_max & 65535) << 16)
    words[1] = (x[0] & 65535) | ((y[0] & 65535) << 16)
    words[2:5] = p[0][2:5]
    left = (x[0] + 7) // 16
    right = (x[1] - 9) // 16
    empty = area < 16 or y_min > y_max or (rectangle and left > right)
    words[17] = (
        (record[0] & 3) | ((record[1] & 1) << 2) | (int(rectangle) << 3)
    )
    if record[1] & 4:
        words[17] |= (gain + 1) << 24
    if rectangle and not empty:
        words[17] |= (left << 4) | (right << 14)
    if empty:
        words[0] = (
            1  # Empty Y interval [1,0]; still consumes a descriptor slot.
        )
    for edge, (a, b) in enumerate(((0, 1), (1, 2), (2, 0))):
        A = y[a] - y[b]
        B = x[b] - x[a]
        inclusive = y[b] < y[a] or (y[b] == y[a] and x[b] > x[a])
        C = x[a] * y[b] - x[b] * y[a] - (not inclusive)
        if not inside:
            C += guard_padding * (abs(A) + abs(B))
        words[5 + 2 * edge] = (A & 65535) | ((B & 65535) << 16)
        words[6 + 2 * edge] = C
        first = max(0, (min(y[a], y[b]) + 7) // 16)
        last = min(479, (max(y[a], y[b]) - 8) // 16)
        if A and first <= last:
            # At the first edge scanline the intersection lies within the
            # viewport. A one-line edge does not need a representable slope.
            n = -(B * (first * 16 + 8) + C + A * 8)
            den = A * 16
            slope = (-B * (1 << EDGE_FRAC)) // A if first < last else 0
            origin = (n * (1 << EDGE_FRAC)) // den
            # The active-edge slope fits signed 27 bits, and the origin
            # fits signed 28 bits. Spare bits carry the first scanline.
            assert -(1 << 26) <= slope < (1 << 26) and -(1 << 27) <= origin < (
                1 << 27
            )
            words[18 + 2 * edge] = (slope & 0x07FFFFFF) | ((first & 31) << 27)
            words[19 + 2 * edge] = (origin & 0x0FFFFFFF) | ((first >> 5) << 28)
    if not empty:
        for attr in range(3):
            da1 = p[1][attr + 2] - p[0][attr + 2]
            da2 = p[2][attr + 2] - p[0][attr + 2]
            for axis, n in enumerate(
                (da1 * dy2 - da2 * dy1, dx1 * da2 - dx2 * da1)
            ):
                g = (abs(n) << 16) // area * (-1 if n < 0 else 1)
                if not -(1 << 31) <= g < (1 << 31):
                    raise ValueError("gradient overflow")
                words[11 + attr * 2 + axis] = g
    if solid and not vertex_color:
        words[13] = color
    if vertex_color:
        words[1] |= 1 << 31
    if gouraud and not empty:
        origin, gradients = _gouraud_plane(p, vertex_gains)
        packed = (
            (origin & 0xFFFFFFFF)
            | ((gradients[0] & 0x1FFFFF) << 32)
            | ((gradients[1] & 0x1FFFFF) << 53)
        )
        for i in range(3):
            words[2 + i] |= ((packed >> (14 * i)) & 16383) << 18
        words[17] |= ((packed >> 42) & 0xFFFFFFF) << 4
        words[1] |= ((packed >> 70) & 3) << 14 | ((packed >> 72) & 3) << 29
    if wrapped:
        words[1] |= 1 << 31
        words[0] |= (wrap_code & 7) << 29
        for edge in range(3):
            # Sign-redundant edge bits carry the tile parameters. Canonical
            # edge values are A:s14, B:s15, C:s29 for either address mode.
            ab = 5 + 2 * edge
            c = 6 + 2 * edge
            words[c] = (words[c] & 0x1FFFFFFF) | (
                ((wrap_code >> (3 + 3 * edge)) & 7) << 29
            )
            words[ab] = (
                (words[ab] & 0x7FFF3FFF)
                | (((wrap_code >> (12 + 2 * edge)) & 3) << 14)
                | (((wrap_code >> (18 + edge)) & 1) << 31)
            )
    return struct.pack("<24I", *(v & 0xFFFFFFFF for v in words))


def prepare_records(records):
    return tuple(prepare_record(record) for record in records)


def prepare_bins(records, config=GPU_80):
    """Sixty bands, preserving the four-group wire format up to 64 slots."""
    config = gpu_config(config)
    if len(records) > config.capacity:
        raise ValueError(f"at most {config.capacity} descriptors")
    groups = config.large_bin_groups if len(records) > 64 else 4
    masks = [0] * (60 * groups)
    for index, record in enumerate(records):
        lo, hi = struct.unpack_from("<HH", record)
        hi &= 8191
        if lo > 7680 or hi > 7680:
            raise ValueError("descriptor scanline bounds outside viewport")
        first = (lo + 7) // 16
        last = (hi + 1 - 8) // 16
        if first > last:
            continue
        for band in range(first // 8, last // 8 + 1):
            masks[band * groups + index // 16] |= 1 << (index % 16)
    return struct.pack("<%dH" % len(masks), *masks)


def bin_packets(records, config=GPU_80):
    config = gpu_config(config)
    data = prepare_bins(records, config)
    return [
        (
            bytes((offset // 2, len(data[offset : offset + 254]) // 2))
            if config == GPU_80
            else struct.pack(
                "<HB", offset // 2, len(data[offset : offset + 254]) // 2
            )
        )
        + data[offset : offset + 254]
        for offset in range(0, len(data), 254)
    ]


@dataclass(frozen=True)
class PreparedScene:
    records: tuple[bytes, ...]
    background: int
    features: int
    packing_ms: float
    bins: tuple[bytes, ...]
    cache_keys: tuple = ()
    fog_table: bytes | None = None
    fog_shift: int = 12
    colored_fog: bool = False
    config: GPUConfig = GPU_80
    fog_color: int | None = None


def prepare_scene(
    triangles: list[Triangle],
    background: int = 0,
    fog: Fog | None = None,
    *,
    _record_builder=None,
    config=GPU_80,
    fog_color=None,
) -> PreparedScene:
    """CPU-only work: safe to run on a worker while the serial owner waits."""
    started = time.perf_counter()
    if fog is not None and not isinstance(fog, Fog):
        raise ValueError("fog must be a Fog configuration")
    config = gpu_config(config)
    quantized, scale = pack_triangles(
        triangles, return_scale=True, config=config
    )
    if _record_builder is None:
        records = prepare_records(quantized)
        keys = tuple(t.cache_key for t in triangles)
        extra_features = 0
    else:
        records, keys, extra_features = _record_builder(quantized, scale)
    # Choose the finest shift that includes the fully visible boundary in
    # entries 0..63. Otherwise saturated indices can darken even near pixels
    # when scene depth scaling moves just below a power-of-two threshold.
    near_q = scale / fog.near if fog else 0
    fog_shift = 0 if fog else 12
    while fog and fog_shift < 12 and (63 << fog_shift) < near_q:
        fog_shift += 1
    step = 1 << fog_shift
    fog_table = (
        None
        if fog is None
        else bytes(
            (
                0
                if i == 0
                else (
                    128
                    if i == 63 and 63 * step < near_q <= 262144
                    else round(128 * fog.visibility((i * step) / scale))
                )
            )
            for i in range(64)
        )
    )
    struct.pack("<H", background)  # Reject bad backgrounds before any command.
    fog_color = background if fog_color is None else fog_color
    struct.pack("<H", fog_color)
    features = FEATURE_PREPARED | FEATURE_ATLAS | extra_features
    if len(records) > 64:
        features |= FEATURE_PRIMITIVES_80
    if fog is not None:
        features |= FEATURE_PIXEL_FOG | FEATURE_FOG_DITHER
    if any(t.color_key for t in triangles):
        features |= FEATURE_COLOR_KEY
    if any(t.rectangle for t in triangles):
        features |= FEATURE_RECTANGLE
    if any(t.texture is None or t.light != 1 for t in triangles):
        features |= FEATURE_MATERIAL
    if any(
        t.gouraud or any(v.color is not None for v in t.vertices)
        for t in triangles
    ):
        features |= FEATURE_GOURAUD
    if any(v.color is not None for t in triangles for v in t.vertices):
        features |= FEATURE_VERTEX_COLOR
    if any(t.wrap is not None for t in triangles):
        features |= FEATURE_WRAP
    bins = tuple(bin_packets(records, config))
    return PreparedScene(
        records,
        background,
        features,
        (time.perf_counter() - started) * 1000,
        bins,
        tuple(keys),
        fog_table,
        fog_shift,
        bool(fog and fog_color),
        config,
        fog_color,
    )


def initialize_serial_framing(port):
    """Force a bridge data-format request after its baud has been configured."""
    # Sipeed's FTDI-compatible bridge can retain stale framing after JTAG
    # while Linux already reports 8N1. The temporary change forces SET_DATA;
    # no bytes are transmitted with the temporary two-stop format.
    port.stopbits = 2
    port.stopbits = 1


class Client:
    def __init__(
        self,
        port: str | None = None,
        baud: int = BAUD,
        timeout: float = 2.0,
        retries: int = 3,
        transport: str = "auto",
    ):
        if transport not in ("auto", "stream"):
            raise ValueError("only frame-stream transport is supported")
        self.transport = transport
        self._stream_scene = None
        self._stream_generation = None
        import serial

        if port is None:
            from serial.tools import list_ports

            candidates = [
                p.device
                for p in list_ports.comports()
                if p.vid in (0x0403, 0x42BF)
                or any(
                    s in (p.description or "").lower()
                    for s in ("sipeed", "bl702", "tang")
                )
            ]
            if len(candidates) != 1:
                raise ValueError(
                    "specify --port; candidates: "
                    + ", ".join(p.device for p in list_ports.comports())
                )
            port = candidates[0]
        # Sipeed BL702 experimental firmware maps 10400 to 4 Mbaud.
        # Only the explicitly selected 4 Mbaud mode uses this bridge request.
        bridge_baud = 10400 if baud == 4_000_000 else baud
        self.serial = serial.Serial(
            port, bridge_baud, timeout=0.05, write_timeout=timeout
        )
        self.timeout, self.retries, self.sequence = timeout, retries, 0
        self._features = None
        try:
            # Keep one bounded reconnect for other startup failures. The
            # first open must initialize framing before any HELLO is sent.
            for attempt in range(2):
                initialize_serial_framing(self.serial)
                self.serial.reset_input_buffer()
                self.serial.write(b"\0")
                try:
                    info = self.command(HELLO)
                    break
                except TimeoutError:
                    if attempt:
                        raise
                    self.serial.close()
                    self.serial.open()
            # Legacy firmware reports three slots; allow HELLO so feature
            # negotiation can explain the required atlas firmware update.
            if (
                len(info) != 16
                or info[1] != 1
                or info[2] not in (80, 106)
                or info[3] not in (1, 3)
            ):
                raise ValueError("unsupported FPGA capabilities")
            self.primitive_limit = info[2]
            self.config = gpu_config(info[2])
            self.capabilities = dict(
                zip(
                    ("width", "height", "baud", "line_limit", "line_clocks"),
                    struct.unpack_from("<HHIHH", info, 4),
                )
            )
            if self.capabilities["width"] != RENDER_WIDTH:
                raise ValueError(
                    f"FPGA renders {self.capabilities['width']} samples; expected 640"
                )
        except BaseException:
            self.close()
            raise

    def close(self):
        self.serial.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def command(self, opcode: int, payload: bytes = b"") -> bytes:
        profile = dict(
            tx_bytes=0,
            rx_bytes=0,
            retries=0,
            write_ms=0.0,
            ack_wait_ms=0.0,
            packet_ms=0.0,
            command_cpu_ms=0.0,
            read_calls=0,
        )
        self._command_profile = profile
        cpu_started = time.thread_time()
        try:
            return self._command(opcode, payload, profile)
        finally:
            profile["command_cpu_ms"] = (
                time.thread_time() - cpu_started
            ) * 1000

    def _command(self, opcode, payload, profile):
        if (
            opcode == FRAME_STREAM
            and len(payload)
            > getattr(self, "config", GPU_80).max_frame_payload
        ):
            raise ValueError(
                "frame payload exceeds the selected GPU configuration limit"
            )
        sequence = self.sequence
        self.sequence = (sequence + 1) & 65535
        packet_started = time.perf_counter()
        packet = b"\0" + encode_packet(opcode, sequence, payload)
        profile["packet_ms"] = (time.perf_counter() - packet_started) * 1000
        for attempt in range(self.retries):
            profile["retries"] = attempt
            buffer = bytearray()
            started = time.perf_counter()
            self.serial.write(packet)
            profile["tx_bytes"] += len(packet)
            profile["write_ms"] += (time.perf_counter() - started) * 1000
            waiting = time.perf_counter()
            deadline = time.monotonic() + self.timeout
            retry_crc = False
            while time.monotonic() < deadline and not retry_crc:
                profile["read_calls"] += 1
                chunk = self.serial.read(
                    max(1, getattr(self.serial, "in_waiting", 0))
                )
                profile["rx_bytes"] += len(chunk)
                for value in chunk:
                    if value:
                        buffer.append(value)
                        if len(buffer) > 267:
                            buffer.clear()
                        continue
                    try:
                        response_op, response_seq, result = decode_packet(
                            bytes(buffer)
                        )
                    except ValueError:
                        buffer.clear()
                        continue
                    buffer.clear()
                    if (
                        response_op != opcode | 0x80
                        or response_seq != sequence
                        or not result
                    ):
                        continue
                    profile["ack_wait_ms"] += (
                        time.perf_counter() - waiting
                    ) * 1000
                    if (
                        result[0] == 8
                        and opcode == FRAME_STREAM
                        and attempt + 1 < self.retries
                    ):
                        retry_crc = True
                        break
                    if result[0]:
                        raise DeviceError(result[0], result)
                    return result
            if not retry_crc:
                profile["ack_wait_ms"] += (
                    time.perf_counter() - waiting
                ) * 1000
        raise TimeoutError(
            f"no response to command 0x{opcode:02x} on {self.serial.port}"
        )

    @property
    def transport_name(self):
        if not self.get_features() & FEATURE_STREAM:
            raise RuntimeError(
                "frame streaming requires the updated FPGA bitstream; rebuild and program it"
            )
        return "stream"

    def stream_context(self):
        if getattr(self, "_stream_generation", None) is None:
            self._stream_generation = self.status()["generation"]
            self._stream_scene = None
        return self._stream_scene, self._stream_generation

    def _present_stream(self, scene, transfer=None):
        from frame_codec import (
            prepare_transfer,
            transfer_payload,
            requires_keyframe,
        )

        base, generation = self.stream_context()
        profile = dict(
            transport="stream",
            primitives=len(scene.records),
            pack_ms=scene.packing_ms,
            encode_ms=0.0,
            tx_bytes=0,
            rx_bytes=0,
            retries=0,
            write_ms=0.0,
            ack_wait_ms=0.0,
            packet_ms=0.0,
            command_cpu_ms=0.0,
            read_calls=0,
        )
        started = time.perf_counter()
        cpu_started = time.thread_time()
        try:
            for recovery in range(2):
                if (
                    transfer is None
                    or transfer.base_generation != generation
                    or transfer.scene != scene
                    or transfer.keyframe != requires_keyframe(scene, base)
                ):
                    t = time.perf_counter()
                    transfer = prepare_transfer(scene, base, generation)
                    profile["encode_ms"] += (time.perf_counter() - t) * 1000
                try:
                    self._command_profile = {}
                    try:
                        result = self.command(
                            FRAME_STREAM, transfer_payload(transfer)
                        )
                    finally:
                        for k, v in getattr(
                            self, "_command_profile", {}
                        ).items():
                            profile[k] += v
                except DeviceError as error:
                    if error.status == 2 and scene.fog_table is not None:
                        raise RuntimeError(
                            "FPGA rejected fog data; it may need an updated bitstream"
                        ) from error
                    if error.status != 7 or recovery:
                        raise
                    generation = (
                        struct.unpack_from("<H", error.payload, 1)[0]
                        if len(error.payload) >= 3
                        else self.status()["generation"]
                    )
                    self._stream_scene = None
                    self._stream_generation = generation
                    profile["retries"] += 1
                    base = None
                    transfer = None
                    continue
                committed, cycles, line = struct.unpack_from("<HHH", result, 1)
                if committed != (generation + 1) & 65535:
                    raise ValueError("unexpected committed generation")
                self._stream_generation = committed
                self._stream_scene = scene
                profile["keyframe"] = transfer.keyframe
                return dict(
                    generation=committed,
                    cycles=None if cycles == NO_COST_PREDICTION else cycles,
                    busiest_line=None if line == NO_COST_PREDICTION else line,
                )
        except BaseException:
            self._stream_scene = None
            self._stream_generation = None
            raise
        finally:
            profile["submit_ms"] = (time.perf_counter() - started) * 1000
            profile["submit_cpu_ms"] = (
                time.thread_time() - cpu_started
            ) * 1000
            profile["wire_min_ms"] = (
                profile.get("tx_bytes", 0) * 10000 / self.capabilities["baud"]
            )
            self.last_profile = profile

    def upload_atlas(self, indices: bytes, palette: bytes):
        if (
            len(indices) != 128 * getattr(self, "config", GPU_80).atlas_height
            or len(palette) != 512
        ):
            raise ValueError(
                f"atlas needs {128 * getattr(self, 'config', GPU_80).atlas_height} indices and 256 RGB565 palette entries"
            )
        if not self.get_features() & FEATURE_ATLAS:
            raise RuntimeError(
                "indexed atlas requires the updated FPGA bitstream; run make gowin and make program"
            )
        for payload in atlas_packets(
            indices, palette, config=getattr(self, "config", GPU_80)
        ):
            self.command(WRITE_TEXTURE, payload)

    def upload_palette(self, start: int, colors: bytes):
        """Update a contiguous range in the existing shared RGB565 palette."""
        payload = palette_payload(start, colors)
        if not self.get_features() & FEATURE_ATLAS:
            raise RuntimeError(
                "palette updates require indexed-atlas firmware"
            )
        return self.command(WRITE_TEXTURE, payload)

    def get_features(self) -> int:
        if self._features is None:
            try:
                result = self.command(GET_FEATURES)
            except DeviceError as error:
                if error.status != 1:
                    raise
                self._features = 0  # Original protocol-v1 firmware.
            else:
                if len(result) != 3:
                    raise ValueError("invalid feature response")
                self._features = struct.unpack_from("<H", result, 1)[0]
        return self._features

    def present(
        self,
        triangles: list[Triangle],
        background: int = 0,
        fog: Fog | None = None,
        *,
        fog_color: int | None = None,
    ) -> dict:
        return self.present_prepared(
            prepare_scene(
                triangles,
                background,
                fog,
                config=getattr(self, "config", GPU_80),
                fog_color=fog_color,
            )
        )

    def present_prepared(self, scene: PreparedScene, transfer=None) -> dict:
        if scene.config != getattr(self, "config", GPU_80):
            raise ValueError("scene GPU configuration does not match the FPGA")
        if len(scene.records) > getattr(self, "primitive_limit", 64):
            raise ValueError("scene exceeds FPGA primitive capacity")
        if (
            scene.features
            and self.get_features() & scene.features != scene.features
        ):
            raise RuntimeError(
                "scene features require the updated FPGA bitstream; run make gowin and make program"
            )
        self.transport_name  # Validate the stream feature before transmitting.
        return self._present_stream(scene, transfer)

    def clear(self, background: int = 0):
        return self.present([], background)

    def status(self) -> dict:
        result = self.command(GET_STATUS)
        generation, flags, count, predicted, line, measured, fault, errors = (
            struct.unpack_from("<HBBHHHBH", result, 1)
        )
        return dict(
            generation=generation,
            flags=flags,
            staged_triangles=count,
            predicted_max=None
            if predicted == NO_COST_PREDICTION
            else predicted,
            busiest_line=None if line == NO_COST_PREDICTION else line,
            measured_max=measured,
            deadline_error=bool(fault & 1),
            scanline_clipped=bool(fault & 2),
            protocol_errors=errors,
        )


def image_texture(path: str) -> bytes:
    from PIL import Image

    image = (
        Image.open(path)
        .convert("RGB")
        .resize((64, 64), Image.Resampling.NEAREST)
    )
    pixels = image.tobytes()
    return b"".join(
        struct.pack("<H", ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3))
        for r, g, b in zip(pixels[0::3], pixels[1::3], pixels[2::3])
    )


def palette_payload(start, colors):
    count = len(colors) // 2
    if (
        len(colors) % 2
        or not 1 <= count <= 126
        or not 0 <= start <= 256 - count
    ):
        raise ValueError(
            "palette update needs 1..126 RGB565 colours within 0..255"
        )
    return struct.pack("<BHB", 1, start, count) + colors


def atlas_packets(indices: bytes, palette: bytes, *, config=GPU_80):
    """WRITE_TEXTURE targets: 0 = byte indices, 1 = RGB565 palette words."""
    config = gpu_config(config)
    if len(indices) != 128 * config.atlas_height or len(palette) != 512:
        raise ValueError("invalid atlas size")
    for target, data, stride, chunk_size in (
        (1, palette, 2, 126),
        (0, indices, 1, 252),
    ):
        for offset in range(0, len(data) // stride, chunk_size):
            chunk = data[offset * stride : (offset + chunk_size) * stride]
            yield (
                struct.pack("<BHB", target, offset, len(chunk) // stride)
                + chunk
            )
