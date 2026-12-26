#!/usr/bin/env python3
"""Mixed RGB vertex colours and old material modes through real UART bits."""

import dataclasses
from pathlib import Path
from terrain_demo import Terrain
from vibe3d import *
from frame_codec import *
from atlas import decode
import serial_fixtures as reference


def main():
    out = Path("build/vertex-colors")
    out.mkdir(parents=True, exist_ok=True)
    terrain = Terrain(vertex_colors=True)
    reference.ATLAS = decode(*terrain.atlas())
    lines = []
    generation = 0
    sequence = 0
    base = None

    def command(op, body=b"", capture="-", limit=0, tag="startup", status=0):
        nonlocal sequence
        lines.append(
            f"{status} {encode_packet(op, sequence, body).hex()} {capture} -1 {generation} {limit} -1 {tag}"
        )
        sequence += 1

    command(GET_FEATURES)
    for data in atlas_packets(*terrain.atlas()):
        command(WRITE_TEXTURE, data)

    def commit(triangles, name=None, limit=0, tag="comparison"):
        nonlocal generation, base
        scene = prepare_scene(triangles, 0x0843)
        payload = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        capture = "-"
        if name:
            capture = str(out / f"{name}.rgb565")
            reference.raster(pack_triangles(triangles), 0x0843).astype(
                "<u2"
            ).tofile(capture)
        command(FRAME_STREAM, payload, capture, limit, tag)
        base = scene

    for w, seconds in enumerate((0, 3, 4.4, 9)):
        commit(
            terrain.triangles(seconds - 1 / 60),
            tag=f"warmup:{w}:{seconds - 1 / 60:.6f}",
        )
        for i in range(3):
            t = seconds + i / 60
            commit(
                terrain.triangles(t),
                f"terrain{w}" if i == 2 else None,
                17,
                f"sample:{w}:{t:.6f}",
            )
    ts = []
    # Full primary/white/black values, varying Q, winding and shared edges.
    for i, c in enumerate((0, 0xFFFF, 0xF800, 0x07E0, 0x001F, 0x4208)):
        x = 10 + i * 100
        ts.append(
            Triangle(
                (
                    Vertex(x, 15, 0.2, color=c),
                    Vertex(x + 80, 15, 0.1, color=c),
                    Vertex(x, 85, 0.3, color=c),
                ),
                texture=None,
            )
        )
    rgb = Triangle(
        (
            Vertex(30, 120, 0.2, color=0xF800),
            Vertex(270, 120, 0.1, color=0x07E0),
            Vertex(30, 380, 0.3, color=0x001F),
        ),
        texture=None,
    )
    ts += [
        rgb,
        dataclasses.replace(
            rgb,
            vertices=tuple(
                dataclasses.replace(v, x=v.x + 300, light=0.5)
                for v in rgb.vertices
            ),
        ),
    ]
    commit(ts, "rgb")
    # Black colour-keyed RGB must leave both old colour and depth untouched.
    back = Triangle(
        (Vertex(0, 0, 0.1), Vertex(640, 0, 0.1), Vertex(0, 480, 0.1)),
        texture=None,
        rectangle=True,
        color=0x07E0,
    )
    black = Triangle(
        (
            Vertex(30, 30, 0.4, color=0),
            Vertex(400, 30, 0.4, color=0),
            Vertex(30, 400, 0.4, color=0),
        ),
        texture=None,
        color_key=True,
    )
    behind = Triangle(
        (Vertex(60, 60, 0.2), Vertex(180, 60, 0.2), Vertex(60, 180, 0.2)),
        texture=None,
        color=0xF800,
    )
    # Existing textured Gouraud / wrapping and solids mix with RGB mode.
    tex = Triangle(
        (
            Vertex(330, 120, 0.2, 0, 0, 0.3),
            Vertex(620, 120, 0.2, 1, 0, 1),
            Vertex(330, 440, 0.2, 0, 1, 0.6),
        ),
        gouraud=True,
    )
    wrapped = dataclasses.replace(tex, wrap=(0, 0, 128, 128))
    commit([back, black, behind, wrapped], "mixed")
    # Bit 31 is valid for RGB material 2, but remains invalid for flat solid 3.
    valid = prepare_scene([rgb], 0x0843)
    bad = bytearray(valid.records[0])
    bad[68] = (bad[68] & 252) | 3
    invalid = dataclasses.replace(valid, records=(bytes(bad),))
    command(
        FRAME_STREAM,
        transfer_payload(prepare_transfer(invalid, None, generation)),
        status=5,
    )
    # Recover from the invalid descriptor with an RGB stream.
    commit([rgb], "recovered")
    command(GET_STATUS)
    (out / "scene.commands").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
