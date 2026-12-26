#!/usr/bin/env python3
"""Overload a band of scanlines, then check recovery to an ordinary scene."""

from pathlib import Path
import argparse
from vibe3d import *
from frame_codec import prepare_transfer, transfer_payload
import serial_fixtures as reference


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("build/cutoff/scene.commands")
    )
    args = parser.parse_args()
    out = Path("build/cutoff")
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    seq = 0
    generation = 0
    base = None

    def command(op, body=b"", capture="-"):
        nonlocal seq
        lines.append(
            f"0 {encode_packet(op, seq, body).hex()} {capture} -1 {generation}"
        )
        seq += 1

    command(HELLO)
    command(GET_FEATURES)
    # Every layer is closer than the preceding layer. A deadline must cut
    # an active span; the lower lines must still clear and finish normally.
    triangles = [
        Triangle(
            (
                Vertex(0, 0, 0.01 + i * 0.003),
                Vertex(RENDER_WIDTH, 0, 0.01 + i * 0.003),
                Vertex(0, 96, 0.01 + i * 0.003),
            ),
            texture=None,
            rectangle=True,
            color=(i + 1) * 512 + 31,
        )
        for i in range(64)
    ]
    for _ in range(2):
        scene = prepare_scene(triangles, 0x1102)
        data = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        command(FRAME_STREAM, data, "cutoff")
        command(GET_STATUS)
        # Empty scene proves the abandoned descriptor/span state cannot leak
        # into later lines or a new scene, including streamed delta baselines.
        empty = prepare_scene([], 0x1102)
        data = transfer_payload(prepare_transfer(empty, scene, generation))
        generation += 1
        capture = str(out / f"empty{generation}.rgb565")
        reference.raster([], empty.background).astype("<u2").tofile(capture)
        command(FRAME_STREAM, data, capture)
        base = empty
    # Narrow coverage exhausts preparation time rather than fill rate. Identical
    # depth preserves the first complete primitive, providing a full reference.
    narrow = Triangle(
        (Vertex(100, 0, 0.2), Vertex(101, 0, 0.2), Vertex(100, 96, 0.2)),
        texture=None,
        rectangle=True,
        color=0x07E0,
    )
    textured = Triangle(
        (
            Vertex(100, 0, 0.2, 0, 0, 0.4),
            Vertex(180, 0, 0.15, 1, 0, 1),
            Vertex(100, 96, 0.18, 0, 1, 0.6),
        ),
        color_key=True,
        gouraud=True,
    )
    for i, triangle in enumerate((narrow, textured)):
        scene = prepare_scene([triangle] * 64, 0x1102)
        capture = str(out / f"prepare{i}.rgb565")
        reference.raster(pack_triangles([triangle]), scene.background).astype(
            "<u2"
        ).tofile(capture)
        data = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        command(FRAME_STREAM, data, capture)
        base = scene
    command(GET_STATUS)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(lines) + "\n")
    print(
        f"{len(lines)} commands; streamed overload, partial spans, clean lines and recovery"
    )


if __name__ == "__main__":
    main()
