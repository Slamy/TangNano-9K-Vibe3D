#!/usr/bin/env python3
"""Generate UART-to-video comparisons for the rotating triangle demo."""

from pathlib import Path
from frame_codec import transfer_payload
import serial_fixtures as reference
from triangles_demo import BACKGROUND, RotatingTriangles, prepare_frame
from vibe3d import (
    FRAME_STREAM,
    GET_FEATURES,
    GET_STATUS,
    encode_packet,
    pack_triangles,
)


def main():
    out = Path("build/triangles")
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    sequence = generation = 0
    base = None

    def command(op, payload=b"", capture="-", count=-1):
        nonlocal sequence
        lines.append(
            f"0 {encode_packet(op, sequence, payload).hex()} {capture} {count} {generation}"
        )
        sequence += 1

    command(GET_FEATURES)
    model = RotatingTriangles()
    for i, seconds in enumerate((0.0, 1 / 60, 1.0, 3.0, 6.0, 9.0)):
        scene, transfer, _, _ = prepare_frame(seconds, base, generation)
        generation += 1
        capture = str(out / f"frame{i}.rgb565")
        reference.raster(
            pack_triangles(model.triangles(seconds)), BACKGROUND
        ).astype("<u2").tofile(capture)
        command(FRAME_STREAM, transfer_payload(transfer), capture)
        base = scene
    command(GET_STATUS, count=80)
    (out / "scene.commands").write_text("\n".join(lines) + "\n")
    print(
        f"{len(lines)} commands; six 80-triangle streamed frames and pixel references"
    )


if __name__ == "__main__":
    main()
