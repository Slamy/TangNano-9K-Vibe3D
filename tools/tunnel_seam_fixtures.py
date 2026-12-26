#!/usr/bin/env python3
"""Exercise red-background guard-band seams through UART and scanout."""

from pathlib import Path
from frame_codec import prepare_transfer, transfer_payload
from homogeneous_reference import render_tunnel
from tunnel_demo import Tunnel, prepare_frame
from vibe3d import (
    FRAME_STREAM,
    GET_FEATURES,
    Triangle,
    Vertex,
    encode_packet,
    guard_band_order,
    pack_triangles,
    prepare_scene,
)


def main():
    out = Path("build/tunnel-seams")
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    generation = 0
    base = None

    def command(op, body=b"", capture="-"):
        lines.append(
            f"0 {encode_packet(op, len(lines), body).hex()} {capture} -1 {generation}"
        )

    command(GET_FEATURES)
    cases = (
        (1.5, False, True, False),
        (1.5, True, True, False),
        (2.5, False, True, False),
        (2.5, True, True, False),
        (2.45, False, False, False),
        (2.45, True, False, False),
        (43 / 60, True, False, True),
        (44 / 60, True, False, True),
    )
    for i, (seconds, homogeneous, gouraud, fog) in enumerate(cases):
        model = Tunnel(
            solid=True,
            fog=fog,
            homogeneous=homogeneous,
            gouraud=gouraud,
            background=0xF800,
        )
        triangles = model.triangles(seconds)
        if i < 6 and not any(t.guard_band for t in triangles):
            raise RuntimeError("fixture needs guard-band triangles")
        scene = prepare_frame(model, seconds).scene
        capture = str(out / f"scene{i}.rgb565")
        render_tunnel(
            scene, triangles, pack_triangles(triangles), None
        ).tofile(capture)
        payload = transfer_payload(prepare_transfer(scene, base, generation))
        generation += 1
        command(FRAME_STREAM, payload, capture)
        base = scene
    # A guard-band triangle touching y=0 has no visible pixel centres. It
    # must upload as an empty descriptor and leave the red background intact.
    import numpy as np

    points = (Vertex(100, 0, 0.2), Vertex(0, -10, 0.2), Vertex(200, -10, 0.2))
    triangle = Triangle(
        guard_band_order(points), texture=None, color=0xFFFF, guard_band=True
    )
    scene = prepare_scene([triangle], background=0xF800)
    capture = str(out / "empty-top.rgb565")
    np.full((480, 640), 0xF800, dtype="<u2").tofile(capture)
    payload = transfer_payload(prepare_transfer(scene, base, generation))
    generation += 1
    command(FRAME_STREAM, payload, capture)
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    print(f"{len(lines) - 1} red-background seam scenes")


if __name__ == "__main__":
    main()
