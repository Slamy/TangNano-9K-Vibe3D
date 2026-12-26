#!/usr/bin/env python3
"""Exercise bounded off-screen triangles through UART and actual scanout."""

from pathlib import Path
from frame_codec import prepare_transfer, transfer_payload
from vibe3d import (
    Vertex,
    Triangle,
    guard_band_order,
    prepare_scene,
    pack_triangles,
    encode_packet,
    GET_FEATURES,
    FRAME_STREAM,
)
import serial_fixtures as reference


def main():
    out = Path("build/guard")
    out.mkdir(parents=True, exist_ok=True)
    lines = []

    def command(op, body=b"", capture="-", generation=0):
        lines.append(
            f"0 {encode_packet(op, len(lines), body).hex()} {capture} -1 {generation}"
        )

    command(GET_FEATURES)
    shapes = (
        ((-100, 120), (280, 50), (220, 400)),
        ((340, 40), (740, 100), (390, 420)),
        ((180, -100), (450, 120), (110, 300)),
        ((120, 180), (470, 300), (200, 550)),
        ((-80, 80), (400, -50), (300, 300)),
    )
    base = None
    for i, coords in enumerate(shapes):
        points = tuple(
            Vertex(x, y, 0.2 + i * 0.01, light=g)
            for (x, y), g in zip(coords, (0.35, 0.8, 1.0))
        )
        area = (coords[1][0] - coords[0][0]) * (
            coords[2][1] - coords[0][1]
        ) - (coords[2][0] - coords[0][0]) * (coords[1][1] - coords[0][1])
        if area < 0:
            points = (points[0], points[2], points[1])
        ordered = guard_band_order(points)
        if ordered is None:
            raise ValueError(f"guard fixture {i} is not representable")
        triangle = Triangle(
            ordered, texture=None, color=0xFFFF, gouraud=True, guard_band=True
        )
        scene = prepare_scene([triangle])
        capture = str(out / f"edge{i}.rgb565")
        reference.raster(pack_triangles([triangle])).astype("<u2").tofile(
            capture
        )
        command(
            FRAME_STREAM,
            transfer_payload(prepare_transfer(scene, base, i)),
            capture,
            i + 1,
        )
        base = scene
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    print(f"{len(shapes)} guard-band edge and corner references")


if __name__ == "__main__":
    main()
