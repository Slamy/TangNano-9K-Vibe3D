"""Independent prepared-plane reference for 640-wide tunnel scenes."""

import struct
import numpy as np
import serial_fixtures as reference

WIDTH = 640
HEIGHT = 480


def signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def textured_reference(
    descriptor,
    mask,
    fog_table,
    fog_shift,
    atlas,
    return_depth=False,
    background=0,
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
    colors = (
        (w[13] & 0xFFFF) if (w[17] & 2) else atlas[ty, tx].astype(np.int64)
    )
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
    fog = 128
    if fog_table is not None:
        scaled = (np.clip(q, 0, 262143) << 4) >> fog_shift
        fi = np.minimum(
            63, (scaled >> 4) + (((scaled & 15) + reference.FOG_RANK) >> 4)
        )
        fog = np.frombuffer(fog_table, dtype=np.uint8)[fi].astype(np.int64)
        gain = (gain * fog) >> 7
    dr = (15 - reference.DITHER_RANK) * 64 + 32
    dg = (15 - reference.DITHER_RANK) * 32 + 16
    r = np.clip(
        (
            ((colors >> 11) << 3) * gain
            + (((background >> 11) & 31) << 3) * (128 - fog)
            + dr
        )
        >> 10,
        0,
        31,
    )
    g = np.clip(
        (
            (((colors >> 5) & 63) << 2) * gain
            + (((background >> 5) & 63) << 2) * (128 - fog)
            + dg
        )
        >> 9,
        0,
        63,
    )
    b = np.clip(
        (
            ((colors & 31) << 3) * gain
            + ((background & 31) << 3) * (128 - fog)
            + dr
        )
        >> 10,
        0,
        31,
    )
    pixels = np.where(mask & (q > 0), (r << 11) | (g << 5) | b, 0).astype(
        "<u2"
    )
    return (pixels, q) if return_depth else pixels


def triangle_mask(raw, descriptor=None):
    p = [struct.unpack_from("<hhIII", raw, 2 + i * 16) for i in range(3)]
    x, y = zip(*(v[:2] for v in p))
    if (x[1] - x[0]) * (y[2] - y[0]) - (x[2] - x[0]) * (y[1] - y[0]) < 16:
        return np.zeros((HEIGHT, WIDTH), bool)
    mask = np.ones((HEIGHT, WIDTH), bool)
    words = (
        struct.unpack("<24I", descriptor) if descriptor is not None else None
    )
    for edge, (a, b) in enumerate(((0, 1), (1, 2), (2, 0))):
        if words is None:
            A = y[a] - y[b]
            B = x[b] - x[a]
            inclusive = y[b] < y[a] or (y[b] == y[a] and x[b] > x[a])
            C = x[a] * y[b] - x[b] * y[a] - (not inclusive)
        else:
            A = signed(words[5 + 2 * edge] & 0x3FFF, 14)
            B = signed((words[5 + 2 * edge] >> 16) & 0x7FFF, 15)
            C = signed(words[6 + 2 * edge] & 0x1FFFFFFF, 29)
        mask &= A * reference.SX + B * reference.SY + C >= 0
    if words is not None:
        mask &= (reference.SY >= (words[0] & 65535)) & (
            reference.SY <= ((words[0] >> 16) & 8191)
        )
    return mask


def homogeneous_mask(descriptor):
    w = struct.unpack("<24I", descriptor)
    lo = w[0] & 65535
    hi = (w[0] >> 16) & 8191
    y0 = max(0, (lo + 7) // 16)
    y1 = min(HEIGHT - 1, (hi + 1 - 8) // 16)
    yy = np.arange(HEIGHT, dtype=np.int64)[:, None] * 16 + 8
    xx = np.arange(WIDTH, dtype=np.int64)[None, :] * 16 + 8
    mask = np.broadcast_to(
        (yy >= y0 * 16 + 8) & (yy <= y1 * 16 + 8), (HEIGHT, WIDTH)
    ).copy()
    for j in range(3):
        A = signed(w[5 + 2 * j] & 0x3FFF, 14)
        B = signed((w[5 + 2 * j] >> 16) & 0x7FFF, 15)
        C = signed(w[6 + 2 * j] & 0x1FFFFFFF, 29)
        mask &= A * xx + B * yy + C >= 0
    return mask


def render_tunnel(scene, triangles, raw, atlas):
    """Render prepared tunnel descriptors; input keys must match the scene."""
    raws = {t.cache_key: r for t, r in zip(triangles, raw)}
    image = np.full((HEIGHT, WIDTH), scene.background, dtype="<u2")
    depth = np.zeros((HEIGHT, WIDTH), np.int64)
    for key, descriptor in zip(scene.cache_keys, scene.records):
        if key[0] in ("tunnel-empty", "homogeneous-empty"):
            continue
        mask = (
            homogeneous_mask(descriptor)
            if key[0] == "homogeneous"
            else triangle_mask(raws[key], descriptor)
        )
        if not np.any(mask):
            continue
        color, q = textured_reference(
            descriptor,
            mask,
            scene.fog_table,
            scene.fog_shift,
            atlas,
            return_depth=True,
            background=scene.background
            if scene.fog_color is None
            else scene.fog_color,
        )
        update = mask & (q > depth)
        image[update] = color[update]
        depth[update] = q[update]
    return image
