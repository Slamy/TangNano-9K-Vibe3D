#!/usr/bin/env python3
"""UART scanout references for both build-time GPU configurations."""

import argparse
import dataclasses
import struct
from pathlib import Path
import numpy as np
import serial_fixtures as reference
from atlas import encode, decode
from frame_codec import prepare_transfer, transfer_payload, bins_image
from triangles_demo import RotatingTriangles
from vibe3d import (
    gpu_config,
    Vertex,
    Triangle,
    Fog,
    FRAME_STREAM,
    HELLO,
    GET_FEATURES,
    GET_STATUS,
    WRITE_TEXTURE,
    atlas_packets,
    encode_packet,
    pack_triangles,
    prepare_scene,
    cobs_decode,
    cobs_encode,
    RENDER_WIDTH,
)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--gpu-config", choices=("80", "106"), required=True)
    args = p.parse_args()
    cfg = gpu_config(args.gpu_config)
    out = (
        Path("build")
        / f"gpu-{cfg.capacity}"
        / f"width-{RENDER_WIDTH}"
        / "fixtures"
    )
    out.mkdir(parents=True, exist_ok=True)
    yy, xx = np.indices((cfg.atlas_height, 128))
    # Keep palette at exactly 256 entries and use a patterned atlas.
    indices = ((xx // 8 + yy // 8 * 16) % 256).astype("uint8").tobytes()
    palette = np.array(
        [
            ((i % 32) << 11) | (((i * 3) % 64) << 5) | ((i * 5) % 32)
            for i in range(256)
        ],
        dtype="<u2",
    ).tobytes()
    reference.ATLAS = decode(indices, palette, height=cfg.atlas_height)
    lines = []
    generation = 0
    seq = 0
    base = None

    def command(op, body=b"", capture="-", status=0, packet=None, count=-1):
        nonlocal seq
        packet = encode_packet(op, seq, body) if packet is None else packet
        lines.append(f"{status} {packet.hex()} {capture} {count} {generation}")
        seq += 1
        return packet

    command(HELLO, count=cfg.capacity)
    command(GET_FEATURES)
    for data in atlas_packets(indices, palette, config=cfg):
        command(WRITE_TEXTURE, data)
    fog = Fog(4, 8)

    def v(x, y, *rest):
        return Vertex(x * RENDER_WIDTH / 640, y, *rest)

    textured = Triangle(
        (
            v(30, 40, 0.2, 0, 0, 0.4),
            v(600, 60, 0.2, 1, 0, 1),
            v(40, 440, 0.2, 0, 1, 0.7),
        ),
        gouraud=True,
    )
    wrapped = Triangle(
        (
            v(100, 50, 0.25, -2, -1, 0.3),
            v(600, 80, 0.25, 3, -1, 1),
            v(120, 450, 0.25, -2, 3, 0.8),
        ),
        gouraud=True,
        wrap=(0, 0, 128, 128),
    )
    full = RotatingTriangles(cfg)
    tile = dataclasses.replace(wrapped, wrap=(64, 96, 32, 32))
    scenes = [
        (full.triangles(0), None),
        (list(reversed(full.triangles(1 / 60))), None),
        (full.triangles(0)[:64], None),
        (full.triangles(1 / 60), None),
        ([textured], None),
        ([wrapped], fog),
        ([tile], fog),
    ]
    for i, (triangles, scene_fog) in enumerate(scenes):
        scene = prepare_scene(
            triangles,
            0x781F,
            scene_fog,
            config=cfg,
            fog_color=0x07E0 if scene_fog is not None else None,
        )
        transfer = prepare_transfer(scene, base, generation)
        if i == 1:
            assert transfer.body[0] == cfg.capacity - 1
        generation += 1
        capture = str(out / f"scene{i}.rgb565")
        reference.raster(
            pack_triangles(triangles, config=cfg),
            scene.background,
            fog_table=scene.fog_table,
            fog_shift=scene.fog_shift,
            fog_color=scene.fog_color,
        ).astype("<u2").tofile(capture)
        packet = command(FRAME_STREAM, transfer_payload(transfer), capture)
        base = scene
        if i == 0:
            command(FRAME_STREAM, capture=capture, packet=packet)
            damaged = bytearray(cobs_decode(packet[:-1]))
            damaged[-1] ^= 1
            command(
                FRAME_STREAM, status=8, packet=cobs_encode(damaged) + b"\0"
            )
        if i == 1 and cfg.capacity == 106:
            invalid_count = bytearray(
                transfer_payload(prepare_transfer(base, base, generation))
            )
            invalid_count[1] = 107
            command(FRAME_STREAM, bytes(invalid_count), status=4)
            masks = bytearray(bins_image(base))
            offset = (59 * 7 + 6) * 2
            struct.pack_into(
                "<H",
                masks,
                offset,
                struct.unpack_from("<H", masks, offset)[0] | 0x8000,
            )
            packets = tuple(
                struct.pack("<HB", o // 2, len(masks[o : o + 254]) // 2)
                + masks[o : o + 254]
                for o in range(0, len(masks), 254)
            )
            bad_bins = dataclasses.replace(base, bins=packets)
            command(
                FRAME_STREAM,
                transfer_payload(prepare_transfer(bad_bins, base, generation)),
                status=5,
            )
            command(GET_STATUS, capture=capture)

    if cfg.capacity == 106:
        bad_triangle = dataclasses.replace(wrapped, wrap=(0, 128, 32, 32))
        old_record = prepare_scene(
            [bad_triangle], config=gpu_config(80)
        ).records[0]
        bad_scene = dataclasses.replace(base, records=(old_record,))
        command(
            FRAME_STREAM,
            transfer_payload(prepare_transfer(bad_scene, base, generation)),
            status=5,
        )
        command(
            WRITE_TEXTURE, struct.pack("<BHB", 0, 16384, 1) + b"\x00", status=2
        )
        command(GET_STATUS, capture=capture)
    else:
        command(GET_STATUS)
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    print(
        f"{cfg.capacity} slots: full scenes, texture, wrapped Gouraud and fog"
    )


if __name__ == "__main__":
    main()
