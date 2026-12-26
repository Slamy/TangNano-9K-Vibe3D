#!/usr/bin/env python3
"""Independent edge-function rasterizer and serial integration fixtures."""

from pathlib import Path
import random
import struct
import numpy as np
from vibe3d import *
from cube_demo import cube
from atlas import decode, diagnostic_uv

SX, SY = np.meshgrid(
    np.arange(RENDER_WIDTH, dtype=np.int64) * 16 + 8,
    np.arange(480, dtype=np.int64) * 16 + 8,
)
ROOT = Path(__file__).resolve().parents[1]
RECIP = np.array(
    [int(s, 16) for s in (ROOT / "assets/reciprocal.hex").read_text().split()],
    dtype=np.int64,
)
INDICES = bytes(
    int(s, 16) for s in (ROOT / "assets/atlas.hex").read_text().split()
)
PALETTE = np.array(
    [int(s, 16) for s in (ROOT / "assets/palette.hex").read_text().split()],
    dtype=np.uint16,
)
ATLAS = decode(INDICES, PALETTE.astype("<u2").tobytes()).copy()


def div(n, d):
    return (abs(n) // abs(d)) * (-1 if (n < 0) != (d < 0) else 1)


BAYER = np.array(
    ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5)),
    dtype=np.int64,
)
DITHER_RANK = BAYER[
    np.arange(480)[:, None] & 3, np.arange(RENDER_WIDTH)[None, :] & 3
]
FOG_RANK = BAYER[
    np.arange(RENDER_WIDTH)[None, :] & 3, np.arange(480)[:, None] & 3
]


