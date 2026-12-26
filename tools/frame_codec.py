"""Lossless frame patches against immutable displayed descriptors (no serial I/O)."""

from dataclasses import dataclass
import struct
from vibe3d import FEATURE_HOMOGENEOUS, GPU_80, gpu_config

ZERO_RECORD = bytes(96)
ZERO_BINS = bytes(480)


def patch_words(target, base):
    if len(target) != len(base) or len(target) % 8:
        raise ValueError("patch blocks need word pairs")
    a = struct.unpack("<%dI" % (len(target) // 4), target)
    b = struct.unpack("<%dI" % (len(base) // 4), base)
    out = bytearray()
    run = 0
    for i in range(0, len(a), 2):
        x, y = a[i] ^ b[i], a[i + 1] ^ b[i + 1]
        # This is the hot loop. Explicit lanes avoid generators and tiny
        # lists for every pair, while preserving the original wire encoding.
        mask = (
            bool(x & 0xFF)
            | (bool(x & 0xFF00) << 1)
            | (bool(x & 0xFF0000) << 2)
            | (bool(x & 0xFF000000) << 3)
            | (bool(y & 0xFF) << 4)
            | (bool(y & 0xFF00) << 5)
            | (bool(y & 0xFF0000) << 6)
            | (bool(y & 0xFF000000) << 7)
        )
        if mask:
            if run:
                out.extend((0, run))
                run = 0
            out.append(mask)
            if mask & 1:
                out.append(x & 255)
            if mask & 2:
                out.append((x >> 8) & 255)
            if mask & 4:
                out.append((x >> 16) & 255)
            if mask & 8:
                out.append(x >> 24)
            if mask & 16:
                out.append(y & 255)
            if mask & 32:
                out.append((y >> 8) & 255)
            if mask & 64:
                out.append((y >> 16) & 255)
            if mask & 128:
                out.append(y >> 24)
        else:
            run += 1
            if run == 8:
                out.extend((0, run))
                run = 0
    if run:
        out.extend((0, run))
    return bytes(out)


def unpatch_words(data, cursor, base):
    """Independent bounds-checked software decoder, also used by fixture checks."""
    result = bytearray(base)
    word = 0
    words = len(base) // 4

    def take():
        nonlocal cursor
        if cursor >= len(data):
            raise ValueError("truncated frame patch")
        v = data[cursor]
        cursor += 1
        return v

    while word < words:
        control = take()
        if not control:
            count = take()
            if not 1 <= count <= 8 or word + 2 * count > words:
                raise ValueError("invalid zero run")
            word += 2 * count
        else:
            for mask in (control & 15, control >> 4):
                for lane in range(4):
                    if mask & (1 << lane):
                        result[word * 4 + lane] ^= take()
                word += 1
    return bytes(result), cursor


def bins_image(scene):
    config = getattr(scene, "config", GPU_80)
    words = 60 * (config.large_bin_groups if len(scene.records) > 64 else 4)
    data = bytearray(words * 2)
    covered = 0
    for p in scene.bins:
        header = 2 if config == GPU_80 else 3
        if len(p) < header:
            raise ValueError("short bin packet")
        offset, count = (
            (p[0], p[1]) if header == 2 else struct.unpack_from("<HB", p)
        )
        if (
            not 1 <= count <= 127
            or offset + count > words
            or len(p) != header + 2 * count
        ):
            raise ValueError("invalid bin packet")
        mask = ((1 << count) - 1) << offset
        if covered & mask:
            raise ValueError("overlapping bin packets")
        data[offset * 2 : (offset + count) * 2] = p[header:]
        covered |= mask
    if covered != (1 << words) - 1:
        raise ValueError(f"frame requires all {words} bin words")
    return bytes(data)


def scene_keys(scene):
    keys = getattr(scene, "cache_keys", ())
    return tuple(
        ("slot", i) if not keys or keys[i] is None else ("key", keys[i])
        for i in range(len(scene.records))
    )


@dataclass(frozen=True)
class PreparedTransfer:
    scene: object
    body: bytes
    base_generation: int
    keyframe: bool


def requires_keyframe(scene, base):
    return (
        base is None
        or getattr(scene, "config", GPU_80) != getattr(base, "config", GPU_80)
        or ((len(scene.records) > 64) != (len(base.records) > 64))
    )


def prepare_transfer(scene, base, generation):
    if len(scene.records) > getattr(scene, "config", GPU_80).capacity or any(
        len(d) != 96 for d in scene.records
    ):
        raise ValueError("invalid descriptor image")
    if requires_keyframe(scene, base):
        base = None
    lookup = (
        {key: i for i, key in enumerate(scene_keys(base))}
        if base is not None
        else {}
    )
    out = bytearray()
    for key, record in zip(scene_keys(scene), scene.records):
        source = lookup.get(key, 128)
        out.append(source)
        out.extend(
            patch_words(
                record, base.records[source] if source != 128 else ZERO_RECORD
            )
        )
    out.extend(
        patch_words(
            bins_image(scene),
            bins_image(base)
            if base is not None
            else bytes(
                120
                * (
                    scene.config.large_bin_groups
                    if len(scene.records) > 64
                    else 4
                )
            ),
        )
    )
    return PreparedTransfer(scene, bytes(out), generation, base is None)


def transfer_payload(transfer):
    s = transfer.scene
    table = getattr(s, "fog_table", None)
    if table is not None and (len(table) != 64 or any(v > 128 for v in table)):
        raise ValueError("fog table must contain 64 gains in 0..128")
    shift = getattr(s, "fog_shift", 12)
    if table is not None and not 0 <= shift <= 12:
        raise ValueError("invalid fog shift")
    colored = getattr(s, "colored_fog", False)
    if colored and table is None:
        raise ValueError("colored fog requires a fog table")
    # Bit 4 marks fog payloads that include a separate RGB565 fog color.
    flags = (
        int(transfer.keyframe)
        | (2 if table is not None else 0)
        | (4 if getattr(s, "features", 0) & FEATURE_HOMOGENEOUS else 0)
        | (8 if colored else 0)
        | (16 if table is not None else 0)
    )
    return (
        struct.pack(
            "<BBHHH",
            flags,
            len(s.records),
            s.background,
            0 if transfer.keyframe else transfer.base_generation,
            (transfer.base_generation + 1) & 65535,
        )
        + (
            bytes([shift])
            + table
            + struct.pack(
                "<H", s.background if s.fog_color is None else s.fog_color
            )
            if table is not None
            else b""
        )
        + transfer.body
    )


def decode_transfer(payload, base, generation, config=GPU_80):
    config = gpu_config(config)
    if len(payload) < 8:
        raise ValueError("short frame header")
    flags, count, bg, bgen, target = struct.unpack_from("<BBHHH", payload)
    if (
        flags > 31
        or bool(flags & 16) != bool(flags & 2)
        or count > config.capacity
        or target != (generation + 1) & 65535
    ):
        raise ValueError("invalid frame header")
    keyframe = bool(flags & 1)
    fogged = bool(flags & 2)
    if (keyframe and bgen != 0) or (
        not keyframe and (base is None or bgen != generation)
    ):
        raise ValueError("wrong frame baseline")
    if not keyframe and (
        getattr(base, "config", GPU_80) != config
        or ((count > 64) != (len(base.records) > 64))
    ):
        raise ValueError("wrong bin stride baseline")
    cursor = 8
    records = []
    if fogged:
        if (
            len(payload) < 75
            or payload[8] > 12
            or any(x > 128 for x in payload[9:73])
        ):
            raise ValueError("invalid fog table")
        cursor = 75
    for _ in range(count):
        if cursor >= len(payload):
            raise ValueError("missing source")
        source = payload[cursor]
        cursor += 1
        if source == 128:
            original = ZERO_RECORD
        elif keyframe or source >= len(base.records):
            raise ValueError("invalid source descriptor")
        else:
            original = base.records[source]
        record, cursor = unpatch_words(payload, cursor, original)
        records.append(record)
    bins, cursor = unpatch_words(
        payload,
        cursor,
        bytes(120 * (config.large_bin_groups if count > 64 else 4))
        if keyframe
        else bins_image(base),
    )
    if cursor != len(payload):
        raise ValueError("trailing frame data")
    return tuple(records), bins, bg, target