def raster(
    records,
    background=0,
    dither=True,
    fog_table=None,
    fog_shift=12,
    guard_padding=0,
    atlas=None,
    fog_color=None,
):
    atlas = ATLAS if atlas is None else atlas
    fog_color = background if fog_color is None else fog_color
    image = np.full((480, RENDER_WIDTH), background, np.uint16)
    depth = np.zeros((480, RENDER_WIDTH), np.int64)
    for record in records:
        texture = record[0] & 3
        vertex_color = record[0] == 130
        points = np.array(
            [
                struct.unpack_from("<hhIII", record, 2 + 16 * i)
                for i in range(3)
            ],
            dtype=np.int64,
        )
        x, y, q, u, v = points.T
        gouraud = texture in (1, 2)
        vertex_gains = (q >> 18) & 255 if gouraud else None
        wrapped = bool(record[0] & 16)
        wrap_code = (
            (((record[0] >> 5) & 7) << 18)
            | sum(int(value >> 26) << (6 * i) for i, value in enumerate(q))
            if wrapped
            else 0
        )
        if gouraud or wrapped:
            q = q & 262143
        solid = texture in (2, 3)
        solid_color = int(u[0]) if solid else 0
        if solid and not vertex_color:
            u = np.zeros_like(u)
            v = np.zeros_like(v)
        area = int(
            (x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0])
        )
        if area < 16:
            continue
        padded = (
            guard_padding
            if any(
                not (0 <= xx <= RENDER_WIDTH * 16 and 0 <= yy <= 7680)
                for xx, yy in zip(x, y)
            )
            else 0
        )
        mask = np.ones((480, RENDER_WIDTH), bool)
        for a, b in ((0, 1), (1, 2), (2, 0)):
            inclusive = y[b] < y[a] or (y[b] == y[a] and x[b] > x[a])
            A = y[a] - y[b]
            B = x[b] - x[a]
            mask &= A * SX + B * SY + x[a] * y[b] - x[b] * y[a] + padded * (
                abs(A) + abs(B)
            ) >= (0 if inclusive else 1)
        if padded:
            mask &= (SY >= max(0, min(y))) & (SY <= min(7680, max(y) - 1))
        if record[1] & 2:
            mask = (SX >= x[0]) & (SX < x[1]) & (SY >= y[0]) & (SY < y[2])
        attributes = []
        for values in (q, u, v):
            nx = int(
                (values[1] - values[0]) * (y[2] - y[0])
                - (values[2] - values[0]) * (y[1] - y[0])
            )
            ny = int(
                (x[1] - x[0]) * (values[2] - values[0])
                - (x[2] - x[0]) * (values[1] - values[0])
            )
            gx, gy = div(nx << 16, area), div(ny << 16, area)
            if not (-(2**31) <= gx < 2**31 and -(2**31) <= gy < 2**31):
                raise ValueError("gradient overflow")
            # Hardware initializes once at the first covered pixel of each line,
            # then adds the truncated Q30 gradient for each following pixel.
            starts = np.argmax(mask, axis=1) * 16 + 8
            origin = (int(values[0]) << 12) + (
                (gx * (starts - x[0]) + gy * (SY[:, 0] - y[0])) >> 4
            )
            sample = (
                origin[:, None] + gx * ((SX - starts[:, None]) // 16)
            ) >> 12
            attributes.append(sample)
        qq, uu, vv = attributes
        rgb_rg = (
            (np.clip(uu >> 13, 0, 31) << 11) | (np.clip(vv >> 12, 0, 63) << 5)
            if vertex_color
            else None
        )
        if vertex_color:
            red8 = np.clip(uu >> 10, 0, 248)
            green8 = np.clip(vv >> 10, 0, 252)
        validq = np.clip(qq, 1, 262143)
        uu = np.clip(uu, 0, 262143 if wrapped else validq)
        vv = np.clip(vv, 0, 262143 if wrapped else validq)
        shift = np.maximum(0, 17 - np.floor(np.log2(validq)).astype(np.int64))
        reciprocal = RECIP[((validq << shift) >> 7) & 1023]
        tu = (uu * reciprocal) >> (26 - shift)
        tv = (vv * reciprocal) >> (26 - shift)
        if wrapped:
            tx = (wrap_code & 127) | (
                (tu & 255) >> (1 + ((wrap_code >> 15) & 7))
            )
            ty = ((wrap_code >> 7) & 255) | (
                (tv & 255) >> (1 + ((wrap_code >> 18) & 7))
            )
        else:
            tx = np.clip(tu, 0, 255) // 2
            ty = np.clip(tv, 0, 255) * atlas.shape[0] // 256
        win = mask & (qq > depth)
        colors = (
            np.full((480, RENDER_WIDTH), solid_color, dtype=np.uint32)
            if solid
            else atlas[ty, tx].astype(np.uint32)
        )
        if record[1] & 1 and not vertex_color:
            win &= colors != 0
        gain = (
            (((record[0] >> 2) & 3) << 5) | (record[1] >> 3)
            if record[1] & 4
            else 128
        )
        if gouraud:
            a, b = (
                int(vertex_gains[1] - vertex_gains[0]),
                int(vertex_gains[2] - vertex_gains[0]),
            )
            dx1, dx2, dy1, dy2 = (
                int(x[1] - x[0]),
                int(x[2] - x[0]),
                int(y[1] - y[0]),
                int(y[2] - y[0]),
            )
            lx, ly = (
                div((a * dy2 - b * dy1) << 13, area),
                div((dx1 * b - dx2 * a) << 13, area),
            )
            offset = (int(vertex_gains[0]) << 9) - (
                (lx * int(x[0]) + ly * int(y[0])) >> 4
            )
            illumination = np.clip(
                offset + ((lx * SX + ly * SY) >> 4), 0, 65536
            )
            gain = illumination >> 9
        if vertex_color:
            colors = rgb_rg | np.clip(gain >> 2, 0, 31)
            if record[1] & 1:
                win &= colors != 0
            blue8 = np.clip(illumination >> 8, 0, 248)
            gain = 128
        else:
            red8 = (colors >> 11) << 3
            green8 = ((colors >> 5) & 63) << 2
            blue8 = (colors & 31) << 3
        fog = 128
        if fog_table is not None:
            # Dither the fractional lookup index with the transposed Bayer tile.
            scaled = (np.clip(qq, 0, 262143) << 4) >> fog_shift
            index = np.minimum(
                63, (scaled >> 4) + (((scaled & 15) + FOG_RANK) >> 4)
            )
            fog = np.frombuffer(fog_table, dtype=np.uint8)[index].astype(
                np.int64
            )
            gain = (gain * fog) >> 7
        # Midpoint thresholds spread fractional values across a fixed 4x4
        # screen pattern. Exact black/white and integer channel codes remain exact.
        dr = ((15 - DITHER_RANK) * 64 + 32) if dither else 0
        dg = ((15 - DITHER_RANK) * 32 + 16) if dither else 0
        r = np.clip(
            (red8 * gain + (((fog_color >> 11) & 31) << 3) * (128 - fog) + dr)
            >> 10,
            0,
            31,
        )
        g = np.clip(
            (green8 * gain + (((fog_color >> 5) & 63) << 2) * (128 - fog) + dg)
            >> 9,
            0,
            63,
        )
        b = np.clip(
            (blue8 * gain + ((fog_color & 31) << 3) * (128 - fog) + dr) >> 10,
            0,
            31,
        )
        colors = (r << 11) | (g << 5) | b
        image[win] = colors[win]
        depth[win] = qq[win]
    return image


# Captured before host-side gradient rescaling: legal vertices, overflowing uq/vq plane.
OVERFLOW_RECORD = bytes.fromhex(
    "0000e01a1d15b51001000000000000000000c31af50a35af000035af000035af0000dc1a991357b300000000000057b30000"
)
PRECISION_POSES = (
    0.0915914999084085,
    0.27427399972572597,
    0.2744408330588925,
    0.6101094993898905,
)


def draw_payloads(payload, status=0):
    """Keep reference vertices independent of the prepared wire descriptors."""
    records = []
    for i in range(0, len(payload), 50):
        try:
            records.append(prepare_record(payload[i : i + 50]))
        except ValueError:
            if status not in (2, 5):
                raise
            # Malformed prepared descriptors are rejected by the upload path.
            record = bytearray(96)
            struct.pack_into("<I", record, 0, 1)
            records.append(
                bytes(record)
            )  # q=0 violates the descriptor contract.
            status = 5
    return [
        (b"".join(records[i : i + 2]), status)
        for i in range(0, len(records), 2)
    ]


def precision_fixtures():
    sequence = 4000
    commands = []
    staged = []

    def command(op, payload=b"", status=0, capture="-"):
        nonlocal sequence
        if op == BEGIN_SCENE:
            staged.clear()
        if op == DRAW_PREPARED and status == 0:
            staged.extend(
                payload[i : i + 96] for i in range(0, len(payload), 96)
            )
        if op == PRESENT and status in (0, 6):
            for bins in bin_packets(staged):
                command(WRITE_BINS, bins)
        if op == DRAW_TRIANGLES:
            for chunk, expected in draw_payloads(payload, status):
                command(DRAW_PREPARED, chunk, expected, capture)
            return
        commands.append(
            f"{status} {encode_packet(op, sequence, payload).hex()} {capture}"
        )
        sequence += 1

    command(BEGIN_SCENE, b"\0\0")
    command(DRAW_TRIANGLES, OVERFLOW_RECORD, status=5)
    command(PRESENT, status=3)
    for i, seconds in enumerate(PRECISION_POSES):
        records = pack_triangles(cube(seconds))
        command(BEGIN_SCENE, b"\0\0")
        for start in range(0, len(records), 5):
            command(DRAW_TRIANGLES, b"".join(records[start : start + 5]))
        capture = f"build/serial_precision{i}.rgb565"
        raster(records).astype("<u2").tofile(capture)
        command(PRESENT, capture=capture)
    Path("build/serial-precision.commands").write_text(
        "\n".join(commands) + "\n"
    )


def main():
    precision_fixtures()
    sequence = 0
    commands = []
    staged = []

    def command(op, payload=b"", status=0, capture="-", count=-1):
        nonlocal sequence
        if op == BEGIN_SCENE:
            staged.clear()
        if op == DRAW_PREPARED and status == 0:
            staged.extend(
                payload[i : i + 96] for i in range(0, len(payload), 96)
            )
        if op == PRESENT and status in (0, 6):
            for bins in bin_packets(staged):
                command(WRITE_BINS, bins)
        if op == DRAW_TRIANGLES:
            packet = None
            for chunk, expected in draw_payloads(payload, status):
                packet = command(
                    DRAW_PREPARED, chunk, expected, capture, count
                )
            return packet
        packet = encode_packet(op, sequence, payload)
        sequence = (sequence + 1) & 65535
        commands.append(f"{status} {packet.hex()} {capture} {count}")
        return packet

    def mapped(triangles):
        return [
            Triangle(
                tuple(
                    Vertex(
                        v.x,
                        v.y,
                        v.inv_z,
                        *(
                            (v.u, v.v)
                            if t.wrap is not None
                            else diagnostic_uv(v.u, v.v, t.texture or 0)
                        ),
                        v.light,
                    )
                    for v in t.vertices
                ),
                None if t.texture is None else 0,
                t.color_key,
                t.rectangle,
                t.color,
                t.light,
                t.gouraud,
                t.wrap,
            )
            for t in triangles
        ]

    def scene(triangles, bg=0, name=None, status=0, native=False):
        if not native:
            triangles = mapped(triangles)
        # Fixture coordinates are authored against the former 320-wide view.
        triangles = [
            Triangle(
                tuple(
                    Vertex(
                        v.x * (0.8 if native else 2),
                        v.y,
                        v.inv_z,
                        v.u,
                        v.v,
                        v.light,
                    )
                    for v in t.vertices
                ),
                t.texture,
                t.color_key,
                t.rectangle,
                t.color,
                t.light,
                t.gouraud,
                t.wrap,
            )
            for t in triangles
        ]

        records = pack_triangles(triangles)
        command(BEGIN_SCENE, struct.pack("<H", bg))
        for i in range(0, len(records), 5):
            packet = command(DRAW_TRIANGLES, b"".join(records[i : i + 5]))
            if name == "cube0" and i == 0:
                commands.append(f"0 {packet.hex()} -")
                command(GET_STATUS, count=min(5, len(records)))
        capture = "-"
        if name:
            capture = f"build/serial_{name}.rgb565"
            raster(records, bg).astype("<u2").tofile(capture)
        packet = command(PRESENT, status=status, capture=capture)
        if name == "cube0":
            commands.append(f"0 {packet.hex()} -")

    command(HELLO)
    command(GET_STATUS)
    command(GET_FEATURES)
    command(GET_FEATURES, b"x", status=2)
    # Corrupted, truncated, malformed COBS, unsupported protocol and UART recovery.
    raw = bytearray(encode_packet(HELLO, sequence))
    raw[2] ^= 0x40
    commands.append(f"-1 {raw.hex()} -")
    commands.append("-1 05010200 -")
    commands.append("-2 050102 -")
    command(HELLO)
    command(0x7F, status=1)
    command(PRESENT, status=3)
    command(BEGIN_SCENE, b"\0", status=2)
    for payload in atlas_packets(INDICES, PALETTE.astype("<u2").tobytes()):
        packet = command(WRITE_TEXTURE, payload)
        if payload[1:3] == b"\0\0":
            commands.append(f"0 {packet.hex()} -")
    # Invalid targets, lengths, zero count and end bounds must not mutate RAM.
    for payload in (
        struct.pack("<BHB", 2, 0, 1) + b"\0",
        struct.pack("<BHB", 0, 20480, 1) + b"\0",
        struct.pack("<BHB", 0, 20479, 2) + b"\0\0",
        struct.pack("<BHB", 1, 256, 1) + b"\0\0",
        struct.pack("<BHB", 1, 255, 2) + bytes(4),
        struct.pack("<BHB", 0, 0, 0),
        struct.pack("<BHB", 0, 0, 2) + b"\0",
        struct.pack("<BHB", 1, 0, 1) + b"\0",
    ):
        command(WRITE_TEXTURE, payload, status=2)
    # Gouraud cannot reuse the rectangle bounds occupied by its plane data.
    command(BEGIN_SCENE, b"\0\0")
    bad = bytearray(
        prepare_records(
            pack_triangles(
                [
                    Triangle(
                        (
                            Vertex(2, 2, 0.2),
                            Vertex(20, 2, 0.2),
                            Vertex(2, 20, 0.2),
                        )
                    )
                ]
            )
        )[0]
    )
    struct.pack_into("<I", bad, 17 * 4, 9)
    command(DRAW_PREPARED, bad, status=5)
    command(PRESENT, status=3)

    # Dedicated palette entries let updates change one tile without quantizing.
    def set_corner(slot, value):
        x, y = (slot % 2) * 64, (slot // 2) * 64
        entry = 250 + slot
        command(WRITE_TEXTURE, struct.pack("<BHBH", 1, entry, 1, int(value)))
        command(
            WRITE_TEXTURE,
            struct.pack("<BHB", 0, y * 128 + x, 1) + bytes((entry,)),
        )
        ATLAS[y, x] = value

    # New upload contract: sizes, bounds, and bin masks are checked before
    # any malformed staged scene can replace the active scene.
    command(WRITE_BINS, b"\0\1\0\0", status=3)
    for payload in (b"", bytes(95), bytes(97)):
        command(BEGIN_SCENE, b"\0\0")
        command(DRAW_PREPARED, payload, status=2)
        command(PRESENT, status=3)
    for payload, expected in (
        (bytes((239, 2, 0, 0, 0, 0)), 2),
        (bytes((0, 1, 1, 0)), 5),
    ):
        command(BEGIN_SCENE, b"\0\0")
        command(WRITE_BINS, payload, status=expected)
        command(PRESENT, status=3)
    base_descriptor = prepare_records(
        pack_triangles(
            [
                Triangle(
                    (Vertex(2, 2, 0.2), Vertex(20, 2, 0.2), Vertex(2, 20, 0.2))
                )
            ]
        )
    )[0]
    for flags in ((129 << 24), (255 << 24), (144 << 24)):
        command(BEGIN_SCENE, b"\0\0")
        bad = bytearray(base_descriptor)
        struct.pack_into("<I", bad, 17 * 4, flags)
        command(DRAW_PREPARED, bad, status=5)
        command(PRESENT, status=3)
    # Mixed material grid: every brightness level, solid/textured identity,
    # transparency before lighting, and overlapping materials with varying q.
    saved = [ATLAS[(slot // 2) * 64, (slot % 2) * 64] for slot in range(3)]
    for slot, value in enumerate((0xFFFF, 0, 0xF81F)):
        set_corner(slot, value)

    def material_rect(
        x,
        y,
        q,
        texture=0,
        color=0xFFFF,
        light=1.0,
        key=False,
        width=14,
        height=22,
    ):
        return Triangle(
            (
                Vertex(x, y, q),
                Vertex(x + width, y, q),
                Vertex(x, y + height, q),
            ),
            texture,
            key,
            True,
            color,
            light,
        )

    mixed = []
    for level in range(17):
        mixed.append(material_rect(4 + level * 18, 10, 0.2, light=level / 16))
        mixed.append(
            material_rect(4 + level * 18, 45, 0.2, None, light=level / 16)
        )
    for i, (texture, color, key, light) in enumerate(
        (
            (1, 0xFFFF, True, 1.0),
            (0, 0xFFFF, True, 0.0),
            (None, 0xFFFF, True, 0.0),
            (None, 0, False, 1.0),
            (None, 0, True, 1.0),
        )
    ):
        mixed.append(
            material_rect(
                10 + i * 58, 110, 0.4, texture, color, light, key, width=40
            )
        )
        mixed.append(
            material_rect(10 + i * 58, 110, 0.2, None, 0x07E0, width=40)
        )
    mixed += [
        material_rect(210, 205, 0.25, 2, width=85, height=75),
        Triangle(
            (
                Vertex(210, 200, 0.4),
                Vertex(300, 215, 0.12),
                Vertex(235, 285, 0.35),
            ),
            None,
            False,
            False,
            0xFFE0,
            0.5,
        ),
    ]
    scene(mixed, 0x1083, "materials")
    gouraud = []
    for i, (texture, color, levels, key) in enumerate(
        (
            (0, 0xFFFF, (0, 1, 0.4), False),
            (None, 0xFFFF, (1, 0, 0.4), False),
            (None, 0xF800, (0, 0.6, 1), False),
            (None, 0x07E0, (0.2, 1, 0.2), False),
            (None, 0xFFFF, (0, 0, 0), True),
            (None, 0, (1, 0, 1), True),
        )
    ):
        x, y = 8 + (i % 3) * 98, 190 + (i // 3) * 110
        verts = tuple(
            Vertex(px, py, q, 0, 0, level)
            for (px, py, q), level in zip(
                ((x, y, 0.4), (x + 88, y + 3, 0.2), (x + 8, y + 96, 0.3)),
                levels,
            )
        )
        gouraud.append(
            Triangle(verts, texture, key, color=color, gouraud=True)
        )
        if key:
            gouraud.append(
                material_rect(x, y, 0.1, None, 0x001F, width=92, height=100)
            )
    scene(gouraud, 0x1083, "gouraud")
    # Wrapped UVs are tile-local, repeat beyond 1 and accept negative inputs.
    # Include Gouraud, rectangles, extreme tile dimensions and nonzero header
    # metadata so all descriptor bit fields and atlas edges are exercised.
    wrapped = []
    for i, region in enumerate(
        (
            (0, 0, 64, 64),
            (64, 0, 64, 64),
            (0, 64, 64, 64),
            (1, 159, 1, 1),
            (0, 0, 128, 128),
            (0, 128, 128, 32),
        )
    ):
        x, y = 8 + (i % 3) * 100, 8 + (i // 3) * 150
        verts = (
            Vertex(x, y, 0.4, -0.25, -1.25, 0.2),
            Vertex(x + 88, y + 3, 0.15, 5.75, -1.25, 1),
            Vertex(x + 8, y + 132, 0.3, -0.25, 3.75, 0.6),
        )
        wrapped.append(
            Triangle(verts, gouraud=bool(i % 2), wrap=region, light=0.75)
        )
    wrapped.append(
        Triangle(
            (
                Vertex(8, 340, 0.3, -0.5, -0.5),
                Vertex(296, 340, 0.3, 4.5, -0.5),
                Vertex(8, 460, 0.3, -0.5, 3.5),
            ),
            rectangle=True,
            wrap=(0, 0, 64, 64),
        )
    )
    scene(wrapped, 0x1083, "wrapped")

    def repack_region(desc, code):
        words = list(struct.unpack("<24I", desc))
        words[0] = (words[0] & 0x1FFFFFFF) | ((code & 7) << 29)
        for e in range(3):
            words[6 + 2 * e] = (words[6 + 2 * e] & 0x1FFFFFFF) | (
                ((code >> (3 + 3 * e)) & 7) << 29
            )
            words[5 + 2 * e] = (
                (words[5 + 2 * e] & 0x7FFF3FFF)
                | (((code >> (12 + 2 * e)) & 3) << 14)
                | (((code >> (18 + e)) & 1) << 31)
            )
        return struct.pack("<24I", *words)

    valid = prepare_records(pack_triangles([wrapped[0]]))[0]
    for code in (
        33 | (128 << 7) | (2 << 15) | (2 << 18),
        (160 << 7) | (7 << 15) | (7 << 18),
        (128 << 7) | (1 << 15) | (1 << 18),
    ):
        command(BEGIN_SCENE, b"\0\0")
        command(DRAW_PREPARED, repack_region(valid, code), status=5)
        command(PRESENT, status=3)
    for clear_wrap in (True, False):
        bad = bytearray(valid)
        index = 4 if clear_wrap else 68
        value = struct.unpack_from("<I", bad, index)[0]
        struct.pack_into(
            "<I",
            bad,
            index,
            value & 0x7FFFFFFF if clear_wrap else (value & ~3) | 3,
        )
        command(BEGIN_SCENE, b"\0\0")
        command(DRAW_PREPARED, bad, status=5)
        command(PRESENT, status=3)
    for slot, value in enumerate(saved):
        value = int(value)
        set_corner(slot, value)
    scene([], 0x1234, "empty")
    for n, t in enumerate((0, 0.63, 1.81)):
        scene(cube(t), 0, f"cube{n}", native=True)
    command(BEGIN_SCENE, b"\0\0")
    command(DRAW_TRIANGLES, OVERFLOW_RECORD, status=5)
    command(PRESENT, status=3)
    for n, t in enumerate(PRECISION_POSES):
        scene(cube(t), 0, f"precision_full{n}", native=True)
    # Two equal-depth overlapping triangles preserve submission order; farther loses.
    tri = lambda x, y, q, tex: Triangle(
        (
            Vertex(x, y, q, 0, 0),
            Vertex(x + 80, y, q * 0.8, 1, 0),
            Vertex(x, y + 60, q * 0.9, 0, 1),
        ),
        tex,
    )
    scene(
        [
            tri(80, 100, 0.2, 0),
            tri(80, 100, 0.2, 1),
            tri(80, 100, 0.1, 2),
            tri(115, 120, 0.4, 2),
        ],
        0x0841,
        "overlap",
    )
    # 64 primitives spread across the screen, using the original three banks.
    small = []
    for i in range(64):
        x, y = 4 + (i % 8) * 39, 4 + i * 7
        small.append(
            Triangle(
                (
                    Vertex(x, y, 0.2, 0, 0),
                    Vertex(x + 28, y, 0.198, 1, 0),
                    Vertex(x, y + 5, 0.199, 0, 1),
                ),
                i % 3,
            )
        )
    scene(small, 0x0421, "64")
    # Rejection leaves the currently displayed scene intact.
    records = pack_triangles(mapped([tri(0, 0, 0.2, 0)] * 80))
    command(BEGIN_SCENE, b"\0\0")
    for i in range(0, 80, 5):
        command(DRAW_TRIANGLES, b"".join(records[i : i + 5]))
    command(DRAW_TRIANGLES, records[0], status=4)
    command(PRESENT, status=3)
    command(ABORT_SCENE)
    scene([tri(100, 100, 0.2, 0)] * 32, name="overloaded")
    command(GET_STATUS, capture="build/serial_overloaded.rgb565")
    # Invalid attributes poison the staged scene, preventing partial presentation.
    command(BEGIN_SCENE, b"\0\0")
    record = bytearray(pack_triangles(mapped([tri(0, 0, 0.2, 0)]))[0])
    struct.pack_into("<I", record, 6, 0)
    command(DRAW_TRIANGLES, record, status=5)
    command(PRESENT, status=3)
    # Replacing an active texture is allowed, and a later frame sees new texels.
    replacement = 0x5A5A
    set_corner(0, replacement)
    for n in range(8):
        rng = random.Random(831 + n)
        triangles = []
        for i in range(3):
            x, y = rng.uniform(0, 200), rng.uniform(0, 390)
            points = (
                Vertex(x, y, 0.2 + rng.random() * 0.01, 0, 0),
                Vertex(
                    x + rng.uniform(15, 100),
                    y + 2,
                    0.2 + rng.random() * 0.01,
                    1,
                    0,
                ),
                Vertex(
                    x + 3,
                    y + rng.uniform(15, 80),
                    0.2 + rng.random() * 0.01,
                    0,
                    1,
                ),
            )
            triangles.append(Triangle(points, i))
        scene(triangles, 0x1042, f"random{n}")
    scene(
        [
            Triangle(
                (
                    Vertex(100, 50, 1, 0, 0),
                    Vertex(240, 55, 4 / 262143, 1, 0),
                    Vertex(105, 190, 0.5, 0, 1),
                ),
                2,
            )
        ],
        0,
        "depthrange",
    )
    # Viewport clipping bounds and a zero-area primitive.
    scene(
        [
            Triangle(
                (
                    Vertex(0, 0, 0.2, 0, 0),
                    Vertex(55, 0, 0.2, 1, 0),
                    Vertex(0, 45, 0.2, 0, 1),
                ),
                0,
            ),
            Triangle(
                (
                    Vertex(265, 435, 0.2, 0, 0),
                    Vertex(320, 435, 0.2, 1, 0),
                    Vertex(320, 480, 0.2, 1, 1),
                ),
                2,
            ),
            Triangle((Vertex(10, 10, 0.2, 0, 0),) * 3, 1),
        ],
        0,
        "boundaries",
    )
    # RGB565 zero is transparent only for keyed primitives. Submit keyed
    # foreground before the farther geometry to detect accidental depth writes.
    for slot, value in ((0, 0), (1, 0xF800), (2, 0x07E0)):
        set_corner(slot, value)

    def rect(x, y, q, slot=0, key=False):
        return Triangle(
            (
                Vertex(x, y, q, 0, 0),
                Vertex(x + 43.5, y, q, 0, 0),
                Vertex(x, y + 47.25, q, 0, 0),
            ),
            slot,
            key,
            True,
        )

    scene(
        [
            rect(100.5, 110.5, 0.4, key=True),
            rect(100.5, 110.5, 0.2, 1),
            rect(170, 110, 0.4),
            rect(170, 110, 0.2, 1),
            rect(240, 110, 0.4, 2, True),
            rect(240, 110, 0.2, 1),
        ],
        0x1234,
        "keyed_rectangles",
    )
    # Full UV plane and boundary rounding for both rectangle orientations.
    scene(
        [
            Triangle(
                (
                    Vertex(12.5, 12.5, 0.2, 0, 0),
                    Vertex(90.5, 12.5, 0.2, 1, 0),
                    Vertex(12.5, 88.5, 0.2, 0, 1),
                ),
                2,
                True,
                True,
            ),
            Triangle(
                (
                    Vertex(265.25, 435.5, 0.2, 1, 1),
                    Vertex(320, 435.5, 0.2, 0, 1),
                    Vertex(265.25, 480, 0.2, 1, 0),
                ),
                1,
                False,
                True,
            ),
        ],
        0,
        "sprite_uv",
    )
    for flags, expected in ((8, 2), (2, 5)):
        command(BEGIN_SCENE, b"\0\0")
        record = bytearray(pack_triangles(mapped([tri(10, 10, 0.2, 0)]))[0])
        record[1] = flags
        command(DRAW_TRIANGLES, record, status=expected)
        command(PRESENT, status=3)
    # Half-open edge crossings at a middle vertex and flat top/bottom edges.
    # Exercise exact pixel-center Y values and both screen windings.
    for i, points in enumerate(
        (
            ((100.5, 50.5), (200.5, 100.5), (105.5, 150.5)),
            ((250.5, 50.5), (300.5, 100.5), (200.5, 150.5)),
            ((225.5, 50.5), (300.5, 50.5), (260.5, 140.5)),
            ((280.5, 50.5), (315.5, 140.5), (250.5, 140.5)),
        )
    ):
        scene(
            [
                Triangle(
                    tuple(
                        Vertex(x, y, 0.2, u, v)
                        for (x, y), (u, v) in zip(
                            points, ((0, 0), (1, 0), (0, 1))
                        )
                    ),
                    2,
                )
            ],
            0x1234,
            f"edge_vertex{i}",
        )
    scene([], 0, "clear")
    # Short phase sweep keeps default textures and exercises commit and CDC.
    quick = []
    qs = 1000
    prepared = prepare_records(
        pack_triangles(
            [
                Triangle(
                    tuple(
                        Vertex(v.x * 0.8, v.y, v.inv_z, v.u, v.v, v.light)
                        for v in t.vertices
                    ),
                    t.texture,
                    t.color_key,
                    t.rectangle,
                    t.color,
                    t.light,
                    t.gouraud,
                    t.wrap,
                )
                for t in cube(0.63)
            ]
        )
    )
    packets = [(HELLO, b""), (BEGIN_SCENE, b"\0\0")]
    packets += [
        (DRAW_PREPARED, b"".join(prepared[i : i + 2]))
        for i in range(0, len(prepared), 2)
    ]
    packets += [(WRITE_BINS, bins) for bins in bin_packets(prepared)]
    packets += [(PRESENT, b"")]
    for op, payload in packets:
        quick.append(
            f"0 {encode_packet(op, qs, payload).hex()} "
            + ("build/serial_cube1.rgb565" if op == PRESENT else "-")
        )
        qs += 1
    Path("build/serial-quick.commands").write_text("\n".join(quick) + "\n")
    Path("build/serial.commands").write_text("\n".join(commands) + "\n")
    print(
        f"PASS generated {len(commands)} serial fixtures and independent reference images"
    )


if __name__ == "__main__":
    main()
